import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from JoLight.spatial_demo import example_room
from JoLight.spatial import FixturePose, RoomModel
from JoLight.room_editor_model import RoomEditorModel, parse_room

class RoomEditorTests(unittest.TestCase):
    def setUp(self):
        room=example_room()
        room.fixtures["Mover"]=replace(room.fixtures["Mover"],pan_gain=1.7,tilt_gain=.8)
        room.objects["box"]=replace(room.objects["box"],beam_blocking=False,light_behavior="ignore",group="custom")
        self.editor=RoomEditorModel(room)

    def test_resize_zone_pose_and_undo(self):
        original=self.editor.snapshot()
        self.editor.resize(2,2,2)
        room=self.editor.room
        self.assertEqual((room.width,room.depth,room.height),(2,2,2))
        self.assertEqual((room.zones["room"].width,room.zones["room"].depth),(2,2))
        self.assertEqual(room.fixtures["Mover"].x,2)
        self.assertEqual(room.fixtures["Mover"].pan_gain,1.7)
        self.assertTrue(self.editor.undo())
        self.assertEqual(self.editor.snapshot(),original)
        self.assertTrue(self.editor.redo())
        self.assertEqual(self.editor.room.width,2)

    def test_duplicate_preserves_optical_properties(self):
        oid=self.editor.duplicate_object("box")
        obj=self.editor.room.objects[oid]
        self.assertNotEqual(oid,"box")
        self.assertEqual(obj.group,"custom")
        self.assertFalse(obj.beam_blocking)
        self.assertEqual(obj.light_behavior,"ignore")
        self.editor.rotate_object_90(oid)
        self.assertEqual(self.editor.room.objects[oid].rotation_deg,90)
        self.editor.object_to_floor(oid)
        self.assertEqual(self.editor.room.objects[oid].z,0)

    def test_zone_delete_restores_fixture_reference(self):
        self.editor.delete_zone("dancefloor")
        self.assertEqual(self.editor.room.fixtures["Mover"].target_zone,"room")
        self.assertNotIn("dancefloor",self.editor.room.zones)
        self.editor.undo()
        self.assertEqual(self.editor.room.fixtures["Mover"].target_zone,"dancefloor")
        with self.assertRaises(ValueError):
            self.editor.delete_zone("room")

    def test_arrange_explicit_selection_without_hazer(self):
        room=self.editor.room
        room.fixtures["hazer"]=FixturePose("hazer","haze",3,3,0,"room")
        room.fixtures["untouched"]=FixturePose("untouched","fixture",5,5,0,"room")
        doc=RoomEditorModel(room)
        self.assertEqual(doc.auto_arrange(["Mover","hazer"]),["Mover"])
        self.assertEqual(doc.room.fixtures["Mover"].x,3)
        self.assertEqual(doc.room.fixtures["Mover"].y,.6)
        self.assertEqual(doc.room.fixtures["hazer"],room.fixtures["hazer"])
        self.assertEqual(doc.room.fixtures["untouched"],room.fixtures["untouched"])

    def test_invalid_operation_keeps_history_and_room(self):
        before=self.editor.snapshot()
        for call in (lambda: self.editor.resize(float("nan"),2,3),
                     lambda: self.editor.center_fixture("Mover","not-a-zone"),
                     lambda: self.editor.add_object_type("unknown"),
                     lambda: self.editor.auto_arrange(["Mover","Mover"])):
            with self.assertRaises(ValueError): call()
            self.assertEqual(before,self.editor.snapshot())
            self.assertFalse(self.editor.undo())

    def test_undo_limit_and_new_edit_discards_redo(self):
        for _ in range(41):
            self.editor.add_zone()
        self.assertEqual(len(self.editor.room.zones),43)
        for _ in range(40):
            self.assertTrue(self.editor.undo())
        self.assertFalse(self.editor.undo())
        self.assertEqual(len(self.editor.room.zones),3)
        self.editor.add_object_type("stage")
        self.assertFalse(self.editor.redo())

    def test_roundtrip_and_duplicate_rejected(self):
        raw=self.editor.snapshot()
        model=parse_room(raw)
        self.assertEqual(model.fixtures["Mover"].tilt_gain,.8)
        self.assertEqual(model.objects["box"].light_behavior,"ignore")
        raw["fixtures"].append(dict(raw["fixtures"][0]))
        with self.assertRaises(ValueError): parse_room(raw)
        raw=self.editor.snapshot()
        raw["room"]["width"]=True
        with self.assertRaises(ValueError): parse_room(raw)

    def test_cli_writes_no_input_and_output_is_loadable(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"room.json"
            dst=Path(tmp)/"preview.json"
            src.write_text(json.dumps(self.editor.snapshot()))
            before=src.read_bytes()
            r=subprocess.run([sys.executable,"-B","-m","JoLight.room_editor_model",str(src),
                              "--resize","3","4","2.8","--add-object","stage","--arrange","Mover"],
                             capture_output=True,text=True,check=True)
            self.assertEqual(src.read_bytes(),before)
            self.assertEqual(list(Path(tmp).iterdir()),[src])
            dst.write_text(r.stdout)
            reopened=RoomModel.load(str(dst))
            self.assertEqual((reopened.width,reopened.depth),(3,4))
            self.assertEqual(reopened.fixtures["Mover"].pan_gain,1.7)
            self.assertEqual(len(reopened.objects),2)

if __name__=="__main__":
    unittest.main()
