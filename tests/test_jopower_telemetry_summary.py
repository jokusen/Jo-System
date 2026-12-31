import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoPower.telemetry_summary import summarize_telemetry_file

def row(second, power, imp=None, exp=None, online=True, quality="raw"):
    metrics = {"active_power_w":power}
    if imp is not None: metrics["energy_import_wh"]=imp
    if exp is not None: metrics["energy_export_wh"]=exp
    return {"schema":"jolight.power-telemetry/v1",
            "source":{"source_id":"example-source","domain":"JOLAB_POWER",
                      "backend":"example","device_id":"example-device","channel_id":"meter","read_only":True},
            "observed_at_utc":f"2020-01-01T04:00:{second:02}Z",
            "monotonic_s":float(second),"metrics":metrics,"online":online,"quality":quality,
            "software_fingerprint":"","config_fingerprint":"","event":None,
            "phase":None,"run_id":None,"fixture_id":None,"source_reference":None,"extra":{}}

def signed(row):
    body=dict(row)
    body["record_id"]="sha256:"+hashlib.sha256(json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    return body

class PowerSummaryTests(unittest.TestCase):
    def summarize(self, rows, signer=True):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"power.jsonl"
            p.write_text("".join(json.dumps(signed(x) if signer else x)+"\n" for x in rows))
            return summarize_telemetry_file(p)

    def test_existing_summary(self):
        r=self.summarize([row(0,10,100,5),row(10,-5,101.5,5.7)])
        self.assertEqual(r["samples"],2)
        self.assertEqual(r["online_fraction"],1.0)
        self.assertEqual(r["active_power_w"]["min"],-5)
        self.assertEqual(r["active_power_w"]["mean"],2.5)
        self.assertEqual(r["active_power_w"]["max"],10)
        self.assertEqual(r["energy_import_delta_wh"],1.5)
        self.assertAlmostEqual(r["energy_export_delta_wh"],.7,places=9)
        self.assertFalse(r["provenance_verified"])

    def test_different_source_identity_or_missing_fields_rejected(self):
        for key in ("channel_id","device_id","backend","source_id","domain"):
            rows=[row(0,10),row(10,20)]
            rows[1]["source"][key]="different"
            with self.subTest(key=key):
                with self.assertRaises(ValueError): self.summarize(rows)
        r=row(0,10)
        del r["source"]["source_id"]
        with self.assertRaises(ValueError): self.summarize([r])

    def test_missing_record_id_and_modified_record_rejected(self):
        with self.assertRaises(ValueError): self.summarize([row(0,10)],signer=False)
        r=signed(row(0,10)); r["metrics"]["active_power_w"]=20
        with self.assertRaises(ValueError): self.summarize([r],signer=False)

    def test_monotonic_time_and_timezone(self):
        for rows in ([row(10,10),row(0,10)],[row(0,10),row(0,20)]):
            with self.assertRaises(ValueError): self.summarize(rows)
        r=row(0,10); r["observed_at_utc"]="2020-01-01T04:00:00"
        with self.assertRaises(ValueError): self.summarize([r])

    def test_reset_and_single_counter_are_unknown(self):
        r=self.summarize([row(0,10,100,5),row(10,10,90),row(20,10,110)])
        self.assertIsNone(r["energy_import_delta_wh"])
        self.assertIsNone(r["energy_export_delta_wh"])

    def test_offline_not_in_power_or_counter_summary(self):
        r=self.summarize([row(0,10,100,5),row(10,999,999,999,online=False),row(20,-5,110,6)])
        self.assertEqual(r["active_power_w"]["max"],10)
        self.assertEqual(r["online_samples"],2)
        self.assertEqual(r["energy_import_delta_wh"],10)

    def test_nonraw_online_samples_remain_diagnostic_not_measurements(self):
        for quality in ("reported_error","stale_provider_timestamp","derived","no_metrics"):
            with self.subTest(quality=quality):
                r=self.summarize([row(0,0,100,10),row(10,900,900,900,quality=quality),
                                  row(20,20,110,12)])
                self.assertEqual(r["online_samples"],3)
                self.assertEqual(r["quality_counts"],{quality:1,"raw":2})
                self.assertEqual(r["power_samples"],2)
                self.assertEqual(r["active_power_w"],{"min":0,"mean":10,"max":20})
                self.assertEqual(r["energy_import_delta_wh"],10)
                self.assertEqual(r["energy_export_delta_wh"],2)
                only=self.summarize([row(0,0,100,10,quality=quality),row(10,0,120,11,quality=quality)])
                self.assertIsNone(only["active_power_w"])
                self.assertIsNone(only["energy_import_delta_wh"])

    def test_known_shelly_backend_uses_its_own_power_field(self):
        for backend,key,other in (("shelly_switch","active_power_w","total_active_power_w"),
                                  ("shelly_em","total_active_power_w","active_power_w")):
            with self.subTest(backend=backend):
                first=row(0,0); first["source"]["backend"]=backend
                first["metrics"]={key:0,other:999}
                second=row(10,0);second["source"]["backend"]=backend
                second["metrics"]={other:888}
                r=self.summarize([first,second])
                self.assertEqual(r["power_samples"],1)
                self.assertEqual(r["active_power_w"],{"min":0,"mean":0,"max":0})

    def test_invalid_metric_does_not_count_as_zero(self):
        r=self.summarize([row(0,True),row(10,5)])
        self.assertEqual(r["active_power_w"]["min"],5)
        self.assertEqual(r["power_samples"],1)

    def test_explicit_bad_primary_does_not_fall_back_to_alias(self):
        r=row(0,None); r["metrics"]["total_active_power_w"]=20
        self.assertIsNone(self.summarize([r])["active_power_w"])
        del r["metrics"]["active_power_w"]
        self.assertEqual(self.summarize([r])["active_power_w"]["mean"],20)

    def test_duplicate_keys_and_large_lines_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"input.jsonl"
            for raw in (b'{"schema":"x","schema":"y"}\n', b" "*131073):
                p.write_bytes(raw)
                with self.assertRaises(ValueError): summarize_telemetry_file(p)

    def test_cli_no_identifiers_or_source_path(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"sample.jsonl"
            p.write_text(json.dumps(signed(row(0,10)))+"\n")
            original=p.read_bytes()
            r=subprocess.run([sys.executable,"-B","-m","JoPower.telemetry_summary",str(p)],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            for value in ("example-device","example-source",str(p)):
                self.assertNotIn(value,r.stdout)
            self.assertEqual(p.read_bytes(),original)
            p.write_text(json.dumps(row(0,10))+"\n")
            r=subprocess.run([sys.executable,"-B","-m","JoPower.telemetry_summary",str(p)],capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertIn("line 1",r.stderr)

if __name__=="__main__": unittest.main()
