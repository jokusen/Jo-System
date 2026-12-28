import unittest
from dataclasses import replace

from JoLight.room_editor_model import RoomEditorModel, parse_room
from JoLight.spatial_demo import example_room
from JoLight.spatial import FixturePose, Zone
from JoLight.venue_audit import analyze_room


class RoomPropertiesTests(unittest.TestCase):
    def setUp(self):
        room = example_room()
        room.fixtures["Mover"] = replace(room.fixtures["Mover"], pan_gain=1.7)
        room.fixtures["haze"] = FixturePose("haze","haze",.5,.5,.5,"room")
        room.zones["custom"] = Zone("custom","Custom",5,5,1,1)
        self.model = RoomEditorModel(room)

    def test_exact_fixture_fields_preserve_other_properties(self):
        before = self.model.snapshot()
        self.model.edit_geometry("fixture","Mover",x=2.2,y=1.5,z=2.8,
                                 beam_radius_m=.6,target_zone="custom")
        pose = self.model.room.fixtures["Mover"]
        self.assertEqual((pose.x,pose.y,pose.z,pose.beam_radius_m,pose.target_zone),
                         (2.2,1.5,2.8,.6,"custom"))
        self.assertEqual(pose.pan_gain,1.7)
        self.assertTrue(self.model.undo())
        self.assertEqual(self.model.snapshot(),before)
        self.assertFalse(self.model.undo())

    def test_object_fields_and_optical_semantics(self):
        self.model.edit_geometry("object","box",name="Screen",group="Decor",
                                 width=2,height=1.5,rotation_deg=-90,light_behavior="target")
        obj = self.model.room.objects["box"]
        self.assertEqual((obj.name,obj.group,obj.width,obj.height,obj.rotation_deg),
                         ("Screen","Decor",2,1.5,270))
        self.assertEqual(obj.light_behavior,"target")
        self.assertTrue(obj.beam_blocking)
        self.assertFalse(analyze_room(self.model.snapshot())["objects"][0]["effective_blocking"])
        self.model.edit_geometry("object","box",light_behavior="ignore")
        self.assertFalse(self.model.room.objects["box"].beam_blocking)

    def test_unrelated_object_edit_keeps_existing_block_flag(self):
        self.model.edit_geometry("object","box",light_behavior="ignore")
        self.model.edit_geometry("object","box",name="Renamed",light_behavior="ignore")
        self.assertFalse(self.model.room.objects["box"].beam_blocking)

    def test_zone_fields_and_targets(self):
        self.model.edit_geometry("zone","dancefloor",label="Dance",x=1.2,y=2.1,width=3,depth=2)
        zone = self.model.room.zones["dancefloor"]
        self.assertEqual((zone.label,zone.x,zone.y,zone.width,zone.depth),("Dance",1.2,2.1,3,2))
        self.assertEqual(self.model.room.fixtures["Mover"].target_zone,"dancefloor")

    def test_invalid_multifield_changes_are_atomic(self):
        before = self.model.snapshot()
        for kind,name,changes in [
            ("fixture","Mover",{"x":1,"target_zone":"missing"}),
            ("fixture","Mover",{"x":True}),
            ("object","box",{"name":"new","width":float("nan")}),
            ("object","box",{"id":"other"}),
            ("object","box",{"light_behavior":"unknown"}),
            ("zone","room",{"x":1}),
            ("zone","custom",{"width":8}),
        ]:
            with self.subTest(kind=kind,changes=changes):
                with self.assertRaises(ValueError):
                    self.model.edit_geometry(kind,name,**changes)
                self.assertEqual(self.model.snapshot(),before)
                self.assertFalse(self.model.undo())

    def test_wizard_layout_and_single_undo(self):
        before = self.model.snapshot()
        self.model.room_wizard(10,8,4,2,1,distribute=False)
        room = self.model.room
        self.assertEqual((room.width,room.depth,room.height),(10,8,4))
        self.assertEqual((room.zones["stage"].depth,room.zones["dancefloor"].width),(2,8))
        self.assertEqual(room.zones["custom"],parse_room(before).zones["custom"])
        self.assertEqual(room.fixtures,parse_room(before).fixtures)
        self.assertTrue(self.model.undo())
        self.assertEqual(self.model.snapshot(),before)
        self.assertFalse(self.model.undo())

    def test_wizard_arranges_only_movable_and_undoes_all(self):
        before = self.model.snapshot()
        self.model.room_wizard(8,7,3,1.5,1,distribute=True)
        room = self.model.room
        self.assertEqual(room.fixtures["haze"],parse_room(before).fixtures["haze"])
        self.assertNotEqual(room.fixtures["Mover"].x,parse_room(before).fixtures["Mover"].x)
        self.assertTrue(self.model.undo())
        self.assertEqual(self.model.snapshot(),before)
        self.assertFalse(self.model.undo())

    def test_small_wizard_room_preserves_valid_custom_zones(self):
        self.model.room_wizard(2,2,2,999,999)
        room=self.model.room
        self.assertGreaterEqual(room.zones["custom"].width,.1-1e-8)
        self.assertLessEqual(room.zones["custom"].x+room.zones["custom"].width,2+1e-8)
        self.assertLess(room.zones["stage"].y+room.zones["stage"].depth,room.zones["dancefloor"].y)

    def test_wizard_invalid_values_do_not_change_room(self):
        before=self.model.snapshot()
        for args in [(float("nan"),8,3,1,1),(10,8,3,True,1),(1,8,3,1,1)]:
            with self.assertRaises(ValueError):
                self.model.room_wizard(*args)
            self.assertEqual(self.model.snapshot(),before)
            self.assertFalse(self.model.undo())

if __name__=="__main__":
    unittest.main()
