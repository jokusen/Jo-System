import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from JoLight.music_lab import evaluate_track, evaluate_batch


def summary(**changes):
    return dict(duration=30, analysis_blocks=600, detected_bpm=120,
                movement_mean=.145, intensity_mean=.465, accent_duty_pct=6.3,
                strobe_request_duty_pct=0, look_changes_per_min=8,
                sections={"verse":300,"chorus":300}, unsafe_hits=0) | changes


def reference(**changes):
    return dict(expected_mode="Rock", expected_bpm=120,
                expected_sections=["verse","chorus"], use_for_training=True) | changes


class MusicLabTests(unittest.TestCase):
    def test_existing_teacher_formula(self):
        r=evaluate_track(summary(), reference())
        self.assertEqual(r["score"],100)
        self.assertTrue(r["criteria_ok"])
        self.assertEqual(r["section_coverage"],1)
        self.assertFalse(r["hardware_verified"])

    def test_half_tempo_is_plausible_but_raw_error_retained(self):
        r=evaluate_track(summary(detected_bpm=60),reference())
        self.assertEqual(r["score"],100)
        self.assertEqual(r["bpm_error"],60)
        self.assertTrue(next(c for c in r["checks"] if c["name"]=="BPM plausibel")["ok"])

    def test_safety_penalty_and_check_are_not_hidden_by_score(self):
        r=evaluate_track(summary(unsafe_hits=1),reference())
        self.assertEqual(r["score"],55)
        self.assertFalse(r["safety_ok"])
        self.assertFalse(r["criteria_ok"])

    def test_incomplete_measurement_is_not_scored(self):
        for metrics in (summary(duration=1), summary(analysis_blocks=20,sections={"verse":20})):
            with self.subTest(metrics=metrics):
                r=evaluate_track(metrics,reference())
                self.assertIsNone(r["score"])
                self.assertFalse(r["criteria_ok"])
                self.assertIsNone(r["safety_ok"])

    def test_invalid_metric_rejected(self):
        for metrics in (summary(strobe_request_duty_pct=float("nan")),summary(unsafe_hits=True),
                        summary(movement_mean=1.1), summary(sections={"verse":601})):
            with self.subTest(metrics=metrics), self.assertRaises(ValueError):
                evaluate_track(metrics,reference())

    def test_training_and_evaluation_are_separate(self):
        rows=[{"reference":reference(),"metrics":summary()},
              {"reference":reference(use_for_training=False),"metrics":summary(unsafe_hits=1)}]
        training=evaluate_batch(rows,training_only=True)
        comparison=evaluate_batch(rows,training_only=False)
        self.assertEqual(training["scored"],1)
        self.assertEqual(training["average_score"],100)
        self.assertTrue(training["overall_ok"])
        self.assertEqual(comparison["scored"],1)
        self.assertEqual(comparison["average_score"],55)
        self.assertFalse(comparison["overall_ok"])
        self.assertFalse(comparison["independent_validation"])

    def test_missing_and_empty_selected_tracks_cannot_pass(self):
        self.assertFalse(evaluate_batch([],training_only=True)["overall_ok"])
        rows=[{"reference":reference(),"metrics":None},{"reference":reference(),"metrics":summary()}]
        r=evaluate_batch(rows,training_only=True)
        self.assertEqual(r["listed"],2)
        self.assertEqual(r["scored"],1)
        self.assertFalse(r["overall_ok"])
        self.assertFalse(r["artistic_ok"])

    def test_cli_with_supplied_synthetic_metrics(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"report.json"
            path.write_text(json.dumps({"tracks":[{"reference":reference(),"metrics":summary()}],"training_only":True}))
            result=subprocess.run([sys.executable,"-B","-m","JoLight.music_lab",str(path)],capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(result.stdout)["average_score"],100)
