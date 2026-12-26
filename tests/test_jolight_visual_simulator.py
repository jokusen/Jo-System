import unittest
from unittest.mock import patch

from JoLight.visual_simulator import VisualTimeline, draw_2d
from JoLight.simulator import SCENARIOS
from JoLight.venue3d import Venue3DRenderer

class Canvas:
    def __init__(self,width=600,height=400):
        self.width=width
        self.height=height
        self.calls=[]
    def winfo_width(self): return self.width
    def winfo_height(self): return self.height
    def __getattr__(self,name):
        if name.startswith("create_") or name=="delete":
            return lambda *args,**kw: self.calls.append((name,args,kw))
        raise AttributeError(name)

class PlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.timeline=VisualTimeline(SCENARIOS[2].name)
    def setUp(self):
        self.t= self.timeline
        self.t.restart()
        self.t.playing=False
        self.t.speed=1

    def test_deterministic_seek_and_pause(self):
        self.t.seek(30)
        initial=self.t.current()
        self.t.seek(2)
        self.t.seek(30)
        self.assertEqual(self.t.current(),initial)
        old=self.t.index
        self.t.advance(3)
        self.assertEqual(self.t.index,old)
        self.assertEqual(self.t.current(),initial)

    def test_elapsed_speed_loop_and_trails(self):
        self.t.playing=True
        self.t.speed=2
        self.t.advance(0.5)
        self.assertEqual(self.t.index,30)
        self.assertEqual(len(self.t.trails()["Virtual spot"]),31)
        self.t.seek(0)
        self.assertEqual(len(self.t.trails()["Virtual spot"]),1)
        self.t.advance(self.t.duration/2)
        self.assertEqual(self.t.index,0)
        self.t.seek(self.t.duration)
        self.assertEqual(self.t.index,self.t.frame_count-1)

    def test_frames_are_actual_simulated_sections_and_semantic_colors(self):
        self.t.seek(30)
        frame=self.t.current()
        self.assertEqual(frame["section"],"drop")
        self.assertEqual(len(frame["fixtures"]),2)
        self.assertEqual(frame["bpm"],128)
        self.assertTrue(all(0 <= s["intensity"] <= 1 for s in frame["fixtures"]))
        self.assertFalse(frame["hardware_verified"])
        frame["fixtures"][0]["rgb"] = [999,999,999]
        self.assertNotEqual(self.t.current(),frame)

    def test_invalid_inputs(self):
        for value in (float("nan"), -1, True):
            with self.assertRaises(ValueError):
                self.t.seek(value)
            with self.assertRaises(ValueError):
                self.t.advance(value)
        with self.assertRaises(ValueError):
            VisualTimeline("unknown")
        with self.assertRaises(ValueError):
            VisualTimeline(SCENARIOS[0].name,"bad-pattern")
        with self.assertRaises(ValueError):
            self.t.speed=3

    def test_no_private_recipe_overlay(self):
        with patch.dict("os.environ",{"JOLIGHT_RECIPE_OVERLAY":"/never/read/this/overlay.json"}):
            second=VisualTimeline(SCENARIOS[2].name)
        self.t.seek(15)
        second.seek(15)
        self.assertEqual(self.t.current(),second.current())

    def test_3d_view_uses_current_model_frame(self):
        self.t.seek(30)
        canvas=Canvas()
        view=Venue3DRenderer(canvas,self.t.room,bind_controls=False)
        view.draw(self.t.current()["fixtures"], "Offline")
        self.assertTrue(any(x[0]=="create_polygon" for x in canvas.calls))
        self.assertTrue(any(x[0]=="create_text" and x[2].get("text")=="Offline" for x in canvas.calls))

    def test_top_view_and_small_canvas(self):
        self.t.seek(2)
        for width,height in ((600,400),(20,20)):
            c=Canvas(width,height)
            draw_2d(c,self.t.room,self.t.current()["fixtures"],self.t.trails())
            self.assertTrue(any(x[0]=="create_rectangle" for x in c.calls))
            self.assertTrue(any(x[0]=="create_line" for x in c.calls))
            self.assertTrue(any(x[0]=="create_text" for x in c.calls))

if __name__=="__main__":
    unittest.main()
