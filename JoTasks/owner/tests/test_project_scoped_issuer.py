"""Private publication fixtures only. No real /run writer or root receipt."""
from dataclasses import replace
import fcntl
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import project_scoped_issuer as i
import project_scoped_evidence as e
import project_scoped_review as s
import project_host_review as h
import project_regression as r
import host_observation as obs
from project_schedule import Schedule

BOOT="01234567-0123-4567-89ab-0123456789ab"
NOW=1000000
MONO=7200
POLICY="a"*64

class IssuerTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.dir=self.root/e.DIRECTORY
        self.dir.mkdir(mode=0o700)
        self.path=self.dir/e.FILENAME
        self.scope=i.ApprovedScope(Schedule("alpha",3,POLICY,NOW-100,7),BOOT,e.PROFILE,True,NOW+3600)
        self.review=h.Review(BOOT,NOW-2,7200,True,True,
            tuple(h.Health(role,NOW-60,True) for role in sorted(h.SMART_ROLES)),
            True,0,False,obs.observation(ram=8192,free=40000,memory=0,io=0,
                                        swap=100,archive="archive_work_pending"))
        self.isolation=s.Isolation(BOOT,NOW-1,POLICY,r.SOURCE_DIGEST,s.PROFILE,
            True,True,True,True,True,True,True,True,True)
    def cycle(self,collect=None,clock=lambda:NOW,boot=lambda:BOOT,mono=lambda:MONO):
        return i._cycle(self.root,os.getuid(),collect or
            (lambda:(self.scope,self.review,self.isolation)),clock,boot,mono)
    def read(self,now=NOW):
        return e._read_from(self.root,os.getuid(),now,BOOT,"alpha",3,POLICY,MONO+(now-NOW))
    def test_exact_issue_and_reader(self):
        self.assertEqual(self.cycle(),())
        self.assertEqual(self.read(),NOW-2)
        v=json.loads(self.path.read_text())
        self.assertEqual(v["expires_at"],NOW+30)
        self.assertEqual(self.path.stat().st_nlink,1)
        self.assertEqual(self.path.stat().st_mode&0o777,0o444)
        self.assertNotIn("host_verified_stable",v)
        self.assertNotIn("rescue_state",v)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()),[i.LOCK,e.FILENAME])
        self.assertEqual(self.read(NOW+29),NOW-2)
        with self.assertRaises(ValueError):self.read(NOW+30)
    def test_stale_review_cannot_extend_measurement(self):
        self.review=replace(self.review,checked_at=NOW-59)
        self.assertEqual(self.cycle(),())
        self.assertEqual(json.loads(self.path.read_text())["expires_at"],NOW+1)
        self.review=replace(self.review,checked_at=NOW-60)
        self.assertIn("MEASUREMENT_EXPIRED",self.cycle())
        self.assertFalse(self.path.exists())
    def test_approval_scope_and_expiry(self):
        for v in (replace(self.scope,approved=False),replace(self.scope,approved=1),
                  replace(self.scope,boot="other"),replace(self.scope,profile="other"),
                  replace(self.scope,approval_expires=NOW),
                  replace(self.scope,approval_expires=NOW+8*86400)):
            raw,reasons=i.candidate(v,self.review,self.isolation,NOW,BOOT,MONO)
            self.assertIsNone(raw);self.assertTrue(reasons)
        self.scope=replace(self.scope,approval_expires=NOW+3)
        self.assertEqual(self.cycle(),())
        self.assertEqual(json.loads(self.path.read_text())["expires_at"],NOW+3)
    def test_denial_revokes_old_receipt(self):
        self.assertEqual(self.cycle(),())
        self.review=replace(self.review,kernel_window_complete=False)
        self.assertIn("KERNEL_EVIDENCE_UNCLEAR",self.cycle())
        self.assertFalse(self.path.exists())
    def test_unqualified_isolation_never_issues(self):
        self.isolation=replace(self.isolation,independent_verified=False)
        self.assertIn("ISOLATION_UNVERIFIED",self.cycle())
        self.assertFalse(self.path.exists())
    def test_collect_exception_revokes_before_collect(self):
        self.cycle()
        def fail():
            self.assertFalse(self.path.exists())
            raise RuntimeError("collector failure")
        with self.assertRaises(RuntimeError):self.cycle(collect=fail)
        self.assertFalse(self.path.exists())
    def test_boot_change_and_expired_during_publication(self):
        boots=iter((BOOT,"other"))
        self.assertEqual(self.cycle(boot=lambda:next(boots)),("BOOT_CHANGED",))
        self.assertFalse(self.path.exists())
        ticks=iter((NOW,NOW,NOW+31))
        mono=iter((MONO,MONO,MONO+31))
        with self.assertRaises(ValueError):self.cycle(clock=lambda:next(ticks),mono=lambda:next(mono))
        self.assertFalse(self.path.exists())
        self.assertEqual([p.name for p in self.dir.iterdir()],[i.LOCK])
    def test_readback_failure_revokes(self):
        with patch.object(e,"_read_from",side_effect=ValueError("synthetic readback")):
            with self.assertRaises(ValueError):self.cycle()
        self.assertFalse(self.path.exists())
    def test_lock_contention(self):
        self.cycle()
        with (self.dir/i.LOCK).open("r+") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):self.cycle()
        self.assertEqual(self.read(),NOW-2)
    def test_unexpected_object_not_removed(self):
        target=self.dir/"unrelated"
        target.write_text("unchanged")
        self.path.symlink_to(target)
        with self.assertRaises(ValueError):self.cycle()
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_text(),"unchanged")
    def test_monotonic_jump_during_collection_denies(self):
        ticks=iter((MONO,MONO+5))
        self.assertEqual(self.cycle(mono=lambda:next(ticks)),("CLOCK_CHANGED",))
        self.assertFalse(self.path.exists())
    def test_clock_regression_no_receipt(self):
        ticks=iter((NOW,NOW-1))
        self.assertEqual(self.cycle(clock=lambda:next(ticks)),("CLOCK_CHANGED",))
        self.assertFalse(self.path.exists())
