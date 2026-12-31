# SPDX-License-Identifier: EUPL-1.2
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoEnergy.grid_calendar import (parse_calibration, corrected_metrics, power_value,
                                     read_samples, calendar_report, calendar_csv)
from JoPower.telemetry_record import PowerSourceDescriptor, PowerTelemetryRecord

UTC=timezone.utc
START=datetime(2024,1,1,tzinfo=UTC)
def at(seconds): return START+timedelta(seconds=seconds)
def calibration(default=False, events=()):
    return parse_calibration({"schema":"joenergy.calibration/v1",
                              "default_house_l2_reverse":default,
                              "events":[{"effective_from_utc":s.isoformat(),"house_l2_reverse":b} for s,b in events]})
def metrics(total=100,b=-200):
    return {"total_active_power_w":total,"energy_import_wh":10000,
            "energy_export_wh":600,"phases":{"a":{"active_power_w":300},
                "b":{"active_power_w":b,"energy_import_wh":1500,"energy_export_wh":600}}}
def modern(stamp, raw=None, *, source=None, online=True, quality="raw", config=""):
    return PowerTelemetryRecord(source or PowerSourceDescriptor("house-test","HOUSE_MAIN","shelly_em","private-test","em:0"),
        stamp.isoformat(),0,metrics() if raw is None else raw,online,quality,
        config_fingerprint=config).to_dict()
def legacy(stamp, raw=None, online=True):
    return {"schema":"jolight.power-telemetry/v1","observed_at_utc":stamp.isoformat(),
            "online":online,"metrics":metrics() if raw is None else raw}
def write_rows(path,rows):
    path.write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf-8")
class CalibrationTests(unittest.TestCase):
    def test_original_ct_correction_and_counter_directions(self):
        raw=metrics(); original=deepcopy(raw)
        got=corrected_metrics(raw,at(0),calibration(True))
        self.assertEqual(got["total_active_power_w"],500)
        self.assertIsNone(got["active_power_w"])
        self.assertEqual(got["phases"]["b"]["active_power_w"],200)
        self.assertEqual((got["energy_import_wh"],got["energy_export_wh"]),(9100,1500))
        self.assertEqual((got["phases"]["b"]["energy_import_wh"],got["phases"]["b"]["energy_export_wh"]),(600,1500))
        self.assertEqual(raw,original)
        self.assertEqual(corrected_metrics(raw,at(0),calibration()),original)
    def test_calibration_exact_transition_aware_and_sorted(self):
        c=calibration(False,[(at(60),True),(at(120),False)])
        self.assertEqual([power_value(corrected_metrics(metrics(),at(t),c)) for t in (59,60,119,120)],[100,500,500,100])
        for bad in ([(at(60),True),(at(60),False)],[(at(60),True),(at(20),False)],[(at(60),1)]):
            with self.assertRaises(ValueError): calibration(False,bad)
        with self.assertRaises(ValueError): corrected_metrics(metrics(),datetime(2024,1,1),c)
        with self.assertRaises(ValueError): parse_calibration({"schema":"joenergy.calibration/v1","events":[]})
    def test_invalid_primary_no_alias_fallback_or_raw_counter_leak(self):
        raw=metrics(); raw["total_active_power_w"]=None; raw["active_power_w"]=80
        self.assertIsNone(power_value(corrected_metrics(raw,at(0),calibration(True))))
        raw=metrics(); del raw["phases"]["b"]
        got=corrected_metrics(raw,at(0),calibration(True))
        self.assertIsNone(power_value(got))
        self.assertIsNone(got["energy_import_wh"]);self.assertIsNone(got["energy_export_wh"])
        self.assertFalse(got["calibration_valid"])
    def test_invalid_numeric_values_and_double_correction(self):
        for v in (True,float("nan"),10**400):
            raw=metrics(b=v); self.assertIsNone(power_value(corrected_metrics(raw,at(0),calibration(True))))
        raw=metrics(); raw["phases"]["b"]["energy_import_wh"]=True
        got=corrected_metrics(raw,at(0),calibration(True))
        self.assertIsNone(got["energy_import_wh"]); self.assertIsNone(got["phases"]["b"]["energy_import_wh"])
        with self.assertRaises(ValueError): corrected_metrics(got,at(0),calibration(True))
        self.assertIsNone(power_value({"total_active_power_w":None,"active_power_w":100}))
        self.assertEqual(power_value({"active_power_w":100}),100)
    def test_implausible_counter_or_corrected_power(self):
        raw=metrics(1e9,-1e9); raw["phases"]["b"]["energy_export_wh"]=700
        got=corrected_metrics(raw,at(0),calibration(True))
        self.assertIsNone(got["total_active_power_w"]); self.assertIsNone(got["energy_import_wh"])

class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.a=Path(self.temp.name)/"a.jsonl";self.b=Path(self.temp.name)/"b.jsonl"
    def test_modern_house_integrity_and_offline(self):
        write_rows(self.a,[modern(at(0)),modern(at(60),online=False),modern(at(120),quality="derived"),modern(at(180))])
        samples,cutovers=read_samples([self.a],calibration(True),source_id="house-test")
        self.assertEqual(samples,[(at(0),500),(at(60),None),(at(120),None),(at(180),500)])
        self.assertEqual(cutovers,())
        raw=modern(at(0));raw["metrics"]["total_active_power_w"]=999
        write_rows(self.a,[raw])
        with self.assertRaises(ValueError): read_samples([self.a],calibration(),source_id="house-test")
    def test_modern_house_requires_em_total_even_when_reversed(self):
        for reversed_l2 in (False,True):
            with self.subTest(reversed_l2=reversed_l2):
                raw=metrics();del raw["total_active_power_w"];raw["active_power_w"]=999
                write_rows(self.a,[modern(at(0),raw)])
                self.assertEqual(read_samples([self.a],calibration(reversed_l2),
                    source_id="house-test")[0],[(at(0),None)])
        # Explicit source-free historical copies retain the documented alias.
        write_rows(self.a,[legacy(at(0),{"active_power_w":0})])
        self.assertEqual(read_samples([self.a],calibration(),legacy_house_copy=True)[0],[(at(0),0)])

    def test_wrong_role_and_changed_descriptor_rejected(self):
        for domain,backend,ro in (("PV","shelly_em",True),("HOUSE_MAIN","shelly_switch",True),("HOUSE_MAIN","shelly_em",False)):
            write_rows(self.a,[modern(at(0),source=PowerSourceDescriptor("house-test",domain,backend,"x","em:0",ro))])
            with self.assertRaises(ValueError): read_samples([self.a],calibration(),source_id="house-test")
        write_rows(self.a,[modern(at(0))]);write_rows(self.b,[modern(at(60),source=PowerSourceDescriptor("house-test","HOUSE_MAIN","shelly_em","other","em:0"))])
        with self.assertRaises(ValueError): read_samples([self.a,self.b],calibration(),source_id="house-test")
    def test_exact_legacy_opt_in_and_no_mixing(self):
        write_rows(self.a,[legacy(at(0)),legacy(at(60),online=False)])
        self.assertEqual(read_samples([self.a],calibration(True),legacy_house_copy=True)[0],[(at(0),500),(at(60),None)])
        for kw in ({},{"source_id":"house-test"},{"source_id":"house-test","legacy_house_copy":True}):
            with self.assertRaises(ValueError): read_samples([self.a],calibration(),**kw)
        write_rows(self.b,[modern(at(120))])
        with self.assertRaises(ValueError): read_samples([self.a,self.b],calibration(),legacy_house_copy=True)
    def test_across_file_order_and_config_changes(self):
        write_rows(self.a,[modern(at(0),config="old"),modern(at(60),config="old")])
        write_rows(self.b,[modern(at(120),config="new"),modern(at(180),config="new")])
        samples,cutovers=read_samples([self.a,self.b],calibration(),source_id="house-test")
        self.assertEqual(cutovers,(at(120),))
        got=calendar_report(samples,at(180),zone="UTC",period="day",cutovers=cutovers)
        self.assertEqual(got["gap_count"],1)
        with self.assertRaises(ValueError): read_samples([self.b,self.a],calibration(),source_id="house-test")
        with self.assertRaises(ValueError): read_samples([self.a,self.a],calibration(),source_id="house-test")
    def test_bad_json_and_symlink(self):
        self.a.write_text('{"schema":"a","schema":"b"}\n')
        with self.assertRaises(ValueError): read_samples([self.a],calibration(),legacy_house_copy=True)
        self.b.symlink_to(self.a)
        with self.assertRaises(ValueError): read_samples([self.b],calibration(),legacy_house_copy=True)

class CalendarTests(unittest.TestCase):
    def test_month_uses_local_day_boundaries_and_partial_day(self):
        # Berlin midnight is 23 UTC in January.
        midnight=datetime(2024,1,1,23,tzinfo=UTC)
        rows=[(midnight+timedelta(seconds=s),3600) for s in (-60,0,60)]
        got=calendar_report(rows,midnight+timedelta(seconds=60),zone="Europe/Berlin",period="month",tariff=.4)
        self.assertEqual([d["date"] for d in got["days"]],["2024-01-01","2024-01-02"])
        self.assertEqual([d["import_kwh"] for d in got["days"]],[.06,.06])
        self.assertEqual(got["import_kwh"],.12);self.assertEqual(got["estimated_import_cost_eur"],.05)
        self.assertFalse(got["billing_grade"]);self.assertFalse(got["complete"])
        self.assertEqual(got["days"][1]["elapsed_minutes"],1)
    def test_dst_civil_days_and_rolling_week(self):
        for ref,minutes in ((datetime(2024,4,1,0,tzinfo=UTC),1380),(datetime(2024,10,28,0,tzinfo=UTC),1500)):
            got=calendar_report([],ref,zone="Europe/Berlin",period="week")
            self.assertEqual(len(got["days"]),7)
            self.assertEqual(got["days"][-2]["elapsed_minutes"],minutes)
            self.assertIsNone(got["import_kwh"])
    def test_midnight_and_missing_vs_zero(self):
        got=calendar_report([],at(0),zone="UTC",period="day")
        self.assertEqual(got["elapsed_minutes"],0); self.assertFalse(got["complete"])
        self.assertIsNone(got["import_kwh"]);self.assertEqual(got["days"][0]["status"],"not_started")
        got=calendar_report([(at(0),0),(at(60),0)],at(60),zone="UTC",period="day")
        self.assertEqual(got["import_kwh"],0); self.assertIsNone(got["estimated_import_cost_eur"])
        self.assertTrue(got["complete"])
    def test_cutover_and_offline_gap_cannot_be_bridged(self):
        rows=[(at(t),3600 if t!=60 else None) for t in (0,60,120,180,240)]
        got=calendar_report(rows,at(240),zone="UTC",period="day",cutovers=[at(210)])
        self.assertEqual(got["import_kwh"],.06);self.assertEqual(got["coverage_percent"],25)
        self.assertEqual(got["invalid_sample_count"],1)
    def test_invalid_options_no_silent_fallback(self):
        for kw in ({"tariff":True},{"tariff":float("inf")},{"gap":True},{"gap":301},{"zone":"NoSuch/Zone"},{"period":"all"}):
            opts={"zone":"UTC","period":"day"};opts.update(kw)
            with self.assertRaises(ValueError): calendar_report([],at(0),**opts)
        with self.assertRaises(ValueError): calendar_report([(at(60),1),(at(0),1)],at(120),zone="UTC",period="day")
    def test_csv_and_cli_exclusive_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);archive=root/"archive.jsonl";cal=root/"cal.json";out=root/"report.csv"
            write_rows(archive,[legacy(at(0)),legacy(at(60))])
            cal.write_text(json.dumps({"schema":"joenergy.calibration/v1","default_house_l2_reverse":True,"events":[]}))
            cmd=[sys.executable,"-B","-m","JoEnergy.grid_calendar",str(archive),"--legacy-house-copy","--calibration",str(cal),
                 "--as-of",at(60).isoformat(),"--timezone","UTC","--period","month","--csv",str(out),"--tariff","0.4"]
            run=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            data=json.loads(run.stdout);self.assertFalse(data["record_hashes_match"])
            self.assertEqual(data["import_kwh"],.008)
            blob=out.read_bytes();self.assertTrue(blob.startswith(b"\xef\xbb\xbf"));self.assertIn("0,008".encode(),blob)
            self.assertEqual(blob,calendar_csv(data))
            second=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(second.returncode,2);self.assertEqual(out.read_bytes(),blob)
            cal.unlink();out.unlink()
            self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)
            self.assertFalse(out.exists())

if __name__=="__main__": unittest.main()
