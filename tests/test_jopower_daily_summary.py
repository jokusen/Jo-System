from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys
from unittest.mock import patch

from JoPower.telemetry_record import PowerSourceDescriptor,PowerTelemetryRecord,PowerTelemetryRecorder

DATE="2026-01-02"
class DailySummaryTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.desc=PowerSourceDescriptor("example","HOUSE_MAIN","shelly_switch","fictional","switch:0")

    def record(self,stamp,power=0,desc=None,fp=True):
        return PowerTelemetryRecord(desc or self.desc,stamp,1,{"active_power_w":power},True,"raw",
            software_fingerprint="sha256:"+"a"*64 if fp else "",
            config_fingerprint="sha256:"+"b"*64 if fp else "")

    def write(self,rows,desc=None):
        d=desc or self.desc
        folder=self.root/d.domain.value/d.source_id
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/(DATE+".jsonl")
        with PowerTelemetryRecorder(path) as r:
            for row in rows:r.append(row)
        return path

    def legacy(self,date=DATE):
        from JoPower.daily_summary import summarize_telemetry_tree
        return summarize_telemetry_tree(self.root,date)

    def test_original_tree_preserves_source_roles_and_zero(self):
        self.write([self.record(DATE+"T12:00:00Z",0)])
        other=PowerSourceDescriptor("separate","JOLAB_POWER","shelly_switch","second","switch:0")
        self.write([self.record(DATE+"T12:00:00Z",35,other)],other)
        r=self.legacy()
        self.assertEqual(len(r["sources"]),2)
        self.assertTrue(r["all_discovered_files_valid"])
        self.assertFalse(r["daily_coverage_verified"])
        self.assertEqual({s["domain"]:s["summary"]["active_power_w"]["mean"] for s in r["sources"]},
                         {"HOUSE_MAIN":0,"JOLAB_POWER":35})
        self.assertNotIn(str(self.root),json.dumps(r))

    def test_legacy_reject_cross_day_but_keep_other_source(self):
        self.write([self.record("2026-01-03T00:00:00Z")])
        other=PowerSourceDescriptor("separate","JOLAB_POWER","shelly_switch","second","switch:0")
        self.write([self.record(DATE+"T12:00:00Z",35,other)],other)
        r=self.legacy()
        self.assertFalse(r["all_discovered_files_valid"])
        self.assertEqual([x["status"] for x in r["sources"]],["invalid","summarized"])

    def test_missing_provenance_not_repaired_or_claimed_valid(self):
        self.write([self.record(DATE+"T12:00:00Z",10,fp=False)])
        r=self.legacy()
        self.assertTrue(r["all_discovered_files_valid"])
        self.assertEqual(r["sources"][0]["provenance"]["missing_or_invalid_rows"],1)
        self.assertFalse(r["sources"][0]["provenance"]["all_fingerprints_present"])
        self.assertFalse(r["sources"][0]["summary"]["provenance_verified"])
        self.assertFalse(r["all_selected_fingerprints_present"])

    def test_legacy_layout_mismatch_is_rejected(self):
        p=self.write([self.record(DATE+"T12:00:00Z")])
        target=p.parent.with_name("wrong")
        p.parent.rename(target)
        self.assertEqual(self.legacy()["sources"][0]["status"],"invalid")

    def test_invalid_date_and_empty_not_pass(self):
        for d in ("20260102","2026-1-2","../2026-01-02","2026-02-31"):
            with self.assertRaises(ValueError):self.legacy(d)
        self.assertFalse(self.legacy()["all_discovered_files_valid"])

    def make_capture(self):
        from JoPower.capture import capture
        cfg=self.root/"private.json"
        cfg.write_text(json.dumps({"format_version":1,"sources":[{
            **self.desc.to_dict(),"base_url":"http://127.0.0.1"}],"interval_s":1}))
        dest=self.root/"series"
        rows=[self.record("2026-01-01T23:59:59Z",10),
              self.record("2026-01-02T00:00:00Z",0)]
        with patch("JoPower.capture.read_meter",side_effect=rows),patch("JoPower.capture.time.sleep"):
            capture(cfg,dest,samples=2)
        return dest

    def test_actual_capture_receipt_and_utc_day_filter(self):
        from JoPower.daily_summary import summarize_capture
        dest=self.make_capture()
        r=summarize_capture(dest,DATE)
        self.assertTrue(r["capture_receipt_consistent"])
        s=r["sources"][0]
        self.assertEqual(s["file_samples"],2)
        self.assertEqual(s["summary"]["samples"],1)
        self.assertEqual(s["summary"]["active_power_w"]["mean"],0)
        self.assertFalse(r["daily_coverage_verified"])

    def test_missing_completion_marker_is_not_a_complete_capture(self):
        from JoPower.daily_summary import summarize_capture
        dest=self.make_capture()
        (dest/"capture-result.json").unlink()
        r=summarize_capture(dest,DATE)
        self.assertFalse(r["capture_receipt_consistent"])
        self.assertEqual(r["sources"][0]["status"],"summarized")

    def test_rehashed_mismatched_fingerprint_rejected(self):
        from JoPower.daily_summary import summarize_capture
        dest=self.make_capture()
        p=dest/"source-0001.jsonl"
        p.unlink()
        with PowerTelemetryRecorder(p) as r:
            r.append(self.record(DATE+"T00:00:00Z"))
        report=summarize_capture(dest,DATE)
        self.assertFalse(report["capture_receipt_consistent"])
        self.assertEqual(report["sources"][0]["status"],"invalid")

    def test_wrong_receipt_count_not_confirmed(self):
        from JoPower.daily_summary import summarize_capture
        dest=self.make_capture()
        p=dest/"capture-result.json"
        result=json.loads(p.read_text())
        result["samples_written"]=1
        p.write_text(json.dumps(result))
        self.assertFalse(summarize_capture(dest,DATE)["capture_receipt_consistent"])

    def test_manifest_cannot_follow_arbitrary_path(self):
        from JoPower.daily_summary import summarize_capture
        dest=self.make_capture()
        p=dest/"source-manifest.json"
        data=json.loads(p.read_text())
        data["sources"][0]["record_file"]="../private.json"
        p.write_text(json.dumps(data))
        with self.assertRaises(ValueError):summarize_capture(dest,DATE)

    def test_cli_partial_provenance_return_code_and_no_overwrite(self):
        path=self.write([self.record(DATE+"T12:00:00Z",10,fp=False)])
        before=path.read_bytes()
        cmd=[sys.executable,"-B","-m","JoPower.daily_summary","--root",str(self.root),"--date",DATE]
        proc=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(proc.returncode,1)
        self.assertTrue(json.loads(proc.stdout)["day_has_samples"])
        self.assertEqual(path.read_bytes(),before)
