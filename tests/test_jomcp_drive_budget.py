# SPDX-License-Identifier: EUPL-1.2
"""Pure scheduling and mock transport calls; no host or Drive changes."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from JoMCP import drive_budget as b
from JoMCP import drive_status as s

class Clock:
    def __init__(self):self.now=100
    def __call__(self):return self.now

class BudgetTests(unittest.TestCase):
    def plan(self,**kw):
        return b.plan(**(dict(elapsed=1,priority_in=100,primary_idle=True,
                   receipt_due=True,gates_clear=True)|kw))

    def test_idle_uses_at_most_twenty(self):
        self.assertEqual(self.plan(),b.Plan("CANDIDATE",20))
    def test_busy_primary_never_admitted(self):
        self.assertEqual(self.plan(primary_idle=False).reason,"PRIMARY_FIRST")
    def test_not_due(self):
        self.assertEqual(self.plan(receipt_due=False).reason,"NOT_DUE")
    def test_resource_denial(self):
        self.assertEqual(self.plan(gates_clear=False).reason,"GATE_WAIT")
    def test_unknown_inputs(self):
        for kw in (dict(elapsed=-1),dict(priority_in=float("nan")),dict(primary_idle=1)):
            self.assertEqual(self.plan(**kw).reason,"UNKNOWN")
    def test_service_margin(self):
        self.assertEqual(self.plan(elapsed=94),b.Plan("CANDIDATE",10))
        self.assertEqual(self.plan(elapsed=97).reason,"BUDGET_WAIT")
    def test_priority_margin(self):
        self.assertEqual(self.plan(priority_in=19),b.Plan("CANDIDATE",9))
        self.assertEqual(self.plan(priority_in=17).reason,"BUDGET_WAIT")
    def test_all_stages_share_deadline(self):
        c=Clock();d=b.Deadline(20,c)
        self.assertEqual(d.timeout(12),12)
        c.now+=11
        self.assertEqual(d.before_write(),1)
        c.now+=1
        with self.assertRaises(TimeoutError):d.before_write()
        c.now+=8
        with self.assertRaises(TimeoutError):d.timeout(12)
    def test_monotonic_rollback_denied(self):
        c=Clock();d=b.Deadline(20,c);c.now-=1
        with self.assertRaises(ValueError):d.timeout(12)
    def test_invalid_budget(self):
        for value in (0,21,True,float("inf")):
            with self.assertRaises(ValueError):b.Deadline(value)
    def test_no_write_when_verification_budget_missing(self):
        c=Clock();d=b.Deadline(20,c);c.now+=13
        t=object.__new__(s.Rclone);t.deadline=d
        with patch.object(s.subprocess,"run") as proc:
            with self.assertRaises(TimeoutError):t.write(b"fixture")
        proc.assert_not_called()
    def test_transport_timeout_shrinks(self):
        c=Clock();d=b.Deadline(20,c)
        t=object.__new__(s.Rclone);t.deadline=d;t.binary=Path("/fixture");t.flags=[]
        with patch.object(s.subprocess,"run",return_value=SimpleNamespace(returncode=0,stdout=b"{}")) as proc:
            t._run("fixture")
            self.assertEqual(proc.call_args.kwargs["timeout"],12)
            c.now+=15
            t._run("fixture")
            self.assertEqual(proc.call_args.kwargs["timeout"],5)
            c.now+=5
            with self.assertRaises(TimeoutError):t._run("fixture")
            self.assertEqual(proc.call_count,2)
    def test_budgeted_write_rechecks_before_subprocess(self):
        c=Clock();d=b.Deadline(20,c)
        t=object.__new__(s.Rclone);t.deadline=d;t.binary=Path("/fixture");t.flags=[]
        with tempfile.TemporaryDirectory() as root:
            t.directory=Path(root)
            with patch.object(s.os,"fsync",side_effect=lambda fd:setattr(c,"now",113)),patch.object(s.subprocess,"run") as proc:
                with self.assertRaises(TimeoutError):t.write(b"fixture")
            proc.assert_not_called()
    def test_simulated_ticks_never_add_to_busy(self):
        # 60 logical ticks; every other tick has primary work.
        admitted=0
        for n in range(60):
            p=self.plan(elapsed=n%15,primary_idle=n%2==0,
                        receipt_due=n%10==0,priority_in=50)
            if p.reason=="CANDIDATE":
                admitted+=1
                self.assertLessEqual(n%15+p.seconds+b.TICK_RESERVE,b.TICK_LIMIT)
            else:self.assertEqual(p.seconds,0)
        self.assertEqual(admitted,6)

    def test_fresh_stage_does_not_overwrite_crash_residue(self):
        t=object.__new__(s.Rclone);t.deadline=None;t.binary=Path("/fixture");t.flags=[]
        with tempfile.TemporaryDirectory() as root:
            t.directory=Path(root)
            residue=t.directory/"upload.json"
            residue.write_bytes(b"old")
            paths=[]
            def run(args,**kwargs):
                path=Path(args[2])
                paths.append(path)
                self.assertEqual(path.read_bytes(),b"fixture")
                self.assertEqual(path.stat().st_mode&0o777,0o600)
                return SimpleNamespace(returncode=0,stdout=b"")
            with patch.object(s.subprocess,"run",side_effect=run):
                t.write(b"fixture")
                t.write(b"fixture")
            self.assertEqual(residue.read_bytes(),b"old")
            self.assertNotEqual(paths[0],paths[1])
            self.assertTrue(all(not p.exists() for p in paths))
