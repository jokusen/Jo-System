"""Public VisionStore entry point: use the existing candidate/session writers."""
import json
from pathlib import Path
import tempfile
import unittest

from JoLight import visual_candidate_store as vc, locator_candidate_store as lc
from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_DATASET
from JoLight.research_archive import inspect_archive
from JoLight.recognition_dataset import inspect_dataset
from JoLight.vision_session_store import read_show_session

try:
    from JoLight.vision_store import VisionStore, MOTION_ARCHIVE
except ImportError:
    VisionStore = None
    MOTION_ARCHIVE = "motion_probe_candidates.json"


def run(**changes):
    return dict(dict(fixture="demo-1", profile="demo", camera_index=0,
                     roi=[0, 0, 1, 1], created_at=100, confidence=.8,
                     accepted_for_learning=True, brightness_gamma=1.4), **changes)


def locator(stamp, **changes):
    return dict(dict(created_at=stamp, camera_index=0, coordinate_space="full_frame_v2",
                     accepted=True, screen_x=.2, screen_y=.3, confidence=.4,
                     suggested_roi=[.1, .2, .3, .4]), **changes)


def beam(stamp, **changes):
    return dict(dict(created_at=stamp, accepted=True, pan=.3, tilt=.4, score=.9,
                     brightness=.1, signal_to_noise=4, coverage=.03,
                     overexposed_fraction=.01, centroid_x=.2, centroid_y=.3), **changes)


class VisionStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.assertIsNotNone(VisionStore, "public VisionStore interface missing")
        self.store = VisionStore(self.root)

    def test_explicit_root_without_creation_on_read(self):
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertIsNone(self.store.model_result("demo"))
        self.assertIsNone(self.store.fixture_result("demo-1"))
        self.assertEqual(self.store.all_profiles(), {})
        self.assertEqual(self.store.load_motion_probe_learning(), {})
        self.assertIsNone(self.store.load_rig_map())
        self.assertIsNone(self.store.locator_candidate("demo-1",0))
        self.assertIsNone(self.store.beam_candidate("demo-1"))
        self.assertEqual(list(self.root.iterdir()), [])
        with self.assertRaises((ValueError, FileNotFoundError)):
            VisionStore(self.root / "not-created")
        self.assertFalse((self.root / "not-created").exists())

    def test_same_candidate_archive_and_no_live_update(self):
        legacy = self.root / "fixture_vision_profiles.json"
        legacy.write_text("unchanged")
        result = self.store.save_fixture_result(run())
        vc.append_run(self.root, run(accepted_for_learning=False))
        self.assertEqual(Path(result), self.root / vc.ARCHIVE_NAME)
        self.assertEqual(len(vc.read_archive(self.root)["runs"]), 2)
        model = self.store.model_result("demo")
        self.assertEqual((model["total_runs"], model["accepted_runs"]), (2, 1))
        self.assertFalse(model["profile_promotion_authorized"])
        self.assertEqual(legacy.read_text(), "unchanged")

    def test_fixture_summary_does_not_mix_other_units(self):
        self.store.save_fixture_result(run())
        self.store.save_fixture_result(run(fixture="demo-2", brightness_gamma=3.0))
        self.assertAlmostEqual(self.store.fixture_result("demo-1")["brightness_gamma"], 1.4)
        self.assertEqual(set(self.store.all_profiles()), {"demo-1", "demo-2"})
        self.assertEqual(self.store.learning_summary()["runs"], 2)

    def test_fixture_summary_does_not_mix_profile_versions(self):
        self.store.save_fixture_result(run())
        self.store.save_fixture_result(run(profile="new-demo", created_at=101, brightness_gamma=2.0))
        result = self.store.fixture_result("demo-1")
        self.assertEqual(result["profile"], "new-demo")
        self.assertEqual(result["total_runs"], 1)

    def test_read_corruption_not_missing_or_replaced(self):
        path = self.root / vc.ARCHIVE_NAME
        path.write_text("{bad")
        with self.assertRaises(ValueError):
            self.store.model_result("demo")
        with self.assertRaises(ValueError):
            self.store.save_fixture_result(run())
        self.assertEqual(path.read_text(), "{bad")

    def test_locator_candidates_do_not_replace_rig(self):
        self.store.save_rig_map([{"fixture":"demo-1","screen_x":.4,"screen_y":.5}],0,(0,0,1,1))
        rig = (self.root / "rig_camera_map.json").read_bytes()
        self.store.save_locator_observation("demo-1", locator(1))
        self.store.save_locator_observation("demo-1", locator(2, screen_x=.4))
        self.store.save_locator_observation("demo-1", locator(3, camera_index=1, screen_x=.9))
        hint = self.store.locator_candidate("demo-1", 0)
        self.assertAlmostEqual(hint["screen_x"], .3)
        self.assertTrue(hint["historical_candidate_available"])
        self.assertFalse(hint["physical_location_verified"])
        self.assertEqual((self.root / "rig_camera_map.json").read_bytes(), rig)
        self.assertEqual(len(lc.read_history(self.root, "locator")["fixtures"]["demo-1"]["observations"]), 3)

    def test_beam_candidate_never_live_pose(self):
        self.store.save_beam_target_observation("demo-1", beam(1))
        hint = self.store.beam_candidate("demo-1")
        self.assertEqual(hint["best_recorded_pose"]["pan"], .3)
        self.assertFalse(hint["physical_clearance_verified"])
        self.assertFalse((self.root / "beam_target_learning.json").exists())

    def test_new_research_run_uses_existing_writer(self):
        writer = self.store.start_fixture_research_session("demo-1", "demo", 11, 0,{})
        writer.append({"step_index":0,"phase":"baseline","channel":1,"metrics":{}})
        writer.checkpoint({"observation_count":1,"next_index":1})
        self.assertEqual(writer.directory.parent, self.root / "fixture_research")
        self.assertEqual(inspect_archive(writer.directory)["count_status"],"matches")
        self.assertFalse((self.root / "active_fixture_research.json").exists())

    def test_dataset_uses_existing_writer_and_no_resume_pointer(self):
        plan = LongLearningPlan.create(LongLearningSettings(MODE_DATASET,("demo-1",),60),100)
        writer = self.store.start_autonomy_session(plan.snapshot(100),0)
        writer.append("locator","demo-1",{})
        self.assertEqual(writer.directory.parent,self.root / "recognition_datasets")
        self.assertEqual(inspect_dataset(writer.directory)["recorded_rows"],1)
        self.assertFalse((self.root / "active_long_learning.json").exists())
        with self.assertRaises(FileExistsError):
            self.store.start_autonomy_session(plan.snapshot(100),0)

    def test_show_roundtrip_uses_original_layout(self):
        p = self.store.save_show_session({"frames":2,"score":70})
        self.assertEqual(Path(p).parent,self.root / "sessions")
        self.assertEqual(read_show_session(p)["summary"]["frames"],2)

    def test_motion_candidate_original_counter_format_and_legacy_untouched(self):
        active = self.root / "motion_probe_learning.json"
        active.write_text("legacy")
        states = {"demo":{"pan_tilt_plus90":{"observations":2,"visible_successes":1,
                   "failures":1,"selected":1,"span_sum_px":5.5,"timeouts":2}}}
        self.store.save_motion_probe_learning(states)
        self.assertEqual(self.store.load_motion_probe_learning(),states)
        self.assertEqual(active.read_text(),"legacy")
        self.assertTrue((self.root/MOTION_ARCHIVE).exists())

    def test_motion_invalid_state_cannot_erase_history(self):
        self.store.save_motion_probe_learning({"demo":{"s":{"timeouts":1}}})
        path = self.root / MOTION_ARCHIVE
        old = path.read_bytes()
        for row in ({"timeouts": True},{"span_sum_px": float("nan")},
                    {"observations":1,"visible_successes":2}, {"unknown":1}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.store.save_motion_probe_learning({"demo":{"s":row}})
            self.assertEqual(path.read_bytes(),old)
        path.write_text("{bad")
        with self.assertRaises(ValueError):
            self.store.save_motion_probe_learning({})
        self.assertEqual(path.read_text(),"{bad")

    def test_motion_counters_cannot_regress_or_drop_profile(self):
        self.store.save_motion_probe_learning({"demo":{"s":{"timeouts":2}}})
        path = self.root / MOTION_ARCHIVE
        previous = path.read_bytes()
        for bad in ({}, {"demo":{}}, {"demo":{"s":{"timeouts":1}}}):
            with self.assertRaises(ValueError):
                self.store.save_motion_probe_learning(bad)
            self.assertEqual(path.read_bytes(),previous)
        self.store.save_motion_probe_learning({"demo":{"s":{"timeouts":3}}})
        self.assertEqual(self.store.load_motion_probe_learning()["demo"]["s"]["timeouts"],3)

    def test_virtual_brightness_falls_back_only_for_missing_data(self):
        self.assertEqual(self.store.preview_brightness("demo-1",(200,100,0),.5),(100,50,0))
        self.store.save_fixture_result(run(brightness_gamma=2.0))
        self.assertEqual(self.store.preview_brightness("demo-1",(200,100,0),.5),(50,25,0))
        (self.root/vc.ARCHIVE_NAME).write_text("{invalid")
        with self.assertRaises(ValueError):
            self.store.preview_brightness("demo-1",(200,100,0),.5)

    def test_existing_symlinks_refused(self):
        with tempfile.TemporaryDirectory() as external:
            target = Path(external) / "file"
            target.write_text("untouched")
            for name in (vc.ARCHIVE_NAME, MOTION_ARCHIVE):
                link = self.root / name
                try: link.symlink_to(target)
                except OSError: self.skipTest("symlinks unavailable")
            with self.assertRaises(ValueError):
                self.store.save_fixture_result(run())
            with self.assertRaises(ValueError):
                self.store.save_motion_probe_learning({})
            self.assertEqual(target.read_text(),"untouched")
            (self.root/"fixture_research").symlink_to(external, target_is_directory=True)
            with self.assertRaises(ValueError):
                self.store.start_fixture_research_session("demo-1","demo",11,0,{})

    def test_root_replacement_refused(self):
        old = self.root.with_name(self.root.name + "-old")
        self.root.rename(old)
        self.addCleanup(old.rmdir)
        self.root.mkdir()
        with self.assertRaises(ValueError):
            self.store.save_fixture_result(run())
        self.assertEqual(list(self.root.iterdir()),[])


if __name__ == "__main__":
    unittest.main()
