import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from JoEnergy.pv_ac import day_pv_report
from JoEnergy.energy_analytics import integrate_grid, signed_trapezoids

def row(stamp,power,online=True,source="example"):
    return {"schema":"joenergy.pv-ac/v1","observed_at_utc":stamp,
            "ac_power_w":power,"online":online,"source_id":source}

class DailyPVTests(unittest.TestCase):
    def report(self,rows,at="2020-01-01T00:30:00Z",gap=1200,tz="UTC"):
        return day_pv_report(rows,at,tz,max_gap_seconds=gap)

    def test_existing_estimate_with_explicit_long_cadence(self):
        rows=[row("2020-01-01T00:00:00Z",0),row("2020-01-01T00:15:00Z",600),
              row("2020-01-01T00:30:00Z",600)]
        r=self.report(rows)
        self.assertEqual(r["generation_kwh"],.225)
        self.assertEqual(r["coverage_percent"],100)
        self.assertEqual(r["last_sample"]["ac_power_w"],600)
        self.assertFalse(r["live_verified"])
        self.assertIsNone(self.report(rows,gap=60)["generation_kwh"])

    def test_offline_gap_and_true_zero(self):
        rows=[row("2020-01-01T00:00:00Z",0),row("2020-01-01T00:15:00Z",999,False),
              row("2020-01-01T00:30:00Z",0)]
        r=self.report(rows)
        self.assertIsNone(r["generation_kwh"])
        self.assertEqual(r["invalid_sample_count"],1)
        self.assertEqual(r["last_sample"]["ac_power_w"],0)
        self.assertIsNone(self.report([rows[0],rows[2]])["generation_kwh"])
        self.assertEqual(self.report([rows[0],row("2020-01-01T00:15:00Z",0)])["generation_kwh"],0)

    def test_future_not_chosen_and_stale_last_sample_retained(self):
        rows=[row("2020-01-01T00:15:00Z",42),row("2020-01-01T00:31:00Z",100)]
        r=self.report(rows)
        self.assertEqual(r["last_sample"]["ac_power_w"],42)
        self.assertFalse(r["last_sample"]["fresh"])
        self.assertEqual(r["later_records_excluded"],1)

    def test_last_offline_does_not_fall_back_to_old_valid(self):
        rows=[row("2020-01-01T00:15:00Z",42),row("2020-01-01T00:30:00Z",50,False)]
        r=self.report(rows)
        self.assertIsNone(r["last_sample"]["ac_power_w"])
        self.assertFalse(r["last_sample"]["fresh"])

    def test_chronology_schema_source_invalid(self):
        a=row("2020-01-01T00:15:00Z",1); b=row("2020-01-01T00:30:00Z",2)
        for rows in ([b,a],[a,a],[a,dict(b,source_id="other")],
                     [a,dict(b,schema="wrong")],[dict(a,online="true")]):
            with self.assertRaises(ValueError): self.report(rows)

    def test_local_day_dst_and_midnight(self):
        # Spring and autumn Berlin local-day durations through 23:59:59.
        spring=self.report([],at="2020-03-29T21:59:59Z",tz="Europe/Berlin")
        autumn=self.report([],at="2020-10-25T22:59:59Z",tz="Europe/Berlin")
        self.assertAlmostEqual(spring["elapsed_minutes"],1380,places=1)
        self.assertAlmostEqual(autumn["elapsed_minutes"],1500,places=1)
        midnight=self.report([],at="2020-01-01T00:00:00Z")
        self.assertIsNone(midnight["generation_kwh"])
        self.assertEqual(midnight["elapsed_minutes"],0)

    def test_repeated_local_midnight_includes_first_occurrence(self):
        rows=[row(f"2020-11-01T04:{minute:02}:00Z",600)
              for minute in (0,15,30,45)]
        rows += [row(f"2020-11-01T05:{minute:02}:00Z",600) for minute in (0,15,30)]
        r=self.report(rows,at="2020-11-01T05:30:00Z",tz="America/Havana")
        self.assertEqual(r["start"],"2020-11-01T04:00:00+00:00")
        self.assertAlmostEqual(r["generation_kwh"],.9)
        self.assertEqual(r["elapsed_minutes"],90)

    def test_tiny_positive_generation_is_not_measured_zero(self):
        rows=[row("2020-01-01T00:00:00Z",.1),row("2020-01-01T00:00:01Z",.1)]
        r=self.report(rows,at="2020-01-01T00:00:01Z",gap=60)
        self.assertGreater(r["generation_kwh"],0)

    def test_grid_bounds_unchanged(self):
        start=datetime(2020,1,1,tzinfo=timezone.utc)
        end=datetime(2020,1,2,tzinfo=timezone.utc)
        with self.assertRaises(ValueError): integrate_grid([],start,end,max_gap_seconds=301)
        with self.assertRaises(ValueError): signed_trapezoids(10,11,301)

    def test_cli_and_invalid_line_do_not_bridge(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"input.jsonl"
            a=row("2020-01-01T00:00:00Z",100)
            b=row("2020-01-01T00:00:30Z",100)
            p.write_text(json.dumps(a)+"\n"+json.dumps(b)+"\n")
            data=p.read_bytes()
            cmd=[sys.executable,"-B","-m","JoEnergy.pv_ac",str(p),"--as-of","2020-01-01T00:00:30Z","--timezone","UTC"]
            r=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertAlmostEqual(json.loads(r.stdout)["generation_kwh"],100*30/3600000)
            self.assertEqual(p.read_bytes(),data)
            p.write_text(json.dumps(a)+"\n{bad\n"+json.dumps(b)+"\n")
            r=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertEqual(r.stdout,"")

if __name__=="__main__":unittest.main()
