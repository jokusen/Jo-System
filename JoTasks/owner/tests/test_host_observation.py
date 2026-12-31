"""Pure fixtures and read-only queue evidence; no live host changes."""
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import host_observation as obs
import jocontrol_planner
from resource_policy import HostSnapshot, read_linux_snapshot


def good(**changes):
    values = dict(ram=8192, free=40000, memory=0.1, io=0.2, swap=99.9,
                  archive="archive_work_pending")
    values.update(changes)
    return obs.observation(**values)


class ObservationTests(unittest.TestCase):
    def test_quiet_measurement_does_not_grant_stability(self):
        value = good()
        self.assertEqual(value["advice"], "no_observed_threshold_breach")
        self.assertEqual(value["mode"], "observation_only")
        self.assertNotIn("host_verified_stable", value)
        self.assertNotIn("rescue_state", value)
        self.assertEqual(obs.validate(value), value)

    def test_incomplete_measurements_defer(self):
        for key in ("ram", "free", "memory", "io"):
            with self.subTest(key=key):
                v = good(**{key:None})
                self.assertEqual(v["advice"], "defer")
                self.assertIn("MEASUREMENTS_UNKNOWN", v["reasons"])

    def test_thresholds(self):
        for change, reason in (({"free":32767},"LOW_DISK"),
                               ({"ram":4095},"LOW_RAM"),
                               ({"memory":1.01},"MEMORY_PRESSURE"),
                               ({"io":5.01},"IO_PRESSURE")):
            with self.subTest(reason=reason):
                v = good(**change)
                self.assertEqual(v["advice"], "defer")
                self.assertIn(reason,v["reasons"])
                self.assertEqual(obs.validate(v),v)

    def test_exact_thresholds_and_full_swap(self):
        self.assertEqual(good(free=32768,ram=4096,memory=1,io=5,swap=100)["reasons"],[])
        self.assertEqual(obs.swap_usage("SwapTotal: 2048 kB\nSwapFree: 0 kB\n"),100)
        self.assertIsNone(obs.swap_usage("SwapTotal: 0 kB\nSwapFree: 0 kB\n"))

    def test_archive_running_and_unknown_defer(self):
        for status,reason in (("archive_running","ARCHIVE_RUNNING"),("unknown","JODATA_UNKNOWN")):
            self.assertIn(reason,good(archive=status)["reasons"])
            self.assertEqual(good(archive=status)["advice"],"defer")

    def test_strict_psi_parser(self):
        raw="some avg10=2.40 avg60=2.01 avg300=0.50 total=123\nfull avg10=0.25 avg60=0.03 avg300=0.01 total=456\n"
        self.assertEqual(obs.psi_full(raw),0.25)
        for bad in ("",raw+raw,"full avg10=nan x","full avg10=101 x","full avg10=-1 x"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    obs.psi_full(bad)

    def test_swap_bad_input(self):
        for bad in ("", "SwapTotal: 1 kB\nSwapFree: 2 kB\n",
                    "SwapTotal: 1 kB\nSwapTotal: 2 kB\nSwapFree: 0 kB\n"):
            with self.assertRaises(ValueError):obs.swap_usage(bad)

    def test_rejects_bad_types_or_contradictions(self):
        for key,value in (("ram_mib",True),("free_mib",-1),("memory_psi",float("nan")),
                          ("swap_used_pct",101),("archive","inactive"),("advice","local"),
                          ("reasons",["private data"]),("mode","authorized")):
            with self.subTest(key=key):
                v=good();v[key]=value
                with self.assertRaises(ValueError):obs.validate(v)
        v=good();v["extra"]="secret"
        with self.assertRaises(ValueError):obs.validate(v)
        v=good(free=0);v["reasons"]=[]
        with self.assertRaises(ValueError):obs.validate(v)

    def test_measurement_failure_does_not_infer_healthy(self):
        host = HostSnapshot(8,4096,0.1)
        with patch.object(obs.shutil,"disk_usage",side_effect=OSError), \
             patch.object(obs.Path,"read_text",side_effect=OSError), \
             patch.object(obs,"read_archive",return_value="unknown"):
            v=obs.read_observation(host)
        self.assertIsNone(v["free_mib"])
        self.assertEqual(v["advice"],"defer")
        self.assertEqual(obs.validate(v),v)


class ArchiveTests(unittest.TestCase):
    now=1000000
    def rows(self):
        return [(obs.RESERVE,"DONE",self.now-10,self.now-5),
                (obs.ARCHIVE,"CONTINUE",self.now-100,self.now-90),
                (obs.COPIES,"DONE",self.now-600,self.now-590)]
    def test_pending_not_raw_rescue_inactive(self):
        self.assertEqual(obs.archive_observation(self.rows(),self.now),"archive_work_pending")
    def test_done_is_archive_only(self):
        rows=self.rows();rows[1]=(obs.ARCHIVE,"DONE",self.now-5,self.now-1)
        self.assertEqual(obs.archive_observation(rows,self.now),"archive_jobs_done")
    def test_running(self):
        rows=self.rows();rows[1]=(obs.ARCHIVE,"RUNNING",self.now-1,self.now-500)
        self.assertEqual(obs.archive_observation(rows,self.now),"archive_running")
    def test_stale_future_missing_duplicate_and_bad_state(self):
        rows=self.rows()
        bad=[rows[:2],rows+[rows[0]], [rows[0],rows[0],rows[2]],
             [(obs.RESERVE,"DONE",0,self.now-901),*rows[1:]],
             [(obs.RESERVE,"DONE",0,self.now+1),*rows[1:]],
             [(obs.RESERVE,"DONE",0,None),*rows[1:]],
             [(obs.RESERVE,"INVALID",0,self.now),*rows[1:]]]
        for case in bad:
            self.assertEqual(obs.archive_observation(case,self.now),"unknown")
    def test_actual_read_only_sqlite_and_missing_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"queue.db"
            with sqlite3.connect(p) as c:
                c.execute("create table jobs(name,state,last_started,last_finished,private_payload)")
                c.executemany("insert into jobs values(?,?,?,?,?)",[(*row,"DO_NOT_EXPORT") for row in self.rows()])
            before=hashlib.sha256(p.read_bytes()).digest()
            with patch.object(obs,"JODATA_DB",p),patch.object(obs.time,"time",return_value=self.now):
                self.assertEqual(obs.read_archive(),"archive_work_pending")
            self.assertEqual(before,hashlib.sha256(p.read_bytes()).digest())
            with patch.object(obs,"JODATA_DB",p.with_name("missing")):
                self.assertEqual(obs.read_archive(),"unknown")
            self.assertFalse(p.with_name("missing").exists())
            link=p.with_name("link");link.symlink_to(p)
            with patch.object(obs,"JODATA_DB",link):
                self.assertEqual(obs.read_archive(),"unknown")


class PlannerTests(unittest.TestCase):
    def test_adapter_accepts_observation_but_preserves_original_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"planner.py";p.touch()
            data={"schema":"jocontrol-preview-v1","mode":"read_only_dry_run",
                  "host_verified_stable":False,"rescue_state":"unknown","jobs":[],
                  "history":[],"host_observation":good()}
            with patch.object(jocontrol_planner.subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(data).encode())):
                out=jocontrol_planner.planner_snapshot(p)
            self.assertEqual(out["host_observation"],good())
            self.assertIs(out["host_verified_stable"],False)
            self.assertEqual(out["rescue_state"],"unknown")
            data["host_observation"]["advice"]="execute"
            with patch.object(jocontrol_planner.subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(data).encode())):
                with self.assertRaises(RuntimeError):jocontrol_planner.planner_snapshot(p)

class RenderTests(unittest.TestCase):
    def test_numeric_display_without_approval(self):
        import jocontrol_view
        from test_development_readonly_page import SAMPLE, PLANNER, PROVIDERS
        p=copy.deepcopy(PLANNER)
        p["host_observation"]=good(free=30000,archive="archive_running")
        page=jocontrol_view.render(SAMPLE,p,PROVIDERS).decode()
        for text in ("Ressourcenbeobachtung","Speicherreserve unter 32 GiB",
                     "Archivprüfung läuft","Host noch nicht bestätigt",
                     "keine Host- oder Rettungsfreigabe."):
            self.assertIn(text,page)

    def test_untrusted_or_missing_observation_not_rendered(self):
        import jocontrol_view
        from test_development_readonly_page import SAMPLE, PLANNER, PROVIDERS
        p=copy.deepcopy(PLANNER)
        for value in (None,{"secret":"DO_NOT_RENDER"},good()|{"advice":"execute"}):
            p["host_observation"]=value
            page=jocontrol_view.render(SAMPLE,p,PROVIDERS).decode()
            self.assertNotIn("DO_NOT_RENDER",page)
            self.assertNotIn("Ressourcenbeobachtung",page)
            self.assertIn("Host noch nicht bestätigt",page)

if __name__=="__main__":unittest.main()
