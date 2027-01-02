# SPDX-License-Identifier: EUPL-1.2
import json
import unittest

from JoLight.models import AudioFeatures
from JoLight.timed_structure import TimedMusicStructureTracker
from JoLight.timed_structure_benchmark import HOPS, TIME_BASES, compare_case


class BreakConfirmationTests(unittest.TestCase):
    def quiet_tracker(self, base):
        tracker = TimedMusicStructureTracker()
        for i in range(38):
            t = base + i / 10
            rms = .1 if i <= 30 else .002
            label, _ = tracker.update(AudioFeatures(timestamp=t, rms=rms), t)
            self.assertNotEqual(label, 'break')
        self.assertEqual(tracker.low_since, base + 3.7)
        return tracker

    def test_break_confirmation_boundary(self):
        for base in TIME_BASES:
            with self.subTest(base=base):
                tracker = self.quiet_tracker(base)
                for elapsed in (3.8, 3.95, 4.1, 4.25, 4.4, 4.49999):
                    t = base + elapsed
                    self.assertEqual(tracker.update(AudioFeatures(timestamp=t, rms=.002), t)[0],
                                     'steady')
                t = base + 4.5
                self.assertEqual(tracker.update(AudioFeatures(timestamp=t, rms=.002), t),
                                 ('break', .8))
                self.assertEqual(tracker.break_since, base + 3.7)

    def test_interrupted_low_phase_restarts_confirmation(self):
        tracker = self.quiet_tracker(0.)
        for i in range(38, 46):
            t = i / 10
            rms = .1 if i == 42 else .002
            self.assertNotEqual(tracker.update(AudioFeatures(timestamp=t, rms=rms), t)[0],
                                'break')
        self.assertIsNone(tracker.break_ref)


class SyntheticTimingCorpusTests(unittest.TestCase):
    def test_shifted_and_irregular_comparison(self):
        counts = {}
        for cadence in HOPS:
            for base in TIME_BASES:
                with self.subTest(cadence=cadence, base=base):
                    row = compare_case('quick_return', .4, 2048,
                                       time_base=base, cadence=cadence)
                    json.dumps(row, allow_nan=False)
                    self.assertEqual(row['time_base'], base)
                    self.assertEqual(row['hop_blocks'], list(HOPS[cadence]))
                    self.assertEqual(row['observations'],
                                     counts.setdefault(cadence, row['observations']))
                    self.assertEqual(set(row['methods']), {'legacy', 'previous', 'candidate'})
                    for result in row['methods'].values():
                        self.assertEqual(len(result['targets']), 2)
                        self.assertEqual(len(result['forbidden']), 1)
                        self.assertLessEqual(result['intervals'][-1]['end'], 18.)
                    for target in row['methods']['candidate']['targets']:
                        self.assertIsNotNone(target['delay'])
                        self.assertGreater(target['coverage'], 0.)
                    self.assertFalse(row['live_music_verified'])
                    self.assertFalse(row['controls_affected'])
        self.assertLess(counts['irregular'], counts['regular'])

    def test_irregular_corpus_is_reproducible_without_false_break(self):
        options = dict(time_base=1_800_000_000., cadence='irregular')
        row = compare_case('short_gap', 1., 2048, **options)
        self.assertEqual(row, compare_case('short_gap', 1., 2048, **options))
        self.assertEqual([item['count'] for item in row['methods']['candidate']['forbidden']],
                         [0, 0])

    def test_invalid_timing_options(self):
        for options in ({'time_base': True}, {'time_base': float('nan')},
                        {'time_base': -1}, {'cadence': 'random'}, {'cadence': []}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                compare_case('quick_return', .4, 512, **options)


if __name__ == '__main__':
    unittest.main()
