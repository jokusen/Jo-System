import json
from pathlib import Path
import tempfile
import unittest

from JoLight.room_editor_model import RoomEditorModel, parse_room
from JoLight.venue3d import Camera3D, Projector3D

try:
    from JoLight.room_editor import RoomEditorController, plane_point, export_room
except ImportError:
    RoomEditorController = plane_point = export_room = None


def room():
    return parse_room({"room":{"name":"Demo","width":8,"depth":6,"height":3},
        "zones":[{"name":"room","label":"Raum","x":0,"y":0,"width":8,"depth":6}],
        "fixtures":[{"name":"demo","kind":"moving_spot","x":2,"y":2,"z":2,
                     "target_zone":"room"}],
        "objects":[{"id":"obj1","name":"Box","type":"box","x":5,"y":3,"z":0,
                    "width":1,"depth":1,"height":1}]})


class EditorInteractionTests(unittest.TestCase):
    def setUp(self):
        self.model = RoomEditorModel(room())
        self.camera=Camera3D((4,3,1))
        self.camera.reset_for_room(8,6,3)
        self.projector=Projector3D(self.camera,800,600)

    def controller(self):
        self.assertIsNotNone(RoomEditorController,"room editor interactions missing")
        return RoomEditorController(self.model,self.camera)

    def test_inverse_projection(self):
        self.assertIsNotNone(plane_point)
        point=(2.3,1.9,1.7)
        screen=self.projector.project(point)
        actual=plane_point(self.projector,*screen[:2],point[2])
        for a,b in zip(actual,point):
            self.assertAlmostEqual(a,b)

    def test_fixture_drag_single_undo_and_preview_only(self):
        c=self.controller()
        start=self.projector.project((2,2,2))
        end=self.projector.project((3,2.5,2))
        c.press(*start[:2],800,600)
        self.assertEqual(c.selected,("fixture","demo"))
        c.motion(*end[:2])
        self.assertAlmostEqual(c.preview.fixtures["demo"].x,3)
        self.assertEqual(self.model.room.fixtures["demo"].x,2)
        c.release(*end[:2])
        self.assertEqual(self.model.room.fixtures["demo"].x,3)
        self.assertTrue(self.model.undo())
        self.assertEqual(self.model.room.fixtures["demo"].x,2)
        self.assertFalse(self.model.undo())

    def test_object_clicked_at_center_does_not_jump(self):
        c=self.controller()
        start=self.projector.project((5,3,.5))
        end=self.projector.project((5.5,3.5,.5))
        c.press(*start[:2],800,600)
        self.assertEqual(c.selected,("object","obj1"))
        c.motion(*end[:2])
        c.release(*end[:2])
        obj=self.model.room.objects["obj1"]
        self.assertAlmostEqual(obj.x,5.5)
        self.assertAlmostEqual(obj.y,3.5)
        self.assertEqual(obj.z,0)

    def test_click_only_no_undo_or_snap(self):
        c=self.controller()
        start=self.projector.project((2,2,2))
        c.press(start[0]+2,start[1]+1,800,600)
        c.release(start[0]+2,start[1]+1)
        self.assertFalse(self.model.undo())

    def test_cancel_drag_keeps_model(self):
        c=self.controller()
        start=self.projector.project((2,2,2))
        end=self.projector.project((3,2.5,2))
        c.press(*start[:2],800,600)
        c.motion(*end[:2])
        c.cancel()
        self.assertIsNone(c.preview)
        self.assertEqual(self.model.room.fixtures["demo"].x,2)

    def test_empty_click_orbits_not_geometry(self):
        c=self.controller()
        original=self.model.snapshot()
        before=self.camera.azimuth_deg
        c.press(20,580,800,600)
        c.motion(60,550)
        c.release(60,550)
        self.assertNotEqual(self.camera.azimuth_deg,before)
        self.assertEqual(self.model.snapshot(),original)

    def test_drag_clamps_to_room_and_preserves_pose_height(self):
        c=self.controller()
        start=self.projector.project((2,2,2))
        end=self.projector.project((9,2,2))
        c.press(*start[:2],800,600)
        c.release(*end[:2])
        p=self.model.room.fixtures["demo"]
        self.assertEqual((p.x,p.z),(8,2))

    def test_actual_renderer_uses_drag_preview_then_committed_room(self):
        from JoLight.room_editor import render_editor
        from JoLight.venue3d import Venue3DRenderer
        from test_jolight_visual_simulator import Canvas
        canvas=Canvas(800,600)
        renderer=Venue3DRenderer(canvas,self.model.room,bind_controls=False)
        renderer.show_beams=False
        c=RoomEditorController(self.model,renderer.camera)
        projector=Projector3D(renderer.camera,800,600)
        start=projector.project((2,2,2))
        end=projector.project((3,2.5,2))
        c.press(*start[:2],800,600)
        c.motion(*end[:2])
        preview=render_editor(renderer,c)
        self.assertAlmostEqual(preview.fixtures["demo"].x,3)
        self.assertTrue(any(kw.get("text")=="demo" for _,_,kw in canvas.calls))
        self.assertEqual(self.model.room.fixtures["demo"].x,2)
        c.release(*end[:2])
        self.assertAlmostEqual(render_editor(renderer,c).fixtures["demo"].x,3)

    def test_export_is_new_valid_detached_file(self):
        self.assertIsNotNone(export_room)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"room.json"
            export_room(self.model,path)
            self.assertEqual(parse_room(json.loads(path.read_text())),self.model.room)
            before=path.read_bytes()
            with self.assertRaises(FileExistsError):
                export_room(self.model,path)
            self.assertEqual(path.read_bytes(),before)


if __name__=="__main__":
    unittest.main()
