import json
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoPower.telemetry_record import PowerTelemetryRecorder
from JoPower.telemetry_summary import summarize_telemetry_file
from JoPower.thermondo_snapshot import parse_snapshot


def snapshot():
    return {
        "source": {"source_id":"example-hems","domain":"HEMS",
                   "backend":"thermondo_local","device_id":"example-manager",
                   "channel_id":"site","read_only":True},
        "observed_at_utc":"2020-01-01T10:00:10Z", "monotonic_s":100,
        "point":{"t":"2020-01-01T10:00:00Z","v":2,"cW":850,"pW":300,
                 "bcW":100,"bdW":0,"cWh":2.4,"pWh":.8,"iWh":1.9,"eWh":.2,
                 "devices":[{"_id":"DO_NOT_EXPORT","signal":"connected","power":550}]},
    }


class ThermondoSnapshotTests(unittest.TestCase):
    def test_exact_flow_mapping_and_separate_timestamps(self):
        record = parse_snapshot(snapshot()).to_dict()
        self.assertEqual(record["metrics"]["consumption_w"],850)
        self.assertEqual(record["metrics"]["production_w"],300)
        self.assertEqual(record["metrics"]["battery_discharge_w"],0)
        self.assertEqual(record["metrics"]["grid_import_interval_wh"],1.9)
        self.assertEqual(record["metrics"]["grid_export_interval_wh"],.2)
        self.assertNotIn("energy_import_wh",record["metrics"])
        self.assertNotIn("energy_export_wh",record["metrics"])
        self.assertEqual(record["observed_at_utc"],"2020-01-01T10:00:10Z")
        self.assertEqual(record["extra"]["provider_reported_at_utc"],"2020-01-01T10:00:00Z")
        self.assertEqual(record["extra"]["reported_age_seconds"],10)
        self.assertFalse(record["extra"]["physical_sample_time_verified"])
        self.assertTrue(record["extra"]["capture_only"])
        self.assertNotIn("DO_NOT_EXPORT",json.dumps(record))

    def test_invalid_missing_fields_do_not_become_zero(self):
        s = snapshot()
        s["point"].update(cW=True,pW=-8,bcW=10**1000,bdW=float("inf"))
        r = parse_snapshot(s)
        for key in ["consumption_w","production_w","battery_charge_w","battery_discharge_w",
                    "direct_pv_consumption_interval_wh"]:
            self.assertIsNone(r.metrics[key])
        self.assertEqual(r.quality,"invalid_metrics")

    def test_no_time_fallback_or_future_point(self):
        for bad in (None,"","2020-01-01T10:00:00","2020-01-01T10:01:00Z"):
            s = snapshot()
            s["point"]["t"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_snapshot(s)

    def test_snapshot_applies_live_freshness_limit(self):
        for observed, expected in (
                ("2020-01-01T10:02:00Z", "raw"),
                ("2020-01-01T10:02:00.001Z", "stale_provider_timestamp"),
                ("2020-01-01T12:00:00Z", "stale_provider_timestamp")):
            s = snapshot()
            s["observed_at_utc"] = observed
            with self.subTest(observed=observed):
                record = parse_snapshot(s)
                self.assertEqual(record.quality, expected)
                self.assertEqual(record.metrics["consumption_w"], 850)
                self.assertEqual(record.metrics["battery_discharge_w"], 0)

    def test_summary_excludes_stale_new_and_historical_snapshots(self):
        fresh = snapshot()
        fresh["point"]["cW"] = 0
        stale = snapshot()
        stale["observed_at_utc"] = "2020-01-01T10:05:00Z"
        later = snapshot()
        later["observed_at_utc"] = "2020-01-01T10:07:00Z"
        # Older normalizers wrote raw-quality capture-only records even
        # when provider time was stale. Reproduce their exact semantics.
        historical = replace(parse_snapshot(later), quality="raw")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"test.jsonl"
            with PowerTelemetryRecorder(p) as rec:
                rec.append(parse_snapshot(fresh))
                rec.append(parse_snapshot(stale))
                rec.append(historical)
            report = summarize_telemetry_file(p)
            self.assertEqual(report["samples"], 3)
            self.assertEqual(report["online_samples"], 3)
            self.assertEqual(report["power_samples"], 1)
            self.assertEqual(report["hems"]["consumption_w"],
                             {"samples":1, "min":0, "max":0, "mean":0})
            self.assertEqual(report["quality_counts"],
                             {"raw":1, "stale_provider_timestamp":2})

    def test_historical_snapshot_timestamp_must_be_valid_for_summary(self):
        for bad in (None, "not-a-time", "2020-01-01T10:01:00Z"):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as td:
                record = parse_snapshot(snapshot())
                historical = replace(record, extra={
                    **record.extra, "provider_reported_at_utc":bad})
                p = Path(td)/"test.jsonl"
                with PowerTelemetryRecorder(p) as rec:
                    rec.append(historical)
                report = summarize_telemetry_file(p)
                self.assertEqual(report["power_samples"], 0)
                self.assertIsNone(report["hems"]["consumption_w"])
                self.assertEqual(report["quality_counts"], {"invalid_provider_timestamp":1})

    def test_version_role_and_error_response(self):
        for changes in ({"v":3},{"v":True},{"error":"not_available"}):
            s = snapshot(); s["point"].update(changes)
            with self.assertRaises(ValueError):
                parse_snapshot(s)
        for changes in ({"domain":"HOUSE_MAIN"},{"read_only":False},{"channel_id":"device:0"}):
            s = snapshot(); s["source"].update(changes)
            with self.assertRaises(ValueError):
                parse_snapshot(s)

    def test_empty_point_is_not_valid_zero(self):
        s = snapshot()
        s["point"] = {"t":"2020-01-01T10:00:00Z","v":2}
        r = parse_snapshot(s)
        self.assertEqual(r.quality,"no_metrics")
        self.assertTrue(all(v is None for v in r.metrics.values()))

    def test_recorder_and_summary_do_not_treat_interval_wh_as_counters(self):
        a = snapshot()
        b = snapshot()
        b["observed_at_utc"]="2020-01-01T10:00:20Z"
        b["point"]["t"]="2020-01-01T10:00:10Z"
        b["point"]["iWh"]=3
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"test.jsonl"
            with PowerTelemetryRecorder(p) as rec:
                rec.append(parse_snapshot(a)); rec.append(parse_snapshot(b))
            summary = summarize_telemetry_file(p)
            self.assertEqual(summary["samples"],2)
            self.assertIsNone(summary["energy_import_delta_wh"])
            self.assertIsNone(summary["energy_export_delta_wh"])

    def test_cli_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"point.json"
            p.write_text(json.dumps(snapshot()))
            cmd=[sys.executable,"-B","-m","JoPower.thermondo_snapshot",str(p)]
            r=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)["metrics"]["consumption_w"],850)
            p.write_text('{"point":{},"point":{}}')
            r=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertEqual(r.stdout,"")


if __name__ == "__main__":
    unittest.main()
