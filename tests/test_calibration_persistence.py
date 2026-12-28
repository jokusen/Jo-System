import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_DATASET, MODE_SINGLE, MODE_RIG
from JoLight.recognition_dataset import RecognitionDatasetWriter, inspect_dataset
from JoLight.visual_candidate_store import read_archive, ARCHIVE_NAME
from JoLight.visual_learning_summary import summarize_profile


class CalibrationPersistenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.datasets = self.root / "datasets"
        self.candidates = self.root / "candidates"
        self.datasets.mkdir()
        self.candidates.mkdir()
        self.live = self.candidates / "fixture_vision_profiles.json"
        self.live.write_bytes(b"existing active model")
        self.sequence = 0

    def writer(self, mode, *, active=True):
        self.sequence += 1
        plan = LongLearningPlan.create(LongLearningSettings(mode,("demo-1","demo-2"),3600),100+self.sequence)
        if active:
            plan.next_fixture(101+self.sequence)
        return plan,RecognitionDatasetWriter(self.datasets,plan.snapshot(101+self.sequence),0)

    def result(self, **changes):
        row = dict(fixture="demo-1",profile="demo",camera_index=0,roi=[0,0,1,1],
                   created_at=100,confidence=.8,accepted_for_learning=True,brightness_gamma=1.4)
        row.update(changes)
        return row

    def rows(self,writer):
        return [json.loads(line) for line in (writer.directory/"samples.jsonl").read_text().splitlines()]

    def test_dataset_mode_never_accesses_candidate_root(self):
        plan,writer=self.writer(MODE_DATASET)
        receipt=writer.record_calibration(self.result(),candidate_root=self.root/"missing")
        self.assertEqual(receipt.candidate_status,"dataset_only")
        self.assertIsNone(receipt.candidate_run_id)
        self.assertEqual(self.rows(writer)[0]["sample_id"],receipt.sample_id)
        self.assertEqual(inspect_dataset(writer.directory)["calibration_rows"],1)
        self.assertFalse((self.candidates/ARCHIVE_NAME).exists())
        self.assertEqual(self.live.read_bytes(),b"existing active model")

    def test_single_and_rig_persist_exact_linked_candidate_also(self):
        for mode in (MODE_SINGLE,MODE_RIG):
            plan,writer=self.writer(mode)
            row=self.result(accepted_for_learning=mode==MODE_SINGLE)
            receipt=writer.record_calibration(row,candidate_root=self.candidates)
            self.assertEqual(receipt.candidate_status,"recorded")
            archive=read_archive(self.candidates)
            saved=archive["runs"][-1]
            self.assertEqual(saved["run_id"],receipt.candidate_run_id)
            self.assertEqual(saved["dataset_sample_id"],receipt.sample_id)
            self.assertEqual(saved["dataset_session_id"],plan.session_id)
            self.assertEqual(self.rows(writer)[0]["payload"],row)
        summary=summarize_profile(read_archive(self.candidates),"demo")
        self.assertEqual((summary["total_runs"],summary["accepted_runs"]),(2,1))
        self.assertEqual(self.live.read_bytes(),b"existing active model")

    def test_wrong_fixture_and_camera_not_appended(self):
        _,writer=self.writer(MODE_RIG)
        for row in (self.result(fixture="demo-2"),self.result(camera_index=1),
                    self.result(camera_index=False),self.result(accepted_for_learning="false"),
                    self.result(dataset_sample_id="foreign"),self.result(run_id="foreign")):
            with self.assertRaises(ValueError):
                writer.record_calibration(row,candidate_root=self.candidates)
        self.assertEqual(self.rows(writer),[])
        self.assertFalse((self.candidates/ARCHIVE_NAME).exists())

    def test_missing_active_fixture_rejected(self):
        _,writer=self.writer(MODE_DATASET,active=False)
        with self.assertRaises(ValueError):
            writer.record_calibration(self.result())
        self.assertEqual(self.rows(writer),[])

    def test_candidate_root_explicit_for_learning(self):
        _,writer=self.writer(MODE_SINGLE)
        for target in (None,self.root/"missing"):
            with self.assertRaises(ValueError):
                writer.record_calibration(self.result(),candidate_root=target)
        self.assertEqual(self.rows(writer),[])

    def test_invalid_candidate_rejected_before_dataset_write(self):
        _,writer=self.writer(MODE_SINGLE)
        row=self.result(roi=[1,0,0,1])
        with self.assertRaises(ValueError):
            writer.record_calibration(row,candidate_root=self.candidates)
        self.assertEqual(self.rows(writer),[])

    def test_candidate_lock_failure_reports_retained_dataset_row(self):
        _,writer=self.writer(MODE_RIG)
        lock=self.candidates/(ARCHIVE_NAME+".lock")
        lock.write_text("other writer")
        receipt=writer.record_calibration(self.result(),candidate_root=self.candidates)
        self.assertEqual(receipt.candidate_status,"candidate_unconfirmed")
        self.assertIsNone(receipt.candidate_run_id)
        self.assertEqual(self.rows(writer)[0]["sample_id"],receipt.sample_id)
        self.assertEqual(lock.read_text(),"other writer")
        self.assertEqual(inspect_dataset(writer.directory)["count_status"],"matches")

    def test_dataset_append_failure_never_writes_candidate(self):
        _,writer=self.writer(MODE_SINGLE)
        with patch("JoLight.recognition_dataset._atomic_json",side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                writer.record_calibration(self.result(),candidate_root=self.candidates)
        self.assertFalse((self.candidates/ARCHIVE_NAME).exists())
        self.assertEqual(inspect_dataset(writer.directory)["count_status"],"mismatch")

    def test_terminal_writer_refuses_new_result(self):
        plan,writer=self.writer(MODE_DATASET)
        plan.stop()
        writer.finish(plan.snapshot(200),"finished")
        with self.assertRaises(RuntimeError):
            writer.record_calibration(self.result())
        self.assertEqual(self.rows(writer),[])


if __name__=="__main__":
    unittest.main()
