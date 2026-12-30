# SPDX-License-Identifier: EUPL-1.2
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from JoEnergy.grid_calendar import calendar_report
from JoEnergy.load_insights import analyze_load
from JoEnergy.snapshots.analytics_copy import build_copy, main

UTC=timezone.utc

def sample_window():
    start=datetime(2026,1,31,23,0,tzinfo=UTC)
    rows=[(start+timedelta(minutes=i), 2800 if 25<=i<=30 else 200) for i in range(51)]
    return rows, start+timedelta(minutes=50)

class AnalyticsCopyTests(unittest.TestCase):
    def test_existing_reports_and_original_24h_window(self):
        rows,now=sample_window()
        result=build_copy(rows,now,zone="Europe/Berlin",tariff=.25)
        self.assertEqual(result["schema"],"joenergy.analytics-copy/v1")
        self.assertEqual(result["as_of"],now.isoformat())
        self.assertEqual(result["timezone"],"Europe/Berlin")
        self.assertEqual(result["month"],calendar_report(rows,now,zone="Europe/Berlin",period="month",tariff=.25))
        self.assertEqual(result["week"],calendar_report(rows,now,zone="Europe/Berlin",period="week",tariff=.25))
        self.assertEqual(result["load"],analyze_load(rows,now-timedelta(hours=24),now))
        self.assertEqual(result["month"]["days"][0]["date"],"2026-02-01")
        self.assertEqual(len(result["week"]["days"]),7)
        self.assertGreater(result["load"]["peak_events"][0]["power_w"],1500)
        self.assertFalse(result["live_verified"])
        self.assertFalse(result["provenance_verified"])

    def test_unknown_zero_and_negative_are_distinct(self):
        now=datetime(2026,4,1,10,tzinfo=UTC)
        unknown=build_copy([],now,zone="UTC")
        self.assertIsNone(unknown["month"]["import_kwh"])
        self.assertIsNone(unknown["load"]["max_5min_w"])
        rows=[(now-timedelta(minutes=i),0) for i in range(5,-1,-1)]
        zero=build_copy(rows,now,zone="UTC",tariff=0)
        self.assertEqual(zero["month"]["import_kwh"],0)
        self.assertEqual(zero["month"]["estimated_import_cost_eur"],0)
        self.assertEqual(zero["load"]["max_5min_w"],0)
        negative=build_copy([(t,-200) for t,_ in rows],now,zone="UTC")
        self.assertEqual(negative["month"]["import_kwh"],0)
        self.assertGreater(negative["month"]["export_kwh"],0)
        self.assertEqual(negative["load"]["min_5min_w"],-200)
        self.assertIsNone(negative["month"]["estimated_import_cost_eur"])

    def test_history_cutover_and_future_rows(self):
        rows,now=sample_window()
        change=rows[25][0]
        before=build_copy(rows,now,zone="Europe/Berlin",cutovers=(change,))
        after=build_copy(rows+[(now+timedelta(minutes=1),9999)],now,zone="Europe/Berlin",cutovers=(change,now+timedelta(minutes=1)))
        self.assertEqual(before,after)
        self.assertGreater(before["month"]["gap_count"],0)
        self.assertGreater(before["load"]["gap_count"],0)

    def test_dst_civil_days_and_explicit_parameters(self):
        now=datetime(2026,3,29,22,tzinfo=UTC)
        copy=build_copy([],now,zone="Europe/Berlin")
        day=next(d for d in copy["week"]["days"] if d["date"]=="2026-03-29")
        self.assertEqual(day["elapsed_minutes"],1380)
        self.assertEqual(copy["load"]["possible_5min_buckets"],288)
        for kwargs in ({"zone":"invalid/zone"},{"zone":"UTC","gap":301},{"zone":"UTC","tariff":float("nan")}):
            with self.assertRaises(ValueError):build_copy([],now,**kwargs)
        with self.assertRaises(ValueError):build_copy([],now.replace(tzinfo=None),zone="UTC")

    def test_cli_select_explicit_local_source_and_no_overwrite(self):
        rows,now=sample_window()
        with tempfile.TemporaryDirectory() as td:
            p=Path(td); archive=p/"source.jsonl";cal=p/"cal.json";out=p/"view.json"
            archive.write_text("".join(json.dumps({"schema":"jolight.power-telemetry/v1",
                "observed_at_utc":t.isoformat(),"online":True,"metrics":{"total_active_power_w":w}})+"\n" for t,w in rows))
            cal.write_text(json.dumps({"schema":"joenergy.calibration/v1","default_house_l2_reverse":False,"events":[]}))
            args=[str(archive),"--legacy-house-copy","--calibration",str(cal),"--as-of",now.isoformat(),
                "--timezone","Europe/Berlin","--tariff","0.25","--output",str(out)]
            original=archive.read_bytes(),cal.read_bytes()
            self.assertEqual(main(args),0)
            report=json.loads(out.read_text());self.assertEqual(report["source_selection"],"explicit_unverified_legacy_house_copy")
            copy=build_copy(rows,now,zone="Europe/Berlin",tariff=.25)
            self.assertEqual(report["month"],copy["month"]);self.assertEqual(report["load"],copy["load"])
            self.assertNotIn(str(archive),out.read_text())
            result=out.read_bytes();self.assertEqual(main(args),2)
            self.assertEqual(out.read_bytes(),result);self.assertEqual((archive.read_bytes(),cal.read_bytes()),original)
