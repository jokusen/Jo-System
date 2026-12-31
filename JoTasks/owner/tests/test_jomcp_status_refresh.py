from pathlib import Path
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import jomcp_status_export as e
import jomcp_status_refresh as r


class RefreshTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.root.chmod(0o700)
        # Production explicitly rejects root; use an unprivileged runner.
        if os.getuid()==0:
            self.skipTest("non-root fixture required")

    def snapshot(self,t,**kw):
        return json.dumps(dict(schema=e.SCHEMA,mode="read_only_snapshot",observed_at=t,
            jotasks=dict.fromkeys(e.TASK_STATES,0),jodata=dict.fromkeys(e.DATA_STATES,0),
            active_or_pending_grants=0,services=dict.fromkeys(e.SERVICES,"active"),
            free_mib=100)|kw).encode()

    def test_initial_publish(self):
        v=r.refresh(self.root,lambda:self.snapshot(100),now=100)
        self.assertEqual(v["observed_at"],100)
        self.assertEqual((self.root/"status.json").stat().st_mode&0o777,0o600)

    def test_cache_interval(self):
        r.refresh(self.root,lambda:self.snapshot(100),now=100)
        v=r.refresh(self.root,lambda:self.fail("unexpected refresh"),now=104)
        self.assertEqual(v["observed_at"],100)

    def test_refresh_replaces_inode(self):
        r.refresh(self.root,lambda:self.snapshot(100),now=100)
        inode=(self.root/"status.json").stat().st_ino
        v=r.refresh(self.root,lambda:self.snapshot(105),now=105)
        self.assertEqual(v["observed_at"],105)
        self.assertNotEqual((self.root/"status.json").stat().st_ino,inode)

    def test_stale_collector_rejected(self):
        with self.assertRaises(ValueError):r.refresh(self.root,lambda:self.snapshot(95),now=100)
        self.assertFalse((self.root/"status.json").exists())

    def test_future_and_extra_fields_rejected(self):
        for raw in (self.snapshot(101),self.snapshot(100,secret="canary")):
            with self.assertRaises(ValueError):r.refresh(self.root,lambda:raw,now=100)

    def test_duplicate_rejected(self):
        raw=self.snapshot(100)[:-1]+b',"mode":"read_only_snapshot"}'
        with self.assertRaises(ValueError):r.refresh(self.root,lambda:raw,now=100)

    def test_symlink_not_replaced(self):
        other=self.root/"other"
        other.write_bytes(b"untouched")
        (self.root/"status.json").symlink_to(other)
        with self.assertRaises(OSError):r.refresh(self.root,lambda:self.snapshot(100),now=100)
        self.assertEqual(other.read_bytes(),b"untouched")

    def test_failed_collection_no_return(self):
        r.refresh(self.root,lambda:self.snapshot(100),now=100)
        def fail():raise ValueError("unavailable")
        with self.assertRaises(ValueError):r.refresh(self.root,fail,now=105)

    def test_public_directory_denied(self):
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):r.refresh(self.root,lambda:self.snapshot(100),now=100)

    def test_existing_temporary_file_preserved(self):
        tmp=self.root/".status-next"
        tmp.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):r.refresh(self.root,lambda:self.snapshot(100),now=100)
        self.assertEqual(tmp.read_bytes(),b"existing")

    def test_expired_snapshot_replaced(self):
        r.refresh(self.root,lambda:self.snapshot(100),now=100)
        self.assertEqual(r.refresh(self.root,lambda:self.snapshot(140),now=140)["observed_at"],140)
