"""Fixture tests: the held diagnostic never imports project workload code."""
import os
import signal
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import project_isolation_observer as i

class HeldProbeTests(unittest.TestCase):
    def setUp(self):
        self.unit="jotasks-project-"+"a"*32+".service"
        self.project=SimpleNamespace(parallel=True,regression=True,device=1,inode=2)
        self.suffix=["/usr/bin/python3","-I","-B","-c",i.regression.EXECUTOR,
                     "1","2",self.unit,str(i.suite.scratch_path(self.unit))]
        self.argv=[str(i.pinned_launcher.PATH),"sandbox"]+self.suffix

    def test_exact_fixed_inert_payload(self):
        with patch.object(i.owner,"sandbox_argv",return_value=self.argv) as build:
            argv=i.held_probe_argv(self.unit,self.project)
        build.assert_called_once_with(self.unit,self.project,candidate=(i.regression.CASE,None))
        self.assertEqual(argv,self.argv[:-len(self.suffix)]+self.suffix[:4]+[i.HELD_EXECUTOR]+self.suffix[5:])
        self.assertNotIn(i.regression.EXECUTOR,argv)
        self.assertEqual(self.argv[-len(self.suffix):],self.suffix)

    def test_wrong_profile_and_unit_denied(self):
        with patch.object(i.owner,"sandbox_argv") as build:
            self.project.parallel=False
            with self.assertRaises(ValueError):i.held_probe_argv(self.unit,self.project)
            with self.assertRaises(ValueError):i.observe_held(self.unit,self.project)
            self.project.parallel=True
            with self.assertRaises(ValueError):i.held_probe_argv("other.service",self.project)
            build.assert_not_called()

    def test_drift_and_missing_pin_denied(self):
        for argv in (self.argv[:-1]+["other"],["not-pinned"]+self.suffix):
            with patch.object(i.owner,"sandbox_argv",return_value=argv):
                with self.assertRaises(ValueError):i.held_probe_argv(self.unit,self.project)

    def test_only_job_control_stop_is_accepted(self):
        i.require_stopped("State:\tT (stopped)\n")
        for raw in ("", "State:\tS (sleeping)\n", "State:\tt (tracing stop)\n",
                    "State:\tT (stopped)\nState:\tT (stopped)\n","State:\n"):
            with self.assertRaises(ValueError):i.require_stopped(raw)

    @unittest.skipUnless(sys.platform.startswith("linux"),"Linux process-state fixture")
    def test_fixture_resume_exits_without_work(self):
        proc=subprocess.Popen([sys.executable,"-I","-B","-c",i.HELD_EXECUTOR])
        try:
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                pid,status=os.waitpid(proc.pid,os.WNOHANG|os.WUNTRACED)
                if pid:
                    self.assertTrue(os.WIFSTOPPED(status))
                    break
                time.sleep(.01)
            else:self.fail("fixture did not stop")
            os.kill(proc.pid,signal.SIGCONT)
            self.assertEqual(proc.wait(timeout=3),75)
        finally:
            if proc.poll() is None:proc.kill()
            proc.wait(timeout=3)

    def test_legacy_observer_remains_distinct(self):
        with patch.object(i,"_observe",return_value={"authorizes_execution":False}) as observe:
            i.observe(self.unit,self.project)
            observe.assert_called_once_with(self.unit,self.project,held=False)
            i.observe_held(self.unit,self.project)
            self.assertEqual(observe.call_args.kwargs,{"held":True})
