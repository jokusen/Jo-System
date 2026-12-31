"""Retained handle lifecycle: disposable process only, no sandbox dispatch."""
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import project_isolation_observer as i

UNIT="jotasks-project-"+"a"*32+".service"
PROJECT=SimpleNamespace(parallel=True,regression=True)

@unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os,"pidfd_open")
                     and hasattr(i.time,"CLOCK_BOOTTIME"),"Linux pidfd required")
class SessionTests(unittest.TestCase):
    def setUp(self):
        # Child waits for EOF, then exits naturally. No signals or real work.
        self.child=subprocess.Popen([sys.executable,"-I","-B","-c",
                                     "import sys;sys.stdin.read()"],
                                    stdin=subprocess.PIPE)
        self.addCleanup(self.finish_child)
        self.fd=os.pidfd_open(self.child.pid)
        self.owns_fd=True
        self.addCleanup(self.close_if_open)
        self.identity=i.prelaunch.Process("b"*32,self.child.pid,123,1,2,(10,11,12,13))
        self.report=dict(mode="held_probe_observation_only",held_inert_probe=True,
                         authorizes_execution=False,prelaunch_qualification=False,
                         process_identity=asdict(self.identity))
        self.observe=patch.object(i,"_observe",side_effect=self.observation)
        self.observer=self.observe.start()
        self.addCleanup(self.observe.stop)

    def finish_child(self):
        if self.child.stdin and not self.child.stdin.closed:self.child.stdin.close()
        self.child.wait(timeout=5)

    def close_if_open(self):
        if self.owns_fd:os.close(self.fd)

    def observation(self,unit,project,**kw):
        if kw.get("_retain"):
            self.owns_fd=False
            return self.report,self.fd,self.identity
        self.assertEqual(kw.get("_bound"),(self.fd,self.identity))
        return self.report

    def test_same_live_handle_rechecked_and_closed(self):
        with i.held_identity_session(UNIT,PROJECT) as session:
            result=session.recheck()
            self.assertFalse(result["authorizes_execution"])
            result["authorizes_execution"]=True
            self.assertFalse(session.recheck()["authorizes_execution"])
            i.check_pidfd(self.child.pid,self.fd)
        with self.assertRaises(OSError):os.fstat(self.fd)
        with self.assertRaisesRegex(ValueError,"SESSION_RETIRED"):session.recheck()

    def test_closed_on_exception(self):
        with self.assertRaisesRegex(RuntimeError,"fixture"):
            with i.held_identity_session(UNIT,PROJECT):
                raise RuntimeError("fixture")
        with self.assertRaises(OSError):os.fstat(self.fd)

    def test_failed_recheck_permanently_retires(self):
        with i.held_identity_session(UNIT,PROJECT) as session:
            self.observer.side_effect=ValueError("SESSION_IDENTITY_CHANGED")
            with self.assertRaisesRegex(ValueError,"SESSION_IDENTITY_CHANGED"):session.recheck()
            self.observer.side_effect=self.observation
            with self.assertRaisesRegex(ValueError,"SESSION_RETIRED"):session.recheck()
            i.check_pidfd(self.child.pid,self.fd)

    def test_expired_review_cannot_resume(self):
        with i.held_identity_session(UNIT,PROJECT) as session:
            with patch.object(i.time,"clock_gettime",return_value=session._deadline):
                with self.assertRaisesRegex(ValueError,"SESSION_EXPIRED"):session.recheck()
            with self.assertRaisesRegex(ValueError,"SESSION_RETIRED"):session.recheck()

    def test_exit_requires_exact_handle_and_no_residual(self):
        gone={"LoadState":"not-found","ActiveState":"inactive","ControlGroup":""}
        with i.held_identity_session(UNIT,PROJECT) as session:
            with patch.object(i.owner,"unit_props",return_value=gone),\
                 patch.object(i,"_absent",return_value=True):
                with self.assertRaisesRegex(ValueError,"SESSION_EXIT_UNVERIFIED"):session.confirm_exit()
            self.finish_child()
            with patch.object(i.owner,"unit_props",return_value=gone),\
                 patch.object(i,"_absent",return_value=False):
                with self.assertRaisesRegex(ValueError,"SESSION_EXIT_UNVERIFIED"):session.confirm_exit()
            with patch.object(i.owner,"unit_props",return_value=gone),\
                 patch.object(i,"_absent",return_value=True):
                result=session.confirm_exit()
                self.assertTrue(result["cleanup_verified"])
                self.assertFalse(result["authorizes_execution"])
                with self.assertRaisesRegex(ValueError,"SESSION_RETIRED"):session.confirm_exit()

    def test_unknown_absence_denies(self):
        with patch.object(Path,"lstat",side_effect=PermissionError):
            with self.assertRaises(PermissionError):i._absent(Path("/fixture"))

    def test_exit_invalidates_review(self):
        with i.held_identity_session(UNIT,PROJECT) as session:
            self.finish_child()
            with self.assertRaisesRegex(ValueError,"PROCESS_EXITED"):session.recheck()
            with self.assertRaisesRegex(ValueError,"SESSION_RETIRED"):session.recheck()

    def test_boot_change_denies(self):
        with i.held_identity_session(UNIT,PROJECT) as session:
            with patch.object(i.owner,"boot_id",return_value="changed"):
                with self.assertRaisesRegex(ValueError,"SESSION_EXPIRED"):session.recheck()
                with self.assertRaisesRegex(ValueError,"SESSION_RETIRED"):session.confirm_exit()

    def test_wrong_profile_denies_before_observation(self):
        with self.assertRaisesRegex(ValueError,"HELD_PROBE_SCOPE"):
            with i.held_identity_session(UNIT,SimpleNamespace(parallel=False,regression=True)):
                self.fail("unexpected context")
        self.observer.assert_not_called()


if __name__=="__main__":
    unittest.main()
