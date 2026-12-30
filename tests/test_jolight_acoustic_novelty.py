# SPDX-License-Identifier: EUPL-1.2
import unittest
import numpy as np

from JoLight.music_research.acoustic_context.multiscale import MultiScaleContext
from JoLight.music_research.acoustic_context.adaptive_context import AdaptiveContext
from JoLight.music_research.acoustic_context.novelty_probe import compare, make_signal, replay


class NoveltyTests(unittest.TestCase):
    def test_original_synthetic_comparison_discloses_candidate_misses(self):
        results = compare()
        self.assertEqual(len(results), 32)
        fixed = [row for row in results if row["method"] == "fixed"]
        adaptive = [row for row in results if row["method"] == "adaptive"]
        self.assertEqual(sum(row["pass"] for row in fixed), 16)
        self.assertEqual(len(adaptive), 16)
        self.assertEqual(sum(row["pass"] for row in adaptive), 8)
        self.assertEqual({row["case"] for row in adaptive if not row["pass"]},
                         {"new_progression", "return"})
        self.assertTrue(all(not row["events"] for row in adaptive if not row["pass"]))

    def test_causal_prefix_and_block_size_invariance(self):
        x = make_signal(16000, 1., "return")
        for cls in (MultiScaleContext, AdaptiveContext):
            full = replay(cls, x, 16000, 320)
            prefix = replay(cls, x[:16000*16], 16000, 320)
            self.assertEqual(prefix, [event for event in full if event.time <= 16.])
            larger_blocks = replay(cls, x, 16000, 2000)
            self.assertEqual(len(full), len(larger_blocks))
            for a, b in zip(full, larger_blocks):
                self.assertAlmostEqual(a.time, b.time, places=9)
                np.testing.assert_allclose(a.scores, b.scores, atol=1e-12)

    def test_invalid_input_and_clock_gap_reset_all_observer_state(self):
        for cls in (MultiScaleContext, AdaptiveContext):
            ctx = cls(16000)
            block = .1*np.sin(np.arange(320)*.1)
            for i in range(600):
                ctx.update(block, (i+1)*.02)
            self.assertTrue(ctx.frames)
            self.assertFalse(ctx.update(np.full(320, np.nan), 12.02))
            self.assertEqual(len(ctx.frames), 0)
            self.assertIsNone(ctx.last_boundary)
            self.assertEqual(ctx.count, 0)
            if isinstance(ctx, AdaptiveContext):
                self.assertFalse(ctx.history)
            for i in range(600):
                ctx.update(block, (i+1)*.02)
            self.assertTrue(ctx.frames)
            self.assertFalse(ctx.update(block, 20.))
            self.assertFalse(ctx.frames)
            if isinstance(ctx, AdaptiveContext):
                self.assertFalse(ctx.history)

    def test_invalid_block_size_cannot_stitch_separate_streams(self):
        for cls in (MultiScaleContext, AdaptiveContext):
            ctx=cls(16000)
            self.assertFalse(ctx.update(np.zeros(4001), 1.))
            self.assertEqual(ctx.count, 0)
            self.assertFalse(ctx.frames)


if __name__ == "__main__":
    unittest.main()
