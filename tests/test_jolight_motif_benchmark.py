# SPDX-License-Identifier: EUPL-1.2
import unittest
from unittest.mock import patch
import numpy as np
from JoLight.music_research import motif_benchmark as benchmark


class MotifBenchmarkTests(unittest.TestCase):
    def test_seeded_gallery_and_truth(self):
        x, gallery, truth = benchmark.generate(202612140835)
        y, other, again = benchmark.generate(202612140835)
        self.assertTrue(np.array_equal(x, y))
        self.assertEqual(gallery, other)
        self.assertEqual(truth, again)
        self.assertEqual([r['id'] for r in truth], [3, 0, 5, 1, 4, 2])
        self.assertTrue(all(len(template) == 8 for template in gallery))
        self.assertTrue(all(0 <= r['start'] < r['end'] <= len(x) / 24000 for r in truth))
        self.assertEqual(benchmark.generate(202612140837, True)[2], [])

    def test_actual_clip_uses_existing_public_matcher(self):
        rows = benchmark.transfer_report(jitters=(0.,), levels=(0.,), motif_ids=(0,))
        self.assertEqual(len(rows), 4)
        self.assertEqual([r['truth'] for r in rows], ['repeat', 'repeat', 'variation', 'unknown'])
        self.assertEqual(rows[0]['pred'], 0)
        self.assertEqual(rows[0]['kind'], 'repeat')
        self.assertTrue(all(np.isfinite(r['wall']) for r in rows))

    def test_occurrence_matching_counts_duplicates_and_wrong_identity(self):
        truth = [dict(start=1., end=5., id=1, kind='repeat'),
                 dict(start=10., end=14., id=1, kind='variation')]
        events = [dict(start=1., end=5., id=1, kind='repeat', available=5.8),
                  dict(start=1.1, end=5., id=1, kind='repeat', available=5.9),
                  dict(start=10., end=14., id=2, kind='variation', available=14.8),
                  dict(start=10., end=14., id=1, kind='repeat', available=14.9)]
        matched = benchmark.match_events(events, truth)
        self.assertEqual(len(matched), 2)
        self.assertEqual(sum(m['kind_ok'] for m in matched), 1)
        self.assertAlmostEqual(matched[0]["delay"], .8)
        self.assertEqual(benchmark.match_events(events, []), [])

    def test_causality_and_finite_stream_buffer(self):
        events, costs, max_buffer, gate = benchmark.run_stream(np.zeros(480*20), [[], []])
        self.assertEqual(events, [])
        self.assertEqual(len(costs), 20)
        self.assertLessEqual(max_buffer, 240)
        self.assertEqual(gate.stale, 0)
        self.assertEqual(benchmark.run_stream(np.zeros(479), [[], []])[1], [])

    def test_noncausal_event_is_rejected(self):
        with patch.object(benchmark, "Scanner") as scanner:
            scanner.return_value.feed.return_value = [dict(start=0., end=.03, available=.04)]
            with self.assertRaisesRegex(ValueError, "non-causal"):
                benchmark.run_stream(np.zeros(480), [[], []])
        empty = benchmark.evaluate(np.zeros(479), [[], []], [])
        self.assertIsNone(empty["p99_ms"])
        self.assertEqual(empty["predicted"], 0)

    def test_original_gate_thresholds_with_v2(self):
        from JoLight.music_research.stream_v2 import Gate
        for start in (4., 4.06, 5.46, 10.06, 20.06, 30.06):
            with self.subTest(start=start):
                g = Gate(); e = dict(start=start-4, end=start, id=0, kind='repeat', score=.95, margin=.2)
                self.assertEqual(g.tick(start, [e]), [])
                self.assertEqual(g.tick(start+.4, []), [])
                self.assertEqual(g.tick(start+.8, []), [dict(e, available=start+.8)])
                self.assertEqual(g.tick(start+1.2, [dict(e,start=e['start']+.4,end=e['end']+.4)]), [])
