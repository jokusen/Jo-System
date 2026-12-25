import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

from JoEnergy.energy_analytics import integrate_grid, signed_trapezoids
from JoEnergy.load_insights import analyze_load

START = dt.datetime(2020,1,1,tzinfo=dt.timezone.utc)
def at(seconds):
    return START + dt.timedelta(seconds=seconds)

class EnergyAnalyticsTests(unittest.TestCase):
    def test_signed_import_and_export_split(self):
        self.assertEqual(signed_trapezoids(3600, -3600, 60), (15,15))
        report=integrate_grid([(at(0),3600),(at(60),-3600)],at(0),at(60))
        self.assertEqual(report["import_kwh"], .015)
        self.assertEqual(report["export_kwh"], .015)
        self.assertEqual(report["net_kwh"], 0)
        self.assertEqual(report["coverage_percent"], 100)
        self.assertFalse(report["billing_grade"])

    def test_no_interpolation_across_missing_or_cutover(self):
        samples=[(at(0),1000),(at(60),None),(at(120),1000),(at(180),1000),(at(240),1000)]
        result=integrate_grid(samples,at(0),at(240),cutovers=[at(210)])
        self.assertEqual(result["coverage_percent"],25)
        self.assertEqual(result["invalid_sample_count"],1)
        self.assertEqual(result["import_kwh"],.017)
        self.assertFalse(result["complete"])

    def test_duplicate_or_backwards_sample_rejected(self):
        for series in ([(at(0),1000),(at(60),1000),(at(30),1000),(at(45),1000),(at(90),1000)],
                       [(at(0),1000),(at(60),None),(at(60),1000)]):
            for fn in (integrate_grid, analyze_load):
                with self.subTest(fn=fn.__name__), self.assertRaises(ValueError):
                    fn(series,at(0),at(300))

    def test_dst_fold_uses_elapsed_utc(self):
        zone=ZoneInfo("Europe/Berlin")
        a=dt.datetime(2020,10,25,2,59,30,tzinfo=zone,fold=0)
        b=dt.datetime(2020,10,25,2,0,30,tzinfo=zone,fold=1)
        report=integrate_grid([(a,3600),(b,3600)],a,b)
        self.assertEqual(report["import_kwh"], .06)
        self.assertEqual(report["coverage_percent"], 100)

    def test_huge_and_boolean_power_break_continuity(self):
        samples=[(at(0),1000),(at(60),10**400),(at(120),True),
                 (at(180),1000),(at(240),1000),(at(300),1000)]
        for fn in (integrate_grid,analyze_load):
            with self.subTest(fn=fn.__name__):
                result=fn(samples,at(0),at(300))
                self.assertEqual(result["invalid_sample_count"],2)
        self.assertEqual(analyze_load(samples,at(0),at(300))["valid_5min_buckets"],0)

    def test_negative_grid_load_is_not_idle_use(self):
        samples=[(at(t),-1000) for t in range(0,601,60)]
        result=analyze_load(samples,at(0),at(600))
        self.assertEqual(result["valid_5min_buckets"],2)
        self.assertEqual(result["min_5min_w"],-1000)
        self.assertEqual(result["median_5min_w"],-1000)
        self.assertEqual(result["coverage_percent"],100)
        result=analyze_load(samples,at(0),at(600),cutovers=[at(90)])
        self.assertEqual(result["valid_5min_buckets"],1)

    def test_missing_data_is_not_zero_energy(self):
        report=integrate_grid([(at(0),1000),(at(120),1000)],at(0),at(120))
        self.assertIsNone(report["import_kwh"])
        self.assertIsNone(report["export_kwh"])
        self.assertEqual(report["coverage_percent"],0)
        self.assertFalse(report["complete"])

    def test_peak_requires_six_valid_bins(self):
        samples=[(at(t),4000 if 600 <= t <= 900 else 100) for t in range(0,1801,60)]
        report=analyze_load(samples,at(0),at(1800))
        self.assertEqual(report["valid_5min_buckets"],6)
        self.assertEqual(report["peak_events"][0]["start"],at(600).isoformat())
        self.assertEqual(report["peak_events"][0]["power_w"],4000)
        self.assertEqual(analyze_load(samples,at(0),at(900))["peak_events"],[])

    def test_cutovers_taint_buckets_even_without_crossing_sample_interval(self):
        for series, cut in [
            ([(at(t),1000) for t in range(60,301,60)],at(30)),
            ([(at(t),1000) for t in range(0,241,60)],at(270)),
            ([(at(t),1000) for t in range(0,301,60)],at(0)),
        ]:
            with self.subTest(cut=cut):
                result=analyze_load(series,at(0),at(300),cutovers=[cut])
                self.assertEqual(result["valid_5min_buckets"],0)
                self.assertEqual(result["coverage_percent"],0)
                self.assertIsNone(result["median_5min_w"])

    def test_long_gaps_next_to_invalid_readings_taint_all_overlapped_buckets(self):
        for series in [
            [(at(t),1000) for t in range(0,241,60)] + [(at(360),None)] + [(at(t),1000) for t in range(420,601,60)],
            [(at(t),1000) for t in range(0,181,60)] + [(at(240),None)] + [(at(t),1000) for t in range(360,601,60)],
            [(at(t),1000) for t in range(0,241,60)] + [(at(t),1000) for t in range(360,601,60)],
        ]:
            with self.subTest(series=series):
                result=analyze_load(series,at(0),at(600))
                self.assertEqual(result["valid_5min_buckets"],0)
                self.assertEqual(result["coverage_percent"],0)
                self.assertEqual(result["gap_count"],1)

    def test_invalid_time_interval_and_gap(self):
        for fn in (integrate_grid, analyze_load):
            for start,end,gap in [(at(60),at(0),60),(dt.datetime(2020,1,1),at(60),60),
                                  (at(0),at(60),True),(at(0),at(60),301),(at(0),at(32*86400),60)]:
                with self.subTest(fn=fn.__name__,start=start,end=end,gap=gap), self.assertRaises(ValueError):
                    fn([],start,end,max_gap_seconds=gap)

    def test_cli_no_guessing_or_overwrite(self):
        data={"start":at(0).isoformat(),"end":at(300).isoformat(),
              "samples":[{"ts":at(t).isoformat(),"power_w":3600} for t in range(0,301,60)],
              "cutovers":[]}
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/"input.json"
            original=json.dumps(data);source.write_text(original)
            cmd=[sys.executable,"-B","-m","JoEnergy.grid_summary",str(source)]
            run=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            result=json.loads(run.stdout)
            self.assertEqual(result["energy"]["import_kwh"],.3)
            self.assertEqual(result["load"]["valid_5min_buckets"],1)
            self.assertEqual(source.read_text(),original)
            for raw in ('{"start":1,"start":2}', json.dumps(dict(data, samples=data["samples"]+[data["samples"][0]]))):
                source.write_text(raw)
                run=subprocess.run(cmd,capture_output=True,text=True)
                self.assertEqual(run.returncode,2)
                self.assertEqual(run.stdout,"")

if __name__=="__main__":
    unittest.main()
