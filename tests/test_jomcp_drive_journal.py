# SPDX-License-Identifier: EUPL-1.2
"""No real network, Drive account, scheduler or production state."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_jomcp_drive_status import Fake,FID,sample
from JoMCP import drive_journal as j
from JoMCP import drive_status as d


@unittest.skipUnless(j.fcntl is not None and os.getuid()!=0,"unprivileged Linux fixture")
class ReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.root.chmod(0o700)
        self.transport=Fake(sample(100))
        self.now=400
        self.calls=0

    def initialize(self):
        j.initialize(self.root,FID,self.transport.raw,lambda:self.now)

    def state(self):
        with j._directory(self.root) as (fd,check):
            return j._load(fd,FID)

    def collect(self):
        self.calls+=1
        return sample(self.now)

    def run_once(self):
        return j.run(self.root,FID,self.transport,self.collect,lambda:self.now)

    def test_missing_receipt_never_bootstraps(self):
        with self.assertRaises(FileNotFoundError):self.run_once()
        self.assertEqual(self.transport.writes,0)

    def test_initialize_no_overwrite(self):
        self.initialize()
        with self.assertRaises(ValueError):self.initialize()
        self.assertEqual(self.state()["known_sha"],j.digest(sample(100)))

    def test_attempt_durable_before_write_and_accept(self):
        self.initialize()
        write=self.transport.write
        def verify(raw):
            import json
            pending=json.loads((self.root/j.NAME).read_bytes())
            self.assertEqual(pending["phase"],"pending")
            self.assertEqual(pending["pending_sha"],j.digest(raw))
            write(raw)
        self.transport.write=verify
        self.assertEqual(self.run_once(),"UPDATED")
        self.assertEqual(self.state()["phase"],"ready")
        self.assertEqual(self.state()["known_sha"],j.digest(sample(400)))
        self.assertEqual(self.state()["next_at"],700)
        self.assertEqual(self.run_once(),"WAIT")
        self.assertEqual(self.transport.writes,1)

    def test_ambiguous_success_reconcile_without_replay(self):
        self.initialize()
        def uncertain(raw):
            self.transport.raw=raw;self.transport.writes+=1
            raise TimeoutError()
        self.transport.write=uncertain
        self.assertEqual(self.run_once(),"UNCERTAIN")
        self.assertEqual(self.state()["phase"],"pending")
        self.now=700
        self.assertEqual(self.run_once(),"RECONCILED")
        self.assertEqual(self.calls,1)
        self.assertEqual(self.transport.writes,1)

    def test_old_remote_is_not_replay_permission(self):
        self.initialize()
        def uncertain(raw):
            self.transport.writes+=1
            raise TimeoutError()
        self.transport.write=uncertain
        self.assertEqual(self.run_once(),"UNCERTAIN")
        self.now=700
        self.assertEqual(self.run_once(),"REVIEW_REQUIRED")
        self.now=1000
        self.assertEqual(self.run_once(),"REVIEW_REQUIRED")
        self.assertEqual(self.calls,1)
        self.assertEqual(self.transport.writes,1)
        self.assertEqual(self.state()["phase"],"pending")

    def test_crash_after_upload_preserves_pending(self):
        self.initialize()
        def crash(raw):
            self.transport.raw=raw;self.transport.writes+=1
            raise KeyboardInterrupt()
        self.transport.write=crash
        with self.assertRaises(KeyboardInterrupt):self.run_once()
        self.assertEqual(self.state()["phase"],"pending")
        self.now=700
        self.assertEqual(self.run_once(),"RECONCILED")
        self.assertEqual(self.transport.writes,1)

    def test_changed_baseline_denies_before_collection(self):
        self.initialize()
        self.transport.raw=sample(399)
        self.assertEqual(self.run_once(),"DEFERRED")
        self.assertEqual(self.calls,0)
        self.assertEqual(self.transport.writes,0)

    def test_prewrite_error_backoff(self):
        self.initialize()
        self.transport.permission.append(dict(type="anyone",role="reader"))
        self.assertEqual(self.run_once(),"DEFERRED")
        self.assertEqual(self.state()["next_at"],700)
        self.now=700
        self.assertEqual(self.run_once(),"DEFERRED")
        self.assertEqual(self.state()["next_at"],1300)
        self.assertEqual(self.transport.writes,0)

    def test_corrupt_receipt_denies(self):
        self.initialize()
        (self.root/j.NAME).write_bytes(b"{}")
        with self.assertRaises(ValueError):self.run_once()
        self.assertEqual(self.transport.writes,0)

    def test_wrong_file_id_denies(self):
        self.initialize()
        with self.assertRaises(ValueError):
            j.run(self.root,"OtherFixtureId",self.transport,self.collect,lambda:self.now)
        self.assertEqual(self.transport.writes,0)

    def test_clock_rollback_denies(self):
        self.initialize()
        self.now=399
        with self.assertRaisesRegex(ValueError,"CLOCK_ROLLBACK"):self.run_once()
        self.assertEqual(self.transport.writes,0)

    def test_concurrent_writer_denied(self):
        self.initialize()
        with j._directory(self.root):
            with self.assertRaises(BlockingIOError):self.run_once()
        self.assertEqual(self.transport.writes,0)

    def test_receipt_write_failure_denies_transport_write(self):
        self.initialize()
        with patch.object(j,"_save",side_effect=OSError("fixture disk")):
            with self.assertRaises(OSError):self.run_once()
        self.assertEqual(self.transport.writes,0)

    def test_pending_third_digest_never_writes(self):
        self.initialize()
        def uncertain(raw):raise TimeoutError()
        self.transport.write=uncertain
        self.assertEqual(self.run_once(),"UNCERTAIN")
        self.transport.raw=sample(650)
        self.now=700
        self.assertEqual(self.run_once(),"REVIEW_REQUIRED")
        self.assertEqual(self.calls,1)
        self.assertEqual(self.transport.writes,0)

    def test_symlink_receipt_denied(self):
        self.initialize()
        (self.root/j.NAME).rename(self.root/"original")
        (self.root/j.NAME).symlink_to(self.root/"original")
        with self.assertRaises(OSError):self.run_once()
        self.assertEqual(self.transport.writes,0)

    def test_subprocess_timeout_is_uncertain(self):
        self.initialize()
        def timeout(raw):
            self.transport.raw=raw;self.transport.writes+=1
            raise subprocess.TimeoutExpired("fixture",1)
        self.transport.write=timeout
        self.assertEqual(self.run_once(),"UNCERTAIN")
        self.assertEqual(self.state()["phase"],"pending")
        self.now=700
        self.assertEqual(self.run_once(),"RECONCILED")
        self.assertEqual(self.transport.writes,1)

    def test_process_exit_after_durable_attempt(self):
        self.initialize()
        # Only a synthetic child with a private temporary directory; no network.
        child=os.fork()
        if child==0:
            def crash(raw):os._exit(73)
            self.transport.write=crash
            try:self.run_once()
            except BaseException:os._exit(74)
            os._exit(75)
        _,status=os.waitpid(child,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),73)
        self.assertEqual(self.state()["phase"],"pending")
        self.now=700
        self.assertEqual(self.run_once(),"REVIEW_REQUIRED")
        self.assertEqual(self.transport.writes,0)
        self.assertEqual(self.calls,0)

    def test_candidate_expires_during_receipt(self):
        self.initialize()
        save=j._save
        def delayed(*args):
            save(*args)
            if args[3]["phase"]=="pending":self.now+=30
        with patch.object(j,"_save",side_effect=delayed):
            self.assertEqual(self.run_once(),"UNCERTAIN")
        self.assertEqual(self.state()["phase"],"pending")
        self.assertEqual(self.transport.writes,0)
