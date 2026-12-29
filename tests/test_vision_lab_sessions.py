"""Original VisionLab session actions routed to the real single-owner writers."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
import numpy as np

from JoLight.vision_store import VisionStore
from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_DATASET, MODE_SINGLE
from JoLight import visual_candidate_store as candidates
from JoLight.recognition_dataset import inspect_dataset
from JoLight.research_archive import inspect_archive
from JoLight.vision_lab_sessions import VisionLabSessions


def calibration(**changes):
    return dict(dict(fixture="demo-1",profile="demo",camera_index=0,roi=[0,0,1,1],
                     created_at=100,confidence=.8,accepted_for_learning=True,brightness_gamma=1.4),**changes)


def locator(**changes):
    return dict(dict(coordinate_space="full_frame_v2",accepted=True,
                     screen_x=.2,screen_y=.3,confidence=.4,suggested_roi=[.1,.2,.3,.4]),**changes)


def row(index=0):
    return {"phase":"sample","channel":1,"step_index":index,"metrics":{"brightness":.4}}


class VisionLabSessionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=VisionStore(self.root)
        self.sessions=VisionLabSessions(self.store)
        self.clock=100.0

    def plan(self,mode=MODE_DATASET,images=False):
        self.clock+=2
        return LongLearningPlan.create(LongLearningSettings(mode,("demo-1","demo-2"),3600,save_detection_images=images),self.clock)

    def start(self,mode=MODE_DATASET,images=False):
        plan=self.plan(mode,images)
        path=self.sessions.start_autonomy_session(plan,0,self.clock)
        plan.next_fixture(self.clock+1)
        self.sessions.checkpoint_autonomy_session(plan,self.clock+1)
        return plan,path

    def test_explicit_private_root_and_single_owned_run(self):
        self.assertEqual(list(self.root.iterdir()),[])
        plan,path=self.start()
        self.assertTrue(path.is_dir())
        with self.assertRaises((ValueError,RuntimeError)):
            self.sessions.start_autonomy_session(self.plan(),0,self.clock)
        with self.assertRaises((ValueError,RuntimeError)):
            self.sessions.start_fixture_research_session("fixture","profile",3,0,{"steps":2})
        other=VisionLabSessions(VisionStore(self.root))
        self.assertRaises((ValueError,RuntimeError),other.append_detection_sample,plan.session_id,"error","demo-1",{})

    def test_dataset_calibration_never_promotes_and_repeat_is_same_receipt(self):
        plan,path=self.start()
        # A recorded run is never silently repeated after a callback retry.
        with patch.object(self.store,"save_fixture_result",side_effect=AssertionError("candidate forbidden")):
            receipt=self.sessions.persist_calibration_result(plan,calibration(),self.clock+1)
            again=self.sessions.persist_calibration_result(plan,calibration(),self.clock+1)
        self.assertEqual(receipt,again)
        self.assertTrue(receipt.dataset_only)
        self.assertEqual(receipt.status,"dataset_only")
        self.assertFalse((self.root/candidates.ARCHIVE_NAME).exists())
        self.assertEqual(inspect_dataset(path)["calibration_rows"],1)

    def test_learning_links_candidate_to_same_session(self):
        plan,path=self.start(MODE_SINGLE)
        receipt=self.sessions.persist_calibration_result(plan,calibration(),self.clock+1)
        self.assertEqual(receipt.status,"recorded")
        self.assertFalse(receipt.dataset_only)
        raw=candidates.read_archive(self.root)["runs"]
        self.assertEqual(len(raw),1)
        self.assertEqual(raw[0]["dataset_sample_id"],receipt.sample_id)
        self.assertEqual(raw[0]["dataset_session_id"],plan.session_id)
        self.assertEqual(raw[0]["run_id"],receipt.candidate_run_id)
        self.assertFalse((self.root/"fixture_vision_profiles.json").exists())
        self.assertEqual(inspect_dataset(path)["calibration_rows"],1)

    def test_unconfirmed_candidate_receipt_no_blind_retry(self):
        plan,path=self.start(MODE_SINGLE)
        with patch.object(candidates,"append_run",side_effect=OSError("test")) as ca:
            r=self.sessions.persist_calibration_result(plan,calibration(),self.clock+1)
            r2=self.sessions.persist_calibration_result(plan,calibration(),self.clock+1)
            self.assertEqual(r,r2)
            self.assertEqual(r.status,"candidate_unconfirmed")
            self.assertEqual(ca.call_count,1)
            with self.assertRaises((ValueError,RuntimeError)):
                self.sessions.persist_calibration_result(plan,calibration(created_at=101),self.clock+1)
        self.assertEqual(inspect_dataset(path)["calibration_rows"],1)
        plan.fail("candidate unconfirmed")
        self.sessions.finish_autonomy_session(plan,"candidate unconfirmed",self.clock+2)
        self.assertTrue(inspect_dataset(path)["finish_recorded"])

    def test_wrong_plan_session_and_direct_calibration_bypass_rejected(self):
        plan,path=self.start()
        other=self.plan()
        with self.assertRaises((ValueError,RuntimeError)):
            self.sessions.persist_calibration_result(other,calibration(),self.clock+1)
        with self.assertRaises((ValueError,RuntimeError)):
            self.sessions.persist_calibration_result(None,calibration(),self.clock+1)
        for kind in ("calibration","locator"):
            with self.assertRaises((ValueError,RuntimeError)):
                self.sessions.append_detection_sample(plan.session_id,kind,"demo-1",calibration())
        self.assertEqual(inspect_dataset(path)["recorded_rows"],0)

    def test_locator_linked_private_images_and_camera_scoped_hint(self):
        plan,path=self.start(images=True)
        for stamp in (120,121):
            r=self.sessions.record_locator(plan,locator(created_at=stamp),self.clock+1,
                 source_roi=[0,0,1,1],images=(np.zeros((3,4,3),dtype=np.uint8),)*3)
            self.assertEqual(r.candidate_status,"recorded")
            self.assertEqual(len(r.image_paths),3)
        info=inspect_dataset(path,include_images=True)
        self.assertEqual((info["locator_rows"],info["reported_image_sets"]),(2,2))
        hint=self.sessions.recognition_hint("demo-1",0)
        self.assertIsNotNone(hint)
        self.assertFalse(hint["hardware_control"])
        self.assertEqual(hint["suggested_roi"],[.1,.2,.3,.4])
        self.assertIsNone(self.sessions.recognition_hint("demo-1",99))
        self.assertIsNone(self.store.load_rig_map())

    def test_locator_wrong_camera_or_image_policy_before_append(self):
        plan,path=self.start()
        for obs,images in ((locator(camera_index=1),None),
                           (locator(),(np.zeros((3,4,3),dtype=np.uint8),)*3)):
            with self.assertRaises((ValueError,RuntimeError)):
                self.sessions.record_locator(plan,obs,self.clock+1,source_roi=[0,0,1,1],images=images)
        self.assertEqual(inspect_dataset(path)["recorded_rows"],0)

    def test_locator_retry_does_not_duplicate_unconfirmed_candidate(self):
        plan,path=self.start()
        obs=locator(created_at=122)
        with patch.object(self.store,"save_locator_observation",side_effect=OSError("test")) as save:
            result=self.sessions.record_locator(plan,obs,self.clock+1,source_roi=[0,0,1,1])
            self.assertEqual(result.candidate_status,"candidate_unconfirmed")
            self.assertEqual(result,self.sessions.record_locator(plan,obs,self.clock+1,source_roi=[0,0,1,1]))
            self.assertEqual(save.call_count,1)
            with self.assertRaises(ValueError):
                self.sessions.record_locator(plan,dict(obs,screen_x=.5),self.clock+1,source_roi=[0,0,1,1])
        self.assertEqual(inspect_dataset(path)["locator_rows"],1)

    def test_original_callback_uses_explicit_owner(self):
        from JoLight.vision_autonomy import persist_calibration_result
        plan,path=self.start()
        r=persist_calibration_result(self.sessions,plan,calibration(),self.clock+1)
        self.assertEqual(r.status,"dataset_only")
        self.assertEqual(inspect_dataset(path)["calibration_rows"],1)
        with self.assertRaises(TypeError):
            persist_calibration_result(self.store,plan,calibration(),self.clock+1)

    def test_finish_terminal_only_and_no_path_based_reopen(self):
        plan,path=self.start()
        with self.assertRaises(ValueError):
            self.sessions.finish_autonomy_session(plan,"running",self.clock+1)
        plan.stop("stop")
        self.sessions.finish_autonomy_session(plan,"stop",self.clock+2)
        self.assertTrue(inspect_dataset(path)["finish_recorded"])
        with self.assertRaises((ValueError,RuntimeError)):
            self.sessions.append_detection_sample(plan.session_id,"error","demo-1",{})
        self.assertFalse((self.root/"autonomy_checkpoint.json").exists())

    def research(self):
        return self.sessions.start_fixture_research_session("fixture","profile",3,0,{"steps":2})

    def test_in_process_pause_resume_uses_same_owned_writer(self):
        folder=self.research()
        self.sessions.append_fixture_research_observation(folder,row())
        self.sessions.pause_fixture_research(folder,{"next_index":1,"observation_count":1})
        checkpoint=self.sessions.load_fixture_research_checkpoint()
        self.assertEqual(checkpoint["state"]["next_index"],1)
        with self.assertRaises((ValueError,RuntimeError)):
            self.sessions.append_fixture_research_observation(folder,row(1))
        resume=self.sessions.resume_fixture_research(folder)
        self.assertTrue(resume.fresh_validation_required)
        self.assertFalse(resume.hardware_control)
        self.assertEqual(len(resume.observations),1)
        self.sessions.append_fixture_research_observation(folder,row(1))
        self.sessions.finish_fixture_research(folder,{"next_index":2,"observation_count":2},{"fixture":"fixture"})
        self.assertTrue(inspect_archive(folder)["finish_recorded"])
        self.assertEqual(inspect_archive(folder)["recorded_rows"],2)
        self.assertIsNone(self.sessions.load_fixture_research_checkpoint())

    def test_research_failed_resume_does_not_open_foreign_or_restarted_archive(self):
        folder=self.research()
        self.sessions.append_fixture_research_observation(folder,row())
        self.sessions.pause_fixture_research(folder,{"next_index":1,"observation_count":1})
        other=VisionLabSessions(VisionStore(self.root))
        self.assertIsNone(other.load_fixture_research_checkpoint())
        with self.assertRaises((ValueError,RuntimeError)):
            other.resume_fixture_research(folder)
        foreign=self.root/"foreign";foreign.mkdir()
        with self.assertRaises((ValueError,RuntimeError)):
            self.sessions.resume_fixture_research(foreign)
        self.assertTrue(self.sessions.load_fixture_research_checkpoint())

    def test_same_size_sample_change_refuses_in_process_resume(self):
        folder=self.research()
        self.sessions.append_fixture_research_observation(folder,row())
        self.sessions.pause_fixture_research(folder,{"next_index":1,"observation_count":1})
        file=folder/"samples.jsonl"
        raw=file.read_bytes();changed=raw.replace(b"0.4",b"0.7")
        self.assertEqual(len(changed),len(raw))
        self.assertNotEqual(changed,raw);file.write_bytes(changed)
        with self.assertRaises((ValueError,RuntimeError)):
            self.sessions.resume_fixture_research(folder)
        receipt=self.sessions.abandon_fixture_research(folder)
        self.assertEqual(receipt.status,"unfinished")
        self.assertFalse(inspect_archive(folder)["finish_recorded"])
        self.assertNotEqual(self.research(),folder)

    def test_dataset_abandon_does_not_fake_finish(self):
        plan,path=self.start()
        receipt=self.sessions.abandon_autonomy_session(plan)
        self.assertEqual(receipt.status,"unfinished")
        self.assertFalse(inspect_dataset(path)["finish_recorded"])
        plan2=self.plan()
        self.assertNotEqual(self.sessions.start_autonomy_session(plan2,0,self.clock),path)

if __name__=="__main__":
    unittest.main()
