import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys
import os

from JoPower.telemetry_record import _sha256_json


class ElectricalStoreTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.folder=self.root/"private"
        self.folder.mkdir()
        self.summary=self.root/"summary.json"
        self.meta=self.root/"mapping.json"
        point={"level_pct":10,"values_w":[.8,.9,.85],"mean_w":.85,
               "span_w":.1,"confirmation_span_limit_w":.35,"confirmed_repeatability":True}
        self.s={"schema":"jopower-repeatability/v1","runs":["r1","r2","r3"],
                "fixtures":{"fiction-a":[point]}}
        self.m={"fixture_profiles":{"fiction-a":"spotone_11"},"source":{
            "source_id":"example-meter","domain":"JOLAB_POWER","backend":"shelly_switch",
            "device_id":"example-device","channel_id":"switch:0","read_only":True}}
        self.write()

    def write(self):
        self.summary.write_text(json.dumps(self.s))
        self.meta.write_text(json.dumps(self.m))

    def ingest(self):
        from JoPower.electrical_candidate_store import ingest_repeatability_summary
        return ingest_repeatability_summary(self.summary,self.meta,self.folder)

    def archive(self):
        from JoPower.electrical_candidate_store import read_archive
        return read_archive(self.folder)

    def test_ingest_real_recomputed_candidate_not_active_fact(self):
        r=self.ingest()
        self.assertEqual(r["new_candidates"],1)
        row=next(iter(self.archive()["current"].values()))
        self.assertTrue(row["eligible_for_review_only"])
        for flag in ("physical_confirmation_verified","profile_identity_verified",
                     "run_provenance_verified","true_inrush_measured"):
            self.assertFalse(row[flag])
        self.assertAlmostEqual(row["points"][0]["mean_w"],.85)
        self.assertEqual(row["summary_sha256"],"sha256:"+hashlib.sha256(self.summary.read_bytes()).hexdigest())
        self.assertNotIn(str(self.root),json.dumps(row))

    def test_distinct_fixture_instances_same_profile_remain_separate(self):
        self.s["fixtures"]["fiction-b"]=copy.deepcopy(self.s["fixtures"]["fiction-a"])
        self.m["fixture_profiles"]["fiction-b"]="spotone_11"
        self.write()
        self.assertEqual(self.ingest()["new_candidates"],2)
        self.assertEqual(len(self.archive()["current"]),2)

    def test_history_and_idempotent_old_replay(self):
        self.ingest()
        original=copy.deepcopy(self.s)
        before=self.archive()
        self.s["runs"]=["r4","r5","r6"]
        self.write()
        self.ingest()
        evolved=self.archive()
        key=next(iter(before["current"]))
        self.assertEqual(len(evolved["history"][key]),1)
        self.assertEqual(evolved["history"][key][0],before["current"][key])
        self.s=original
        self.write()
        r=self.ingest()
        self.assertEqual(r["already_recorded"],1)
        self.assertEqual(self.archive(),evolved)

    def test_invalid_summary_does_not_change_archive(self):
        self.ingest()
        path=self.folder/"electrical_candidates.json"
        before=path.read_bytes()
        self.s["fixtures"]["fiction-a"][0]["confirmed_repeatability"]="true"
        self.write()
        with self.assertRaises(ValueError):self.ingest()
        self.assertEqual(path.read_bytes(),before)

    def test_tampered_history_and_physical_flag_rejected(self):
        self.ingest()
        path=self.folder/"electrical_candidates.json"
        data=json.loads(path.read_text())
        row=next(iter(data["current"].values()))
        row["physical_confirmation_verified"]=True
        body={k:v for k,v in row.items() if k not in ("fact_id","recorded_at_utc")}
        row["fact_id"]=_sha256_json(body)
        path.write_text(json.dumps(data))
        before=path.read_bytes()
        with self.assertRaises(ValueError):self.ingest()
        self.assertEqual(path.read_bytes(),before)

    def test_lock_never_removed_or_overwritten_when_already_present(self):
        lock=self.folder/"electrical_candidates.json.lock"
        lock.write_text("existing writer")
        with self.assertRaises(FileExistsError):self.ingest()
        self.assertEqual(lock.read_text(),"existing writer")
        self.assertFalse((self.folder/"electrical_candidates.json").exists())

    def test_cli_writes_only_review_archive_and_aggregated_receipt(self):
        active=self.folder/"fixture_knowledge.json"
        active.write_text("existing active data")
        before=(self.summary.read_bytes(),self.meta.read_bytes())
        proc=subprocess.run([sys.executable,"-B","-m","JoPower.electrical_candidate_store",
            str(self.folder),str(self.summary),str(self.meta)],capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        result=json.loads(proc.stdout)
        self.assertEqual(result["new_candidates"],1)
        self.assertFalse(result["active_knowledge_changed"])
        self.assertNotIn("fiction-a",proc.stdout)
        self.assertNotIn(str(self.root),proc.stdout)
        self.assertEqual(active.read_text(),"existing active data")
        self.assertEqual(before,(self.summary.read_bytes(),self.meta.read_bytes()))
        if os.name=="posix":
            self.assertEqual((self.folder/"electrical_candidates.json").stat().st_mode&0o777,0o600)

    def test_changed_meter_source_does_not_replace_previous_series(self):
        self.ingest()
        self.m["source"]["device_id"]="another-fictional-device"
        self.write()
        self.ingest()
        self.assertEqual(len(self.archive()["current"]),2)
        self.assertEqual(self.archive()["history"],{})

    def test_rehashed_inconsistent_curve_not_accepted(self):
        from JoPower.electrical_candidate_store import _OBSERVED, _BODY
        self.ingest()
        path=self.folder/"electrical_candidates.json"
        data=json.loads(path.read_text())
        row=next(iter(data["current"].values()))
        row["points"][0]["std_w_population"]=9.0
        row["candidate_id"]=_sha256_json({k:row[k] for k in _OBSERVED})
        row["fact_id"]=_sha256_json({k:row[k] for k in _BODY})
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):self.archive()
