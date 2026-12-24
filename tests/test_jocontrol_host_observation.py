import unittest
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from JoControl import host_observation as obs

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

    def test_invalid_input_never_reports_quiet(self):
        for changes in ({"memory":10**400},{"ram":True},{"archive":[]},
                        {"io": float("nan")},{"free":-1},{"swap":101}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    good(**changes)

    def test_cli_and_planner_integration(self):
        from JoTasks.resource_coordination import plan
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"resources.json"
            p.write_text(json.dumps(dict(ram=8192,free=40000,memory=0.1,
                                         io=9,swap=0,archive="archive_work_pending")))
            before=p.read_bytes()
            r=subprocess.run([sys.executable,'-B','-m','JoControl.host_observation',str(p)],
                             capture_output=True,text=True,check=True)
            out=json.loads(r.stdout)
            self.assertEqual(obs.validate(out)['reasons'],['IO_PRESSURE'])
            self.assertEqual(plan([['sha256/fixture','analyse',4,900,'CONTINUE',950]],
                                  [['queued',900,None,1]],0,out['reasons'],1000)['preference'],
                             'WAIT_FOR_RESOURCES')
            self.assertEqual(p.read_bytes(),before)
            p.write_text('{"ram": true}')
            r=subprocess.run([sys.executable,'-B','-m','JoControl.host_observation',str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertEqual(json.loads(r.stdout)['advice'],'defer')
