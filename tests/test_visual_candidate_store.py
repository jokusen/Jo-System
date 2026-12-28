import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from JoLight import visual_learning_summary as summary
try:
    from JoLight.visual_candidate_store import append_run, read_archive, ARCHIVE_NAME
except ImportError:
    append_run = read_archive = None
    ARCHIVE_NAME = "fixture_vision_candidates.json"


def run(**changes):
    return dict(fixture="demo-1", profile="demo", camera_index=0,
                roi=[0,0,1,1], created_at=100, confidence=.8,
                accepted_for_learning=True, brightness_gamma=1.4, **changes)


class CandidateStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / ARCHIVE_NAME

    def append(self, row):
        self.assertIsNotNone(append_run, "candidate archive writer missing")
        return append_run(self.root, row)

    def test_round_trip_uses_existing_summary_and_unique_ids(self):
        a = self.append(run())
        b = self.append(run())
        self.assertNotEqual(a,b)
        data = read_archive(self.root)
        self.assertEqual([r["run_id"] for r in data["runs"]], [a,b])
        result = summary.summarize_profile(data,"demo")
        self.assertEqual(result["accepted_runs"],2)
        self.assertAlmostEqual(result["brightness_gamma"],1.4)
        self.assertFalse(result["profile_promotion_authorized"])
        self.assertNotIn("models",data)

    def test_failed_result_does_not_replace_accepted(self):
        self.append(run())
        failed = run()
        failed["accepted_for_learning"] = False
        failed.pop("confidence")
        self.append(failed)
        result = summary.summarize_profile(read_archive(self.root),"demo")
        self.assertEqual((result["total_runs"],result["accepted_runs"]),(2,1))

    def test_string_acceptance_rejected_without_mutation(self):
        self.append(run())
        original = self.path.read_bytes()
        bad = run()
        bad["accepted_for_learning"] = "false"
        with self.assertRaises(ValueError):
            self.append(bad)
        self.assertEqual(self.path.read_bytes(),original)

    def test_refuse_corrupt_archive(self):
        self.path.write_text('{"version":3,"runs":[')
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.append(run())
        self.assertEqual(self.path.read_bytes(),before)

    def test_never_touches_existing_live_profile(self):
        live = self.root / "fixture_vision_profiles.json"
        live.write_bytes(b"existing private model")
        self.append(run())
        self.assertEqual(live.read_bytes(),b"existing private model")

    def test_refuse_full_archive_without_dropping_history(self):
        self.append(run())
        data = read_archive(self.root)
        data["runs"] = [dict(data["runs"][0],run_id=str(i)) for i in range(300)]
        self.path.write_text(json.dumps(data))
        old = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.append(run())
        self.assertEqual(self.path.read_bytes(),old)

    def test_refuse_reserved_id_and_nonfinite_data(self):
        for row in (run(run_id="supplied"),run(extra=float("nan"))):
            with self.assertRaises(ValueError):
                self.append(row)
        self.assertFalse(self.path.exists())

    def test_concurrent_writer_lock_keeps_original(self):
        self.append(run())
        original = self.path.read_bytes()
        lock = self.root / (ARCHIVE_NAME + ".lock")
        lock.write_text("other writer")
        with self.assertRaises(FileExistsError):
            self.append(run())
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(lock.read_text(),"other writer")

    def test_failed_replace_preserves_original(self):
        self.append(run())
        original = self.path.read_bytes()
        with patch("JoLight.visual_candidate_store.os.replace",side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.append(run())
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(list(self.root.iterdir()),[self.path])

if __name__ == "__main__":
    unittest.main()
