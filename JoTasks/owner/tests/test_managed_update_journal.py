"""Real file durability and process-death tests, private scratch only."""
import os
import unittest
from unittest.mock import patch

import managed_update_journal as j
import test_managed_update_policy as fixture
from project_signed_review import encode

class JournalTests(unittest.TestCase):
    def setUp(self):
        f=fixture.PolicyTests("test_exact_signed_policy_retired_without_authority")
        f.setUp();self.addCleanup(f.doCleanups);self.f=f
        self.root=f.root/"audit";self.root.mkdir(mode=0o700)
        self.initial=(0,j.ZERO);self.raw=f.records()
        self.uid=os.getuid()

    def directory(self):
        return j._directory(self.root,self.uid,parent_boundary=self.f.root)

    def retire(self,anchor=None,raw=None,**kw):
        raw=self.raw if raw is None else raw
        with self.directory() as fd:
            return j._retire(fd,self.uid,self.initial if anchor is None else anchor,
                *raw,self.f.public,**(dict(current=lambda:(raw[0],raw[1],self.f.boot,self.f.pred),
                    clock=lambda:(1020,5020),boot=self.f.boot,predecessor=self.f.pred)|kw))

    def test_retirement_reopened_and_replay_denied(self):
        r=self.retire();self.assertFalse(r["install_authorized"])
        anchor=r["new_anchor"]
        with self.directory() as fd:
            self.assertEqual(len(j._scan(fd,self.uid,anchor)),1)
        with self.assertRaisesRegex(ValueError,"AUDIT_REPLAY"):self.retire(anchor)
        with self.assertRaisesRegex(ValueError,"AUDIT_ANCHOR_MISMATCH"):self.retire()

    def test_whole_directory_restore_detected_by_independent_anchor(self):
        anchor=self.retire()["new_anchor"]
        (self.root/"00000001.json").unlink()
        with self.assertRaisesRegex(ValueError,"AUDIT_ANCHOR_MISMATCH"):self.retire(anchor)

    def test_corruption_and_partial_record_never_repaired(self):
        (self.root/"00000001.json").write_bytes(b"partial")
        (self.root/"00000001.json").chmod(0o400)
        with self.assertRaises(ValueError):self.retire()
        self.assertEqual((self.root/"00000001.json").read_bytes(),b"partial")

    def test_symlink_hardlink_and_unsafe_directory_denied(self):
        outside=self.f.root/"outside";outside.write_bytes(b"outside")
        p=self.root/"00000001.json";p.symlink_to(outside)
        with self.assertRaises((ValueError,OSError)):self.retire()
        p.unlink();os.link(outside,p);p.chmod(0o400)
        with self.assertRaises(ValueError):self.retire()
        p.unlink();self.root.chmod(0o777)
        with self.assertRaises(ValueError):self.retire()

    def test_policy_revocation_or_expiry_before_write(self):
        raw=self.raw
        with self.assertRaisesRegex(ValueError,"CURRENT_BINDING_CHANGED"):
            self.retire(current=lambda:(encode(self.f.policy|{"revoked":True}),raw[1],
                                        self.f.boot,self.f.pred))
        clocks=iter([(1099,5099),(1100,5100)])
        with self.assertRaises(ValueError):self.retire(clock=lambda:next(clocks))
        self.assertEqual(list(self.root.iterdir()),[])

    def test_fsync_failure_leaves_evidence_and_blocks_old_anchor(self):
        with patch.object(j.os,"fsync",side_effect=OSError("synthetic disk error")):
            with self.assertRaises(OSError):self.retire()
        self.assertTrue((self.root/"00000001.json").exists())
        with self.assertRaises(ValueError):self.retire()

    def test_real_process_exit_after_durable_append_before_anchor_publish(self):
        pid=os.fork()
        if pid==0:
            try:
                self.retire()
            except BaseException:os._exit(2)
            os._exit(0)
        _,status=os.waitpid(pid,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),0)
        with self.assertRaisesRegex(ValueError,"AUDIT_ANCHOR_MISMATCH"):self.retire()
        self.assertEqual(len(list(self.root.iterdir())),1)

    def test_exclusive_lock_refuses_second_open(self):
        with self.directory():
            with self.assertRaises(BlockingIOError):
                with self.directory():self.fail("locked")

    def test_generation_and_budget_persist(self):
        anchor=self.retire()["new_anchor"]
        self.f.policy["generation"]=2
        self.f.evidence.update(target_head="e"*40,package_content_sha256="4"*64)
        anchor=self.retire(anchor,self.f.records(nonce="5"*64))["new_anchor"]
        self.f.evidence.update(target_head="f"*40,package_content_sha256="6"*64)
        with self.assertRaisesRegex(ValueError,"POLICY_BUDGET"):
            self.retire(anchor,self.f.records(nonce="7"*64))
        self.assertEqual(len(list(self.root.iterdir())),2)
