"""Safety tests for JoEnergy simulation-only climate supervisor."""
import unittest
from datetime import datetime,timedelta,timezone
from JoEnergy.climate_shadow import Room,shadow_recommendation

class ClimateShadowTest(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc)
        self.ago=self.now-timedelta(hours=2)
    def rooms(self,t1=20.0,t2=19.0,age=5):
        return [Room("living","Living",t1,21,self.now-timedelta(minutes=age),2),
                Room("bed","Bedroom",t2,20,self.now-timedelta(minutes=age),1)]
    def test_limited_shift(self):
        out=shadow_recommendation(self.rooms(),now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],0.5)
        self.assertEqual(out["mode"],"SHADOW_ONLY")
        self.assertFalse(out["control_enabled"])
    def test_no_immediate_second_change(self):
        out=shadow_recommendation(self.rooms(),now=self.now,last_adjustment_at=self.now-timedelta(minutes=15))
        self.assertEqual(out["change_k"],0)
    def test_limits(self):
        out=shadow_recommendation(self.rooms(),now=self.now,previous_curve_shift_k=2,last_adjustment_at=self.ago)
        self.assertEqual(out["recommended_curve_shift_k"],2)
    def test_cold_sensor_stale(self):
        out=shadow_recommendation(self.rooms(age=95),now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],0)
        self.assertTrue(out["rejected_sensors"])
    def test_missing_independent_sensor(self):
        out=shadow_recommendation(self.rooms()[:1],now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],0)
    def test_outdoor_mismatch(self):
        out=shadow_recommendation(self.rooms(),now=self.now,last_adjustment_at=self.ago,outdoor_c=1,lg_outdoor_c=11)
        self.assertEqual(out["change_k"],0)
        self.assertIn("Outdoor",out["reason"])
    def test_deadband(self):
        out=shadow_recommendation(self.rooms(20.8,19.9),now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],0)
    def test_decimal_deadband_boundary_keeps_offset(self):
        for t1,t2 in ((20.7,19.7),(21.3,20.3)):
            with self.subTest(t1=t1,t2=t2):
                out=shadow_recommendation(self.rooms(t1,t2),now=self.now,
                                          previous_curve_shift_k=0.5,last_adjustment_at=self.ago)
                self.assertEqual(out["change_k"],0)
                self.assertEqual(out["recommended_curve_shift_k"],0.5)

    def test_just_outside_deadband_changes_offset(self):
        for t1,t2,expected in ((20.699999,19.699999,0.5),(21.300001,20.300001,-0.5)):
            with self.subTest(t1=t1,t2=t2):
                out=shadow_recommendation(self.rooms(t1,t2),now=self.now,last_adjustment_at=self.ago)
                self.assertEqual(out["change_k"],expected)

    def test_no_heat_call_when_warm(self):
        out=shadow_recommendation(self.rooms(22,21),now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],-0.5)
    def test_same_sensor_id_is_invalid(self):
        rows=self.rooms()
        rows[1]=Room("living","Bedroom",19,20,self.now-timedelta(minutes=5))
        out=shadow_recommendation(rows,now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],0)
    def test_duplicates_among_three_do_not_weight_a_sensor_twice(self):
        rows=self.rooms()
        rows.append(Room("living","Other",19,21,self.now-timedelta(minutes=2),3))
        out=shadow_recommendation(rows,now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],0)

    def test_two_sensors_in_one_room_do_not_prove_two_rooms(self):
        rows=self.rooms()
        rows[1]=Room("bed","Living",19,20,self.now-timedelta(minutes=2))
        out=shadow_recommendation(rows,now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],0)

    def test_nan_curve_offset_is_unknown_not_numeric(self):
        import json
        out=shadow_recommendation(self.rooms(),now=self.now,previous_curve_shift_k=float("nan"),
                                  last_adjustment_at=self.ago)
        self.assertIsNone(out["recommended_curve_shift_k"])
        self.assertEqual(out["change_k"],0)
        json.dumps(out,allow_nan=False)

    def test_last_adjustment_without_timezone_does_not_raise_or_adjust(self):
        out=shadow_recommendation(self.rooms(),now=self.now,
                                  last_adjustment_at=self.ago.replace(tzinfo=None))
        self.assertEqual(out["change_k"],0)

    def test_one_outdoor_input_is_not_a_valid_comparison(self):
        out=shadow_recommendation(self.rooms(),now=self.now,last_adjustment_at=self.ago,
                                  outdoor_c=12)
        self.assertEqual(out["change_k"],0)

    def test_bool_temperature_does_not_count_as_measurement(self):
        rows=self.rooms()
        rows[0]=Room("living","Living",True,21,self.now-timedelta(minutes=2))
        out=shadow_recommendation(rows,now=self.now,last_adjustment_at=self.ago)
        self.assertEqual(out["change_k"],0)

if __name__=="__main__":unittest.main()
