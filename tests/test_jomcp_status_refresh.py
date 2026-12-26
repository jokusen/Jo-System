try:
    import fcntl
except ImportError:
    fcntl=None
import json
import os
from pathlib import Path
import tempfile
import unittest
from JoMCP.status_snapshot import TASK_STATES, DATA_STATES

T=1577880000
def snapshot(t=T,free=42):
    return dict(schema="jomcp-status-v1",mode="read_only_snapshot",observed_at=t,
        jotasks=dict.fromkeys(TASK_STATES,0),jodata=dict.fromkeys(DATA_STATES,0),
        active_or_pending_grants=0,services=dict(jotasks="active",jocontrol="active",health="failed",jodata_timer="active"),
        free_mib=free)

def raw(t=T,free=42):
    return json.dumps(snapshot(t,free),sort_keys=True,separators=(",",":")).encode()

@unittest.skipIf(fcntl is None or os.getuid()==0,"unprivileged POSIX test")
class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory=Path(self.temp.name)
        self.path=self.directory/"status.json"
    def refresh(self,candidate,now=T):
        from JoMCP.status_refresh import refresh
        return refresh(self.directory,candidate,clock=lambda:now)
    def test_create_canonical_status_then_update(self):
        result=self.refresh(json.dumps(snapshot()).encode())
        self.assertEqual(result,"UPDATED")
        self.assertEqual(self.path.read_bytes(),raw())
        self.assertEqual(self.path.stat().st_mode&0o777,0o600)
        self.assertEqual(self.refresh(raw(T+5,43),T+5),"UPDATED")
        self.assertEqual(self.path.read_bytes(),raw(T+5,43))
        self.assertEqual(list(self.directory.iterdir()),[self.path])
    def test_recent_status_not_rewritten_and_conflict_rejected(self):
        self.refresh(raw())
        inode=self.path.stat().st_ino
        self.assertEqual(self.refresh(raw(T+1,43),T+1),"NOT_DUE")
        self.assertEqual(self.path.stat().st_ino,inode)
        self.assertEqual(self.path.read_bytes(),raw())
        with self.assertRaises(ValueError): self.refresh(raw(T,100),T+1)
        with self.assertRaises(ValueError): self.refresh(b"bad",T+1)
    def test_expired_candidate_and_clock_rollback_never_replace(self):
        self.refresh(raw())
        for new,now in [(raw(T+1),T+6),(raw(T-1),T-1),(raw(T+20),T+19)]:
            with self.subTest(now=now),self.assertRaises(ValueError):self.refresh(new,now)
            self.assertEqual(self.path.read_bytes(),raw())
    def test_old_valid_status_can_be_replaced_after_long_gap(self):
        self.refresh(raw())
        self.assertEqual(self.refresh(raw(T+900),T+900),"UPDATED")
    def test_clock_change_during_cached_path_is_not_success(self):
        from JoMCP.status_refresh import refresh
        self.refresh(raw())
        times=iter([T+1,T-1])
        with self.assertRaises(ValueError):
            refresh(self.directory,raw(T+1),clock=lambda:next(times))
        self.assertEqual(self.path.read_bytes(),raw())

    def test_existing_untrusted_file_is_not_overwritten(self):
        target=self.directory/"other"
        target.write_bytes(b"untouched")
        self.path.symlink_to(target)
        with self.assertRaises((ValueError,OSError)):self.refresh(raw())
        self.assertEqual(target.read_bytes(),b"untouched")
        self.path.unlink()
        self.path.write_bytes(b"bad");self.path.chmod(0o600)
        with self.assertRaises(ValueError):self.refresh(raw())
        self.assertEqual(self.path.read_bytes(),b"bad")
    def test_concurrent_writer_and_inert_temporary_file(self):
        fd=os.open(self.directory,os.O_RDONLY|os.O_DIRECTORY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises((ValueError,OSError)):self.refresh(raw())
            self.assertFalse(self.path.exists())
        finally:os.close(fd)
        leftover=self.directory/".status-next-abandoned"
        leftover.write_bytes(b"old")
        self.assertEqual(self.refresh(raw()),"UPDATED")
        self.assertEqual(leftover.read_bytes(),b"old")
    def test_directory_permissions(self):
        self.directory.chmod(0o755)
        with self.assertRaises(ValueError):self.refresh(raw())
        self.assertFalse(self.path.exists())

if __name__=="__main__":unittest.main()
