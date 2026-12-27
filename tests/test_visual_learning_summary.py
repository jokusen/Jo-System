import json
from pathlib import Path
import tempfile
import unittest
from JoLight.visual_learning_summary import summarize_profile, apply_visual_brightness, main

def run(n, **overrides):
    data={"run_id":str(n),"fixture":"synthetic-fixture","profile":"demo","created_at":n,
          "camera_index":0,"roi":[0,0,1,1],"confidence":.7,
          "accepted_for_learning":True,"reference_used":True,"brightness_monotonic":True,
          "camera_locked":True,"movement_quality_complete":True,
          "brightness_gamma":2,"brightness_samples":{"20%":.1,"50%":.4},
          "color_samples":{"red":[200,0,0]},"pan_screen_direction":"right",
          "pan_screen_vector":[.1,0],"pan_span_px":20}
    data.update(overrides)
    return data

def record(*runs):
    return {"version":3,"fixtures":{},"models":{},"runs":list(runs)}

class VisualLearningSummaryTests(unittest.TestCase):
    def test_aggregate_only_explicitly_accepted(self):
        r=summarize_profile(record(run(1),run(2,brightness_gamma=4,color_samples={"red":[100,0,0]}),run(3,accepted_for_learning=False,brightness_gamma=5)),"demo")
        self.assertEqual((r["total_runs"],r["accepted_runs"]),(3,2))
        self.assertEqual(r["brightness_gamma"],3)
        self.assertEqual(r["color_samples"]["red"],[150,0,0])
        self.assertEqual(r["confidence_median"],.7)
        self.assertFalse(r["physical_calibration_verified"])
        self.assertFalse(r["profile_promotion_authorized"])
    def test_false_string_cannot_promote(self):
        with self.assertRaises(ValueError):summarize_profile(record(run(1,accepted_for_learning="false")),"demo")
    def test_duplicate_run_ids(self):
        with self.assertRaises(ValueError):summarize_profile(record(run(1),run(1)),"demo")
    def test_missing_and_invalid_metrics(self):
        r=summarize_profile(record(run(1,brightness_gamma=None,confidence=.5)),"demo")
        self.assertNotIn("brightness_gamma",r)
        for override in ({"confidence":True},{"confidence":float("inf")},{"brightness_gamma":0},
                         {"color_samples":{"red":[1.2,0,0]}},{"brightness_samples":{"20%":float("nan")}}):
            with self.assertRaises(ValueError):summarize_profile(record(run(1,**override)),"demo")
    def test_mixed_camera_geometry_does_not_pool_positions(self):
        r=summarize_profile(record(run(1),run(2,camera_index=1)),"demo")
        self.assertFalse(r["same_recorded_view"])
        self.assertNotIn("pan_screen_vector",r)
        self.assertNotIn("pan_span_px",r)
        self.assertEqual(r["pan_screen_direction"],"unknown")
    def test_multiple_units_not_one_position(self):
        r=summarize_profile(record(run(1),run(2,fixture="synthetic-other")),"demo")
        self.assertEqual(r["reported_unit_count"],2)
        self.assertNotIn("pan_screen_vector",r)
    def test_tied_directions_unknown(self):
        r=summarize_profile(record(run(1),run(2,pan_screen_direction="left")),"demo")
        self.assertEqual(r["pan_screen_direction"],"unknown")
    def test_no_accepted_no_fake_model(self):
        r=summarize_profile(record(run(1,accepted_for_learning=False)),"demo")
        self.assertEqual(r["accepted_runs"],0)
        self.assertNotIn("confidence_median",r)
        self.assertNotIn("brightness_gamma",r)
    def test_virtual_brightness(self):
        self.assertEqual(apply_visual_brightness((255,100,0),.5,2),(64,25,0))
        self.assertEqual(apply_visual_brightness((255,100,0),.5,None),(128,50,0))
        for rgb,dimmer,gamma in (((256,0,0),.5,2),((255,0,0),float("nan"),2),((255,0,0),.5,False)):
            with self.assertRaises(ValueError):apply_visual_brightness(rgb,dimmer,gamma)
    def test_cli_saved_file_unchanged(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"private.json";p.write_text(json.dumps(record(run(1))))
            original=p.read_bytes()
            self.assertEqual(main([str(p),"--profile","demo","--rgb","255","100","0","--dimmer",".5"]),0)
            self.assertEqual(original,p.read_bytes())
            p.write_text('{"version":3,"version":3,"runs":[]}')
            self.assertEqual(main([str(p),"--profile","demo"]),2)

if __name__=="__main__":unittest.main()
