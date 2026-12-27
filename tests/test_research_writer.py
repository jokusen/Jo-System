import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from JoLight import research_writer as writer
from JoLight.research_archive import inspect_archive


def sample(index=0):
    return {"phase": "sample", "channel": 1, "step_index": index,
            "metrics": {"brightness": 0.4}}


def start(root):
    return writer.ResearchArchiveWriter(root, fixture="synthetic fixture",
             profile="synthetic profile", channels=3, camera_index="camera-a",
             plan={"steps": 2})


class ArchiveWriterTests(unittest.TestCase):
    def test_roundtrip_saved_research_archive(self):
        with TemporaryDirectory() as root:
            w = start(root)
            self.assertEqual(inspect_archive(w.directory)["count_status"], "matches")
            w.append(sample())
            w.append(sample())
            w.append({"phase": "event", "kind": "error", "channel": 0, "metrics": {}})
            w.checkpoint({"next_index": 1, "observation_count": 3})
            w.finish({"next_index": 1, "observation_count": 3}, {"fixture": "synthetic"})
            report = inspect_archive(w.directory)
            self.assertEqual(report["count_status"], "matches")
            self.assertEqual(report["recorded_rows"], 3)
            self.assertEqual(report["repeated_step_rows"], 1)
            self.assertEqual(report["error_events"], 1)
            self.assertEqual(report["checkpoint"]["count_delta"], 0)
            self.assertTrue(report["finish_recorded"])
            self.assertFalse(report["physical_measurement_verified"])
            self.assertEqual(report["candidate_file"], "present_unverified")

    def test_multiple_sessions_never_overwrite(self):
        with TemporaryDirectory() as root, patch("JoLight.research_writer.time.time", return_value=123.0):
            a = start(root)
            a.append(sample())
            b = start(root)
            self.assertNotEqual(a.directory, b.directory)
            self.assertEqual(inspect_archive(a.directory)["recorded_rows"], 1)
            self.assertEqual(inspect_archive(b.directory)["recorded_rows"], 0)

    def test_invalid_sample_or_reserved_fields_do_not_write(self):
        with TemporaryDirectory() as root:
            w = start(root)
            for bad in (sample() | {"version": 2},
                        sample() | {"created_at": 1},
                        sample() | {"channel": 4},
                        sample() | {"metrics": {"brightness": float("nan")}},
                        sample() | {"metrics": {1: 0, "1": 1}},
                        {"phase": "event", "kind": "error", "channel": 1, "metrics": {}}):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    w.append(bad)
            self.assertEqual(inspect_archive(w.directory)["recorded_rows"], 0)

    def test_wrong_checkpoint_count_does_not_replace_valid(self):
        with TemporaryDirectory() as root:
            w = start(root)
            w.checkpoint({"next_index": 0, "observation_count": 0})
            with self.assertRaises(ValueError):
                w.checkpoint({"next_index": 1, "observation_count": 9})
            self.assertEqual(inspect_archive(w.directory)["checkpoint"]["next_index"], 0)

    def test_append_after_finish_not_allowed(self):
        with TemporaryDirectory() as root:
            w = start(root)
            w.append(sample())
            w.finish({"observation_count": 1}, {})
            with self.assertRaises(RuntimeError):
                w.append(sample())
            with self.assertRaises(RuntimeError):
                w.finish({"observation_count": 1}, {"other": 1})
            self.assertEqual(inspect_archive(w.directory)["recorded_rows"], 1)

    def test_failed_manifest_commit_preserves_row_and_refuses_retry(self):
        with TemporaryDirectory() as root:
            w = start(root)
            with patch("JoLight.research_writer._atomic_json", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    w.append(sample())
            report = inspect_archive(w.directory)
            self.assertEqual(report["manifest_samples"], 0)
            self.assertEqual(report["recorded_rows"], 1)
            self.assertEqual(report["count_status"], "mismatch")
            with self.assertRaises(RuntimeError):
                w.append(sample())

    def test_external_change_does_not_get_overwritten(self):
        with TemporaryDirectory() as root:
            w = start(root)
            p = w.directory / "samples.jsonl"
            p.write_bytes(b"partial")
            with self.assertRaises((ValueError, RuntimeError)):
                w.append(sample())
            self.assertEqual(p.read_bytes(), b"partial")

    def test_symlink_member_never_appended(self):
        with TemporaryDirectory() as root:
            w = start(root)
            outside = Path(root) / "outside.txt"
            outside.write_bytes(b"keep")
            sample_path = w.directory / "samples.jsonl"
            sample_path.unlink()
            try:
                sample_path.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("symlink unavailable")
            with self.assertRaises((ValueError, RuntimeError)):
                w.append(sample())
            self.assertEqual(outside.read_bytes(), b"keep")

    def test_invalid_metadata_does_not_create_session(self):
        with TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                writer.ResearchArchiveWriter(root, fixture="x", profile="p",
                    channels=True, camera_index=0, plan={})
            self.assertEqual(list(Path(root).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
