import unittest

from JoLight.venue3d import Camera3D, Projector3D


class Venue3DTests(unittest.TestCase):
    def test_camera_reset_and_orbit_limits(self):
        cam=Camera3D((0,0,0))
        cam.reset_for_room(8,6,3.4)
        self.assertAlmostEqual(cam.target[0],4.0)
        self.assertAlmostEqual(cam.target[1],3.0)
        self.assertGreater(cam.distance,8.0)
        cam.orbit(100,10000)
        self.assertLessEqual(cam.elevation_deg,82.0)
        cam.orbit(0,-10000)
        self.assertGreaterEqual(cam.elevation_deg,6.0)

    def test_zoom_clamped(self):
        cam=Camera3D((4,3,1),distance=10)
        cam.zoom(100)
        self.assertGreaterEqual(cam.distance,3.0)
        cam.zoom(-100)
        self.assertLessEqual(cam.distance,45.0)

    def test_projection_center_target(self):
        cam=Camera3D((4,3,1),azimuth_deg=90,elevation_deg=25,distance=10)
        proj=Projector3D(cam,1000,700)
        p=proj.project(cam.target)
        self.assertIsNotNone(p)
        self.assertAlmostEqual(p[0],500,places=5)
        self.assertAlmostEqual(p[1],350,places=5)
        self.assertGreater(p[2],0)

    def test_projection_rejects_points_behind_camera(self):
        cam=Camera3D((4,3,1),azimuth_deg=90,elevation_deg=25,distance=10)
        proj=Projector3D(cam,1000,700)
        cp=cam.position()
        # Move farther away from target along the opposite viewing direction.
        behind=(cp[0],cp[1]+5,cp[2]+3)
        self.assertIsNone(proj.project(behind))



from unittest.mock import Mock
from JoLight.venue3d import Venue3DRenderer
from JoLight.venue_objects import OBJECT_TEMPLATES, new_object
from JoLight.venue_demo import build_scene


class VenueDemoTests(unittest.TestCase):
    def test_templates(self):
        self.assertEqual(len(OBJECT_TEMPLATES), 10)
        for t in OBJECT_TEMPLATES.values():
            self.assertTrue(min(t.width, t.depth, t.height) > 0)

    def test_object_identity_and_fallback(self):
        obj = new_object("speaker", {"obj1"}, {"Lautsprecher"}, 8, 6)
        self.assertEqual(obj["id"], "obj2")
        self.assertEqual(obj["name"], "Lautsprecher 2")
        self.assertEqual((obj["x"], obj["y"]), (4, 3))
        self.assertEqual(new_object("unknown", set(), set(), 8, 6)["type"], "box")

    def test_synthetic_scene_hits_only_one_beam(self):
        room, lights = build_scene()
        self.assertEqual(len(room.objects), 2)
        self.assertEqual([x["beam_blocked"] for x in lights], [False, True])
        self.assertEqual(lights[1]["beam_hit_object"], "Wand")
        self.assertLess(lights[1]["beam_hit_point"][1], 3)

    def test_renderer_draws_geometry_and_collision_labels(self):
        room, lights = build_scene()
        canvas = Mock()
        canvas.winfo_width.return_value = 1000
        canvas.winfo_height.return_value = 700
        renderer = Venue3DRenderer(canvas, room, bind_controls=False)
        renderer.draw(lights, "synthetic")
        canvas.delete.assert_called_once_with("all")
        self.assertGreater(canvas.create_polygon.call_count, 20)
        labels = [call.kwargs.get("text") for call in canvas.create_text.call_args_list]
        self.assertIn("Treffer: Wand", labels)
        self.assertIn("Blau", labels)
        self.assertIn("Amber", labels)
        renderer.camera.orbit(100, 20)
        renderer.camera.zoom(1)
        renderer.draw(lights)
        self.assertEqual(canvas.delete.call_count, 2)

    def test_object_order_follows_orbit(self):
        from types import SimpleNamespace as NS
        def box(label, x, y):
            return NS(id=label, name=label, type="box", x=x, y=y, z=0,
                      width=.5, depth=.5, height=1, rotation_deg=0, color="#77777f")
        for azimuth, a, b, expected in [
            (90, box("A", 4, 1), box("B", 4, 3), ["A", "B"]),
            (270, box("A", 4, 1), box("B", 4, 3), ["B", "A"]),
            (0, box("A", 2, 2), box("B", 6, 2), ["A", "B"]),
            (180, box("A", 2, 2), box("B", 6, 2), ["B", "A"]),
        ]:
            with self.subTest(azimuth=azimuth):
                room = NS(width=8, depth=6, height=3.4, objects={"a":a,"b":b})
                canvas = Mock()
                renderer = Venue3DRenderer(canvas, room, bind_controls=False)
                renderer.camera.azimuth_deg = azimuth
                renderer._draw_objects(Projector3D(renderer.camera, 1000, 700))
                labels = [call.kwargs["text"] for call in canvas.create_text.call_args_list]
                self.assertEqual(labels, expected)

    def test_renderer_import_does_not_require_tkinter(self):
        import subprocess
        import sys
        proc = subprocess.run([sys.executable, "-B", "-c",
                               "import sys; sys.modules['tkinter']=None; "
                               "from JoLight.venue3d import Camera3D, Venue3DRenderer; "
                               "assert Camera3D((0,0,0)).distance > 0"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
