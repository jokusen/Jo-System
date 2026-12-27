import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from JoLight.recognition_dataset import RecognitionDatasetWriter, inspect_dataset
from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_DATASET


class RecognitionDatasetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.plan = LongLearningPlan.create(LongLearningSettings(MODE_DATASET, ("demo",), 60), 100)

    def start(self):
        return RecognitionDatasetWriter(self.root, self.plan.snapshot(100), "test camera")

    def test_roundtrip_actual_plan_and_rows(self):
        writer = self.start()
        self.assertEqual(inspect_dataset(writer.directory)["count_status"], "matches")
        self.plan.next_fixture(101)
        writer.append("locator", "demo", {"screen_x": .4, "screen_y": .7})
        writer.append("calibration", "demo", {"accepted_for_learning": True})
        writer.append("error", "demo", {"message": "synthetic"})
        self.plan.complete_current(accepted=True, now=102)
        writer.checkpoint(self.plan.snapshot(102))
        self.plan.stop()
        writer.finish(self.plan.snapshot(103), "stopped")
        out = inspect_dataset(writer.directory)
        self.assertEqual(out["recorded_rows"], 3)
        self.assertEqual(out["calibration_rows"], 1)
        self.assertEqual(out["error_rows"], 1)
        self.assertTrue(out["finish_recorded"])
        self.assertFalse(out["profile_promotion_authorized"])
        self.assertFalse((self.root / "active_long_learning.json").exists())
        self.assertFalse((self.root / "fixture_vision_profiles.json").exists())
        with self.assertRaises(RuntimeError):
            writer.append("locator", "demo", {})

    def test_same_session_refuses_overwrite(self):
        first = self.start()
        first.append("locator", "demo", {})
        before = (first.directory / "manifest.json").read_bytes()
        with self.assertRaises(FileExistsError):
            self.start()
        self.assertEqual((first.directory / "manifest.json").read_bytes(), before)
        self.assertEqual(inspect_dataset(first.directory)["recorded_rows"], 1)

    def test_manifest_failure_keeps_row_and_blocks_writes(self):
        writer = self.start()
        with patch("JoLight.recognition_dataset._atomic_json", side_effect=OSError("test")):
            with self.assertRaises(OSError):
                writer.append("locator", "demo", {})
        result = inspect_dataset(writer.directory)
        self.assertEqual(result["count_status"], "mismatch")
        self.assertEqual(result["recorded_rows"], 1)
        with self.assertRaises(RuntimeError):
            writer.append("locator", "demo", {})

    def test_torn_and_duplicate_records_not_validated(self):
        writer = self.start()
        writer.append("locator", "demo", {})
        path = writer.directory / "samples.jsonl"
        with path.open("ab") as stream:
            stream.write(path.read_bytes())
            stream.write(b'{"version":1')
        result = inspect_dataset(writer.directory)
        self.assertEqual(result["count_status"], "unverified")
        self.assertEqual(result["duplicate_rows"], 1)
        self.assertEqual(result["invalid_rows"], 1)
        self.assertEqual(result["recorded_rows"], 1)

    def test_plan_must_match_and_finish_be_terminal(self):
        writer = self.start()
        replacement = dict(self.plan.snapshot(101), session_id="unrelated")
        with self.assertRaises(ValueError):
            writer.checkpoint(replacement)
        with self.assertRaises(ValueError):
            writer.finish(self.plan.snapshot(101), "not finished")
        self.assertEqual(inspect_dataset(writer.directory)["count_status"], "matches")
        self.assertFalse(inspect_dataset(writer.directory)["finish_recorded"])

    def test_fresh_terminal_snapshot_can_finalize_without_mutating_plan(self):
        writer = self.start()
        self.plan.stop()
        writer.checkpoint(self.plan.snapshot(101))
        modified = dict(self.plan.snapshot(102), last_message="changed")
        with self.assertRaises(ValueError):
            writer.finish(modified, "stopped")
        writer.finish(self.plan.snapshot(103), "stopped")
        self.assertTrue(inspect_dataset(writer.directory)["finish_recorded"])

    def test_external_change_and_bad_session_rejected(self):
        invalid = dict(self.plan.snapshot(100), session_id="../escape")
        with self.assertRaises(ValueError):
            RecognitionDatasetWriter(self.root, invalid, 0)
        writer = self.start()
        (writer.directory / "manifest.json").write_text("{}")
        with self.assertRaises(ValueError):
            writer.append("locator", "demo", {})
        with self.assertRaises(RuntimeError):
            writer.append("locator", "demo", {})

    def test_missing_samples_not_empty_and_images_only_reported(self):
        writer = self.start()
        path = writer.directory / "manifest.json"
        value = json.loads(path.read_text())
        value["image_sets"], value["image_bytes"] = 4, 800
        path.write_text(json.dumps(value))
        (writer.directory / "samples.jsonl").unlink()
        report = inspect_dataset(writer.directory)
        self.assertEqual(report["count_status"], "unverified")
        self.assertEqual(report["reported_image_sets"], 4)
        self.assertFalse(report["image_content_verified"])

    def test_bad_payload_not_written(self):
        writer = self.start()
        for value in ({"invalid": float("nan")}, {"bad": 1, 1: 2, "1": 3}, []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                writer.append("locator", "demo", value)
        self.assertEqual(inspect_dataset(writer.directory)["recorded_rows"], 0)


if __name__ == "__main__":
    unittest.main()
