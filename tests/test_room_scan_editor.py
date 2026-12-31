import json
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace

from JoLight.room_editor_model import RoomEditorModel
from JoLight.spatial_demo import example_room
from JoLight.room_editor import export_room, load_room


class ScanEditorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "sample.obj"
        self.path.write_text("v 0 0 0\nv 8 6 3\nv 2 2 1\nv 3 2 1.5\n")
        room = example_room()
        room.objects["box"] = replace(room.objects["box"], group="3D-Scan")
        self.model = RoomEditorModel(room)

    def test_preview_commit_one_undo_and_preserves_manual_objects(self):
        before = self.model.snapshot()
        preview = self.model.preview_scan(self.path, up_axis="Z")
        self.assertEqual(preview.format, "obj")
        self.assertGreater(preview.objects, 0)
        self.assertEqual(before, self.model.snapshot())
        self.model.import_scan(preview)
        self.assertEqual(self.model.room.objects["box"].group, "3D-Scan")
        self.assertEqual(self.model.snapshot()["fixtures"], before["fixtures"])
        self.assertGreater(len(self.model.room.objects), len(before["objects"]))
        self.assertTrue(self.model.undo())
        self.assertEqual(self.model.snapshot(), before)
        self.assertFalse(self.model.undo())

    def test_collisions_get_unique_names_and_ids(self):
        self.model.import_scan(self.model.preview_scan(self.path, up_axis="Z"))
        first = self.model.snapshot()
        self.model.import_scan(self.model.preview_scan(self.path, up_axis="Z"))
        rows = self.model.snapshot()["objects"]
        self.assertEqual(len({o["name"] for o in rows}), len(rows))
        self.assertEqual(len({o["id"] for o in rows}), len(rows))
        self.assertEqual(rows[:len(first["objects"])], first["objects"])

    def test_stale_preview_refused_without_mutation(self):
        preview = self.model.preview_scan(self.path, up_axis="Z")
        self.model.add_zone()
        current = self.model.snapshot()
        with self.assertRaises(ValueError):
            self.model.import_scan(preview)
        self.assertEqual(self.model.snapshot(), current)

    def test_explicit_adopt_updates_main_zone_without_repositioning(self):
        self.path.write_text("v 0 0 0\nv 12 10 5\nv 2 2 1\n")
        before = self.model.snapshot()
        preview = self.model.preview_scan(self.path, up_axis="Z", adopt_room_size=True)
        self.model.import_scan(preview)
        room = self.model.room
        self.assertEqual((room.width,room.depth,room.height), (12,10,5))
        self.assertEqual(room.zones["room"].width,12)
        self.assertEqual(before["fixtures"],self.model.snapshot()["fixtures"])

    def test_boundary_voxel_columns_fit_adopted_room(self):
        self.path.write_text("v 0 0 0\nv 8 6 3\nv 8 2 1\nv 2 6 1\n")
        original = self.model.room
        self.model.import_scan(self.model.preview_scan(self.path, up_axis="Z", adopt_room_size=True))
        current = self.model.room
        self.assertEqual((current.width,current.depth),(8,6))
        self.assertEqual(current.objects["box"],original.objects["box"])
        for o in current.objects.values():
            if o.id == "box":
                continue
            self.assertLessEqual(o.x+o.width/2,current.width+1e-8)
            self.assertLessEqual(o.y+o.depth/2,current.depth+1e-8)
            self.assertGreaterEqual(o.x-o.width/2,-1e-8)
            self.assertGreaterEqual(o.y-o.depth/2,-1e-8)

    def test_too_small_adoption_refused(self):
        self.path.write_text("v 0 0 0\nv 1 1 2\nv .5 .5 1\n")
        before = self.model.snapshot()
        with self.assertRaises(ValueError):
            self.model.preview_scan(self.path, up_axis="Z", adopt_room_size=True)
        self.assertEqual(before,self.model.snapshot())
        self.assertFalse(self.model.undo())

    def test_roomplan_openings_and_export(self):
        p = self.path.with_suffix(".json")
        item = {"category":"door", "dimensions":[1,2,.1],
                "transform":[1,0,0,0,0,1,0,0,0,0,1,0,2,1,2,1]}
        p.write_text(json.dumps({"doors":[item,item]}))
        preview = self.model.preview_scan(p)
        self.model.import_scan(preview)
        doors = [o for o in self.model.room.objects.values() if o.type=="door"]
        self.assertEqual(len(doors),2)
        self.assertTrue(all(not o.beam_blocking for o in doors))
        out = self.path.with_name("export.json")
        export_room(self.model,out)
        self.assertEqual(load_room(out),self.model.room)
        self.assertNotIn(str(p),out.read_text())

    def test_corrupted_obj_preview_does_not_adopt_incomplete_room(self):
        self.path.write_text("v 0 0 0\nv 12 10 5\nv 4 3 2\nv 50 broken 8\n")
        before=self.model.snapshot()
        with self.assertRaises(ValueError):
            self.model.preview_scan(self.path, up_axis="Z",adopt_room_size=True)
        self.assertEqual(self.model.snapshot(),before)
        self.assertFalse(self.model.undo())

    def test_malformed_roomplan_is_a_normal_preview_error(self):
        p=self.path.with_suffix(".json")
        p.write_text(json.dumps({"walls":[None]}))
        before=self.model.snapshot()
        with self.assertRaises(ValueError):
            self.model.preview_scan(p)
        self.assertEqual(self.model.snapshot(),before)
        self.assertFalse(self.model.undo())

    def test_invalid_scan_does_not_change_history(self):
        self.path.write_text("v nan 0 0\n")
        before = self.model.snapshot()
        with self.assertRaises(ValueError):
            self.model.preview_scan(self.path,up_axis="Z")
        self.assertEqual(before,self.model.snapshot())
        self.assertFalse(self.model.undo())


if __name__ == "__main__":
    unittest.main()
