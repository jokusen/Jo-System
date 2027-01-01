import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from JoLight.setup_model import SetupDocument

def fixture(name, address=1, **kw):
    return dict(name=name, profile="superfly_5", address=address, **kw)

def pose(name):
    return dict(name=name, kind="effect", x=1, y=2, z=3, target_zone="room")

def doc(fixtures=None, poses=None):
    return SetupDocument({"fixtures": fixtures if fixtures is not None else [fixture("A")]},
                         {"fixtures": poses if poses is not None else [pose("A")],
                          "zones": [{"name": "room"}]})

class SetupTests(unittest.TestCase):
    def test_address_first_fit_and_ignore(self):
        d = doc([fixture("A"), fixture("B", 11)])
        self.assertEqual(d.next_free_address("superfly_5"), 6)
        self.assertEqual(d.next_free_address("superfly_5", ignore_name="A"), 1)
        self.assertEqual(d.next_free_address("hz200_2"), 6)
        self.assertFalse(d.report()["physical_setup_verified"])

    def test_failed_edit_preserves_old_state(self):
        d = doc([fixture("A"), fixture("B", 11)], [pose("A"), pose("B")])
        before = copy.deepcopy(d.report())
        with self.assertRaises(ValueError):
            d.upsert_fixture(fixture("C", 11), "A", pose("C"))
        self.assertEqual(d.report(), before)

    def test_rename_carries_pose_and_disabled_does_not_reserve(self):
        d = doc([fixture("A"), fixture("B", 6, enabled=False)])
        d.upsert_fixture(fixture("C", 1), "A")
        rows = d.report()["fixtures"]
        self.assertEqual([r["name"] for r in rows], ["C", "B"])
        self.assertEqual(rows[0]["pose"]["name"], "C")
        self.assertEqual(d.next_free_address("superfly_5"), 6)
        self.assertEqual(d.report()["missing_poses"], ["B"])

    def test_reject_invalid_patch(self):
        for rows in ([fixture("A", True)], [fixture("A", 509)],
                     [fixture("A", enabled="false")], [fixture("A", universe=2)],
                     [fixture("A"), fixture("A", 6)], [fixture("A", home_pan=float("nan"))]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                doc(rows)
        with self.assertRaises(ValueError):
            doc([fixture("A"), fixture("B", 5)])
        with self.assertRaises(ValueError):
            doc([fixture("A")], [pose("A"), pose("A")])

    def test_explicit_device_identity_survives_detached_copy_and_rename(self):
        d = doc([fixture("A", device_instance_id="synthetic-unit-1")])
        self.assertEqual(d.validated_patches()[0].stable_instance_id,"synthetic-unit-1")
        d.upsert_fixture(fixture("Renamed", 6, device_instance_id="synthetic-unit-1"),"A")
        self.assertEqual(d.validated_patches()[0].stable_instance_id,"synthetic-unit-1")
        self.assertNotIn("synthetic-unit-1",json.dumps(d.report()))

    def test_duplicate_or_invalid_device_id_cannot_be_committed(self):
        for bad in (True, 123, "", "   ", "a\nb", "a"*161):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                doc([fixture("A",device_instance_id=bad)])
        for candidate in ("unit", " unit "):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                doc([fixture("A",device_instance_id="unit"),
                     fixture("B",6,device_instance_id=candidate,enabled=False)])
        # Explicit IDs must not collide with existing deterministic legacy IDs.
        legacy = doc().validated_patches()[0].stable_instance_id
        with self.assertRaises(ValueError):
            doc([fixture("A"),fixture("B",6,device_instance_id=legacy)])
        d = doc([fixture("A", device_instance_id="unit"),fixture("B",6)])
        before = d.validated_patches()
        with self.assertRaises(ValueError):
            d.upsert_fixture(fixture("B",6,device_instance_id="unit"),"B")
        self.assertEqual(d.validated_patches(),before)

    def test_preview_preserves_settings_and_flags_unmatched_poses(self):
        d = doc([fixture("A", invert_pan=True, home_pan=.7, zone="front", side="left")],
                [pose("A"), dict(pose("orphan"), target_zone="missing")])
        r = d.report()
        self.assertTrue(r["fixtures"][0]["invert_pan"])
        self.assertEqual(r["fixtures"][0]["home_pan"], .7)
        self.assertEqual(r["fixtures"][0]["zone"], "front")
        self.assertEqual(r["unmatched_poses"], ["orphan"])
        self.assertEqual(r["unknown_target_zones"], ["orphan"])
        with self.assertRaises(ValueError):
            d.upsert_fixture(fixture("orphan"), "A")
        self.assertEqual(r, d.report())
        with self.assertRaises(ValueError):
            SetupDocument({}, {"fixtures":[]})

    def test_full_universe_and_last_channel(self):
        d = doc([dict(name="A", profile="hz200_2", address=i) | {"name": str(i)}
                 for i in range(1, 512, 2)])
        with self.assertRaises(ValueError):
            d.next_free_address("hz200_2")
        d = doc([fixture("A", 508)])
        self.assertEqual(d.report()["fixtures"][0]["end_address"], 512)

    def test_cli_no_source_changes_and_missing_pose(self):
        data = {"patch": {"fixtures": [fixture("A")]}, "room": {"fixtures": [], "zones": []},
                "suggest_profile": "superfly_5"}
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "setup.json"
            p.write_text(json.dumps(data))
            before = p.read_bytes()
            run = subprocess.run([sys.executable, "-B", "-m", "JoLight.setup_model", str(p)],
                                 capture_output=True, text=True, check=True)
            result = json.loads(run.stdout)
            self.assertEqual(result["next_free_address"], 6)
            self.assertEqual(result["missing_poses"], ["A"])
            self.assertEqual(p.read_bytes(), before)
            self.assertEqual(list(Path(tmp).iterdir()), [p])
            p.write_text('{"patch":{},"patch":{},"room":{}}')
            run = subprocess.run([sys.executable, "-B", "-m", "JoLight.setup_model", str(p)],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)

if __name__ == "__main__":
    unittest.main()
