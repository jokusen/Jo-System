import json
from pathlib import Path
import tempfile
import unittest
from JoLight.locator_history import summarize_locator, summarize_beam_targets, main

def locator(n, **updates):
    row={"created_at":n,"camera_index":0,"coordinate_space":"full_frame_v2",
         "accepted":True,"screen_x":.2,"screen_y":.3,"confidence":.4,
         "brightness":.1,"coverage":.02,"suggested_roi":[.1,.2,.3,.4]}
    row.update(updates)
    return row

def beam(n, **updates):
    row={"created_at":n,"accepted":True,"pan":.5,"tilt":.5,"score":.6,
         "brightness":.1,"signal_to_noise":5,"coverage":.01,
         "overexposed_fraction":.01,"centroid_x":.2,"centroid_y":.3,
         "suggested_roi":[.1,.2,.3,.4]}
    row.update(updates)
    return row

def record(*rows):
    return {"version":1,"fixtures":{"synthetic":{"observations":list(rows),"usable_hint":True}}}

class LocatorHistoryTests(unittest.TestCase):
    def test_corrected_coordinates_only_selected_camera(self):
        r=summarize_locator(record(locator(1),locator(2,screen_x=.4),
                                   locator(3,camera_index=1,screen_x=.9),
                                   locator(4,coordinate_space="crop",screen_x=.9),
                                   locator(5,accepted=False,screen_x=.9)),"synthetic",0)
        self.assertEqual(r["coordinate_observations"],2)
        self.assertEqual(r["screen_x"],.3)
        self.assertTrue(r["historical_candidate_available"])
        self.assertFalse(r["physical_location_verified"])
    def test_legacy_or_partial_does_not_make_hint(self):
        r=summarize_locator(record(locator(1,coordinate_space="crop"),locator(2,screen_y=None)),"synthetic",0)
        self.assertEqual(r["coordinate_observations"],0)
        self.assertFalse(r["historical_candidate_available"])
        self.assertNotIn("screen_x",r)
    def test_duplicate_rows_not_two_observations(self):
        r=summarize_locator(record(locator(1),locator(1)),"synthetic",0)
        self.assertEqual(r["coordinate_observations"],1)
        self.assertFalse(r["historical_candidate_available"])
    def test_explicit_rejection_and_wrong_types(self):
        r=summarize_locator(record(locator(1,accepted=False),locator(2,accepted=False)),"synthetic",0)
        self.assertFalse(r["historical_candidate_available"])
        for update in ({"accepted":"false"},{"screen_x":True},{"confidence":float("inf")},{"suggested_roi":[0,1,1,0]}):
            with self.assertRaises(ValueError):summarize_locator(record(locator(1,**update)),"synthetic",0)
    def test_no_camera_coercion(self):
        r=summarize_locator(record(locator(1,camera_index="0"),locator(2,camera_index="0")),"synthetic",0)
        self.assertEqual(r["selected_camera_observations"],0)
        self.assertFalse(r["historical_candidate_available"])
    def test_beam_recent_best_report_only(self):
        r=summarize_beam_targets(record(beam(1,score=.9),beam(2,score=.8),beam(3,score=.9,pan=.6)),"synthetic")
        self.assertEqual(r["best_recorded_pose"]["pan"],.6)
        self.assertFalse(r["hardware_control"])
        self.assertFalse(r["physical_target_verified"])
    def test_beam_acceptance_must_match_metrics(self):
        for kwargs in ({"accepted":"false"},{"overexposed_fraction":.5},{"pan":1.1},{"centroid_x":None},{"score":float("nan")}):
            with self.assertRaises(ValueError):summarize_beam_targets(record(beam(1,**kwargs)),"synthetic")
    def test_beam_unaccepted_is_not_a_candidate(self):
        r=summarize_beam_targets(record(beam(1,accepted=False)),"synthetic")
        self.assertIsNone(r["best_recorded_pose"])
    def test_beam_only_last_40_accepted(self):
        rows=[beam(1,score=1,pan=.6)]+[beam(n,score=.5) for n in range(2,42)]
        r=summarize_beam_targets(record(*rows),"synthetic")
        self.assertEqual(r["best_recorded_pose"]["pan"],.5)
    def test_cli_no_writes_or_private_label(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"private.json";p.write_text(json.dumps(record(locator(1),locator(2))))
            data=p.read_bytes()
            self.assertEqual(main(["locator",str(p),"--fixture","synthetic","--camera-index","0"]),0)
            self.assertEqual(p.read_bytes(),data)
            p.write_text('{"version":1,"version":1,"fixtures":{}}')
            self.assertEqual(main(["locator",str(p),"--fixture","synthetic","--camera-index","0"]),2)

if __name__=="__main__":unittest.main()
