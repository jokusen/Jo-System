# SPDX-License-Identifier: EUPL-1.2
"""Synthetic offline checks for irregular audio timestamps."""
import unittest

from JoLight.models import AudioFeatures
from JoLight.timed_structure import TimedMusicStructureTracker


class TimedStructureRegressionTests(unittest.TestCase):
    def start(self, origin=0.):
        self.tracker = TimedMusicStructureTracker()
        self.origin = origin
        self.ms = 0
        self.sample(0, .1)

    def sample(self, ms, rms, delay=0.):
        self.ms = ms
        t = self.origin + ms / 1000
        return self.tracker.update(AudioFeatures(timestamp=t, rms=rms), t + delay)[0]

    def run_until(self, end, rms, intervals=(37, 163, 91, 109, 200)):
        labels = []
        i = 0
        while self.ms < end:
            step = intervals[i % len(intervals)]
            labels.append(self.sample(min(end, self.ms + step), rms))
            i += 1
        return labels

    def enter_break(self, origin=0.):
        self.start(origin)
        self.assertEqual(self.run_until(4000, .1)[-1], 'steady')
        self.assertEqual(self.run_until(9000, 0.)[-1], 'break')

    def test_return_plateau_and_independent_later_build(self):
        for origin in (0., 1_800_000_000.):
            for intervals in ((20,), (200,), (17, 183, 63, 137, 101)):
                with self.subTest(origin=origin, intervals=intervals):
                    self.enter_break(origin)
                    returned = self.run_until(14000, .1, intervals)
                    self.assertIn('drop', returned)
                    self.assertNotIn('build', returned)
                    self.assertEqual(returned[-1], 'steady')
                    self.assertIn('build', self.run_until(16000, .3, intervals))
                    self.assertIn('break', self.run_until(19000, 0., intervals))
                    self.assertIn('drop', self.run_until(20000, .3, intervals))

    def test_warmup_and_build_use_elapsed_audio_time(self):
        for origin in (0., 1_800_000_000.):
            with self.subTest(origin=origin):
                self.start(origin)
                self.assertEqual(self.run_until(1999, .1)[-1], 'unknown')
                self.assertEqual(self.sample(2000, .1), 'steady')
                self.assertEqual(self.sample(2200, .3), 'steady')
                self.assertNotIn('build', self.run_until(2899, .3))
                self.assertEqual(self.sample(2900, .3), 'build')

    def test_break_confirmation_boundary(self):
        for origin in (0., 1_800_000_000.):
            with self.subTest(origin=origin):
                self.start(origin)
                self.run_until(4000, .1)
                # At 600 ms the short power first falls below 10%.
                self.run_until(4600, 0., (200,))
                self.assertNotIn('break', self.run_until(5399, 0.))
                self.assertEqual(self.sample(5400, 0.), 'break')

    def test_high_hold_and_drop_expiry_boundaries(self):
        for origin in (0., 1_800_000_000.):
            with self.subTest(origin=origin):
                self.enter_break(origin)
                self.assertEqual(self.sample(9200, .1), 'break')
                self.assertEqual(self.sample(9359, .1), 'break')
                self.assertEqual(self.sample(9360, .1), 'drop')
                self.assertEqual(set(self.run_until(10859, .1)), {'drop'})
                self.assertEqual(self.sample(10860, .1), 'steady')

    def test_fast_return_cutoff_is_inclusive(self):
        for elapsed, expected in ((549, 'drop'), (550, 'drop'), (551, 'steady')):
            with self.subTest(elapsed=elapsed):
                self.enter_break(1_800_000_000.)
                # Intermediate power arms the return without reaching 45%.
                self.assertEqual(self.sample(9200, .05), 'break')
                self.run_until(9600, .05)
                high = 9200 + elapsed
                self.assertEqual(self.sample(high, .1), 'break')
                self.assertEqual(self.sample(high + 160, .1), expected)

    def test_partial_return_timeout_and_fallback(self):
        self.enter_break()
        self.sample(9200, .05)
        self.assertEqual(set(self.run_until(11000, .05)), {'break'})
        self.assertEqual(self.sample(11001, .05), 'steady')
        self.enter_break()
        self.sample(9200, .05)
        self.run_until(10000, .05)
        self.assertEqual(set(self.run_until(12000, 0.)), {'break'})
        self.assertIn('drop', self.run_until(13000, .1))

    def test_interrupted_high_must_be_confirmed_again(self):
        self.enter_break()
        self.assertEqual(self.sample(9200, .1), 'break')
        self.assertEqual(self.sample(9360, 0.), 'break')
        self.assertEqual(self.sample(9500, .1), 'break')
        self.assertEqual(self.sample(9659, .1), 'break')
        self.assertEqual(self.sample(9660, .1), 'drop')

    def test_missing_stale_and_discontinuous_blocks_disarm_return(self):
        for fault in ('missing', 'stale', 'gap', 'duplicate', 'backward', 'nan'):
            with self.subTest(fault=fault):
                self.enter_break()
                self.assertEqual(self.sample(9200, .1), 'break')
                if fault == 'missing':
                    result = self.tracker.update(None, 9.3)[0]
                elif fault == 'stale':
                    result = self.sample(9300, .1, .201)
                elif fault == 'gap':
                    result = self.sample(9401, .1)
                elif fault == 'duplicate':
                    result = self.sample(9200, .1)
                elif fault == 'backward':
                    result = self.sample(9199, .1)
                else:
                    result = self.sample(9300, float('nan'))
                self.assertEqual(result, 'unknown')
                self.assertEqual(self.sample(9350 if fault in ('duplicate', 'backward') else 9502, .1), 'unknown')
                recovered = self.run_until(12500, .1)
                self.assertLessEqual(set(recovered), {'unknown', 'steady'})
                self.assertEqual(recovered[-1], 'steady')

    def test_gap_during_drop_or_pending_build_forgets_history(self):
        self.enter_break()
        self.assertIn('drop', self.run_until(9600, .1))
        self.assertEqual(self.sample(9801, .1), 'unknown')
        self.assertEqual(set(self.run_until(11799, .1)), {'unknown'})
        self.run_until(12500, .1)
        self.run_until(13100, .3)
        self.assertEqual(self.sample(13301, .3), 'unknown')
        self.assertNotIn('build', self.run_until(16000, .3))

    def test_ten_seconds_of_silence_clear_return_context(self):
        self.start(1_800_000_000.)
        self.run_until(4000, .1)
        self.sample(4200, 0.)
        self.assertEqual(self.run_until(14199, 0.)[-1], 'break')
        self.assertEqual(self.sample(14200, 0.), 'unknown')
        self.assertEqual(set(self.run_until(16000, .1)), {'unknown'})
        self.assertEqual(self.run_until(17000, .1)[-1], 'steady')


if __name__ == '__main__':
    unittest.main()
