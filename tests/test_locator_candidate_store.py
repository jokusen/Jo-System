import json
from pathlib import Path
import tempfile
import unittest

from JoLight import locator_history as history

try:
    from JoLight.locator_candidate_store import append_observation, read_history, FILENAMES
except ImportError:
    append_observation = read_history = None
    FILENAMES = {"locator":"locator_candidates.json","beam":"beam_target_candidates.json"}


def locator(stamp=1, **changes):
    return dict({"created_at":stamp,"camera_index":0,"coordinate_space":"full_frame_v2",
                 "accepted":True,"screen_x":.2,"screen_y":.3,"confidence":.4,
                 "suggested_roi":[.1,.2,.3,.4]}, **changes)


def beam(stamp=1, **changes):
    return dict({"created_at":stamp,"accepted":True,"pan":.3,"tilt":.4,"score":.9,
                 "brightness":.1,"signal_to_noise":4,"coverage":.03,
                 "overexposed_fraction":.01,"centroid_x":.2,"centroid_y":.3}, **changes)


class LocatorCandidateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def append(self, kind, row, fixture="demo"):
        self.assertIsNotNone(append_observation,"candidate writer missing")
        return append_observation(self.root,kind,fixture,row)

    def test_locator_separates_cameras_and_legacy(self):
        self.append("locator",locator())
        self.append("locator",locator(2,screen_x=.4))
        self.append("locator",locator(3,camera_index=1,screen_x=.9))
        self.append("locator",locator(4,coordinate_space="crop"))
        raw = read_history(self.root,"locator")
        r = history.summarize_locator(raw,"demo",0)
        self.assertEqual(r["coordinate_observations"],2)
        self.assertAlmostEqual(r["screen_x"],.3)
        self.assertTrue(r["historical_candidate_available"])
        self.assertFalse(r["physical_location_verified"])
        self.assertEqual(r["legacy_coordinate_observations"],1)

    def test_beam_best_is_only_historical(self):
        self.append("beam",beam(score=.6))
        self.append("beam",beam(2,score=.9,pan=.7))
        self.append("beam",beam(3,accepted=False,score=1,pan=.1))
        r = history.summarize_beam_targets(read_history(self.root,"beam"),"demo")
        self.assertEqual(r["best_recorded_pose"]["pan"],.7)
        self.assertFalse(r["physical_clearance_verified"])
        self.assertFalse(r["hardware_control"])

    def test_reject_string_flags_and_invalid_thresholds(self):
        for kind,row in (("locator",locator(accepted="false")),
                         ("beam",beam(accepted="false")),
                         ("beam",beam(brightness=.001))):
            with self.assertRaises(ValueError):
                self.append(kind,row)
            self.assertFalse((self.root/FILENAMES[kind]).exists())

    def test_duplicate_and_conflict_do_not_inflate_history(self):
        self.append("locator",locator())
        p = self.root/FILENAMES["locator"]
        original = p.read_bytes()
        for row in (locator(),locator(screen_x=.7)):
            with self.assertRaises(ValueError):
                self.append("locator",row)
        self.assertEqual(p.read_bytes(),original)

    def test_corruption_and_wrong_kind_preserved(self):
        path = self.root/FILENAMES["locator"]
        for raw in (b'{invalid',b'{"version":1,"kind":"wrong","fixtures":{}}'):
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.append("locator",locator())
            self.assertEqual(path.read_bytes(),raw)

    def test_live_files_are_never_written(self):
        files = [self.root/n for n in ("rig_camera_map.json","beam_target_learning.json",
                                       "fixture_recognition_models.json")]
        for f in files:
            f.write_bytes(b"untouched")
        self.append("locator",locator())
        self.append("beam",beam())
        self.assertTrue(all(f.read_bytes()==b"untouched" for f in files))

    def test_full_fixture_history_refuses_loss(self):
        self.append("beam",beam())
        path = self.root/FILENAMES["beam"]
        raw = read_history(self.root,"beam")
        raw["fixtures"]["demo"]["observations"] = [beam(i) for i in range(160)]
        path.write_text(json.dumps(raw))
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            self.append("beam",beam(161))
        self.assertEqual(path.read_bytes(),before)

    def test_read_validates_all_fixtures(self):
        self.append("locator",locator())
        p = self.root/FILENAMES["locator"]
        raw = read_history(self.root,"locator")
        raw["fixtures"]["other"] = {"observations":[locator(accepted="false")]}
        p.write_text(json.dumps(raw))
        with self.assertRaises(ValueError):
            read_history(self.root,"locator")

    def test_existing_lock_not_removed(self):
        lock = self.root/(FILENAMES["beam"]+".lock")
        lock.write_text("active")
        with self.assertRaises(FileExistsError):
            self.append("beam",beam())
        self.assertEqual(lock.read_text(),"active")

if __name__ == "__main__":
    unittest.main()
