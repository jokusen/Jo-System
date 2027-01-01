# SPDX-License-Identifier: EUPL-1.2
"""Synthetic offline regression tests for Music Lab tempo diagnostics."""
import unittest

from JoLight.music_lab import evaluate_batch, evaluate_track


class MusicLabTempoTests(unittest.TestCase):
    def setUp(self):
        self.reference = {"expected_mode": "Party", "expected_bpm": 120,
                          "expected_sections": [], "use_for_training": False}
        self.metrics = {"duration": 60, "analysis_blocks": 100, "detected_bpm": 120,
                        "movement_mean": 0.5, "intensity_mean": 0.5,
                        "accent_duty_pct": 5, "strobe_request_duty_pct": 0,
                        "look_changes_per_min": 0, "sections": {"verse": 100},
                        "unsafe_hits": 0}

    def evaluate(self, bpm, **changes):
        return evaluate_track(dict(self.metrics, detected_bpm=bpm, **changes), self.reference)

    def test_exact_and_folded_matches_keep_original_score(self):
        baseline = self.evaluate(120)
        for bpm, match, raw, label in ((120, "exact", 0, "exakt"),
                                       (60, "half", 60, "Halbtempo"),
                                       (240, "double", 120, "Doppeltempo")):
            with self.subTest(bpm=bpm):
                result = self.evaluate(bpm)
                self.assertEqual(result["bpm_match"], match)
                self.assertEqual(result["bpm_error"], raw)
                self.assertEqual(result["bpm_folded_error"], 0)
                self.assertIs(result["bpm_plausible"], True)
                self.assertEqual(result["score"], baseline["score"])
                self.assertEqual(result["criteria_ok"], baseline["criteria_ok"])
                checks = [c for c in result["checks"] if c["name"] == "BPM plausibel"]
                self.assertEqual(len(checks), 1)
                self.assertTrue(checks[0]["ok"])
                self.assertIn(label, checks[0]["detail"])

    def test_folded_threshold_and_penalty_in_reference_bpm(self):
        baseline = self.evaluate(120)["score"]
        for bpm, match, error in ((125, "direct", 5), (66, "half", 12),
                                  (264, "double", 12), (133, "mismatch", 13),
                                  (53.5, "mismatch", 13), (266, "mismatch", 13)):
            with self.subTest(bpm=bpm):
                result = self.evaluate(bpm)
                self.assertEqual(result["bpm_match"], match)
                self.assertEqual(result["bpm_folded_error"], error)
                self.assertIs(result["bpm_plausible"], error <= 12)
                check = next(c for c in result["checks"] if c["name"] == "BPM plausibel")
                self.assertIs(check["ok"], error <= 12)
                self.assertAlmostEqual(result["score"], baseline - max(0, error - 5) * 0.8)
                self.assertTrue(result["safety_ok"])
                if error > 12:
                    self.assertFalse(result["criteria_ok"])

    def test_missing_detection_and_reference(self):
        missing = self.evaluate(0)
        self.assertIs(missing["bpm_plausible"], False)
        self.assertFalse(missing["criteria_ok"])
        self.assertAlmostEqual(missing["score"], self.evaluate(120)["score"] - 6)
        self.reference["expected_bpm"] = None
        unreferenced = self.evaluate(120)
        self.assertIsNone(unreferenced["bpm_plausible"])
        self.assertNotIn("BPM plausibel", [c["name"] for c in unreferenced["checks"]])
        for result in (missing, unreferenced):
            for field in ("bpm_error", "bpm_folded_error", "bpm_match"):
                self.assertIsNone(result[field])

    def test_short_analysis_stays_unscored(self):
        result = self.evaluate(60, duration=1)
        self.assertIsNone(result["score"])
        self.assertIsNone(result["safety_ok"])
        self.assertFalse(result["criteria_ok"])
        self.assertEqual(len(result["checks"]), 1)

    def test_folded_match_cannot_override_batch_safety(self):
        for changes in ({"unsafe_hits": 1}, {"strobe_request_duty_pct": 100}):
            with self.subTest(changes=changes):
                metrics = dict(self.metrics, detected_bpm=60, **changes)
                batch = evaluate_batch([{"metrics": metrics, "reference": self.reference}],
                                       training_only=False)
                track = batch["tracks"][0]
                self.assertEqual(track["bpm_match"], "half")
                self.assertFalse(track["safety_ok"])
                self.assertFalse(batch["overall_ok"])
                self.assertFalse(batch["artistic_ok"])
                self.assertFalse(batch["hardware_verified"])
                self.assertFalse(batch["input_provenance_verified"])

    def test_invalid_tempo_values_still_rejected(self):
        for bpm in (True, -1, 1001, float("nan"), float("inf")):
            with self.subTest(bpm=bpm), self.assertRaises(ValueError):
                self.evaluate(bpm)
