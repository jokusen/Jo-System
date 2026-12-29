"""Real flock contention on disposable files; no production queue or dispatch."""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from JoTasks import resource_tick_lock as w

@unittest.skipUnless(w.fcntl is not None and sys.platform.startswith("linux"),"Linux flock fixture")
class LockTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve()
        self.lock=self.root/"dauerbetrieb.lock"
        self.lock.touch(mode=0o600)
        self.db=self.root/"aufgaben.sqlite3"
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("CREATE TABLE jobs (name text, priority int, due int, state text)")
            c.executemany("INSERT INTO jobs VALUES (?,?,?,?)",[(n,0,int(time.time())+3600,"DONE") for n in w.REQUIRED_PRIORITY])
    def window(self):
        return w.TickWindow(_lock=self.lock,_queue=self.db,_residual=lambda:None)
    def child_try(self):
        code="import fcntl,sys\nwith open(sys.argv[1],'a') as f:\n try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\n except BlockingIOError:sys.exit(9)\n"
        return subprocess.run([sys.executable,"-I","-B","-c",code,str(self.lock)],timeout=3).returncode
    def test_real_process_contention_and_release(self):
        with self.window() as a:
            self.assertIsNone(a.acquire())
            self.assertTrue(a.ready())
            self.assertEqual(self.child_try(),9)
            with self.window() as b:
                self.assertEqual(b.acquire(),"JODATA_TICK_BUSY")
        self.assertEqual(self.child_try(),0)
    def test_existing_worker_lock_blocks_without_writing(self):
        with self.lock.open("a") as f:
            w.fcntl.flock(f,w.fcntl.LOCK_EX|w.fcntl.LOCK_NB)
            with self.window() as a:self.assertEqual(a.acquire(),"JODATA_TICK_BUSY")
        self.assertEqual(self.lock.read_bytes(),b"")
    def test_due_priority_including_wait_and_running(self):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE jobs SET due=0,state='WAIT_RESOURCES'")
        with self.window() as a:self.assertEqual(a.acquire(),"JODATA_PRIORITY_DUE")
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE jobs SET due=?,state='RUNNING'",(int(time.time())+3600,))
        with self.window() as a:self.assertEqual(a.acquire(),"JODATA_TICK_RUNNING")
        self.assertEqual(self.child_try(),0)
    def test_critical_arrival_after_acquisition_denies(self):
        with self.window() as a:
            self.assertIsNone(a.acquire())
            with closing(sqlite3.connect(self.db)) as c, c:c.execute("UPDATE jobs SET due=0")
            self.assertFalse(a.ready())
    def test_drift_symlink_missing_and_shared_file(self):
        self.lock.unlink()
        with self.window() as a:self.assertEqual(a.acquire(),"JODATA_TICK_UNKNOWN")
        target=self.root/"target";target.touch(mode=0o600);self.lock.symlink_to(target)
        with self.window() as a:self.assertEqual(a.acquire(),"JODATA_TICK_UNKNOWN")
        self.lock.unlink();os.link(target,self.lock)
        with self.window() as a:self.assertEqual(a.acquire(),"JODATA_TICK_UNKNOWN")
        self.lock.unlink();self.lock.touch(mode=0o666);self.lock.chmod(0o666)
        with self.window() as a:self.assertEqual(a.acquire(),"JODATA_TICK_UNKNOWN")
    def test_replaced_identity_not_ready(self):
        with self.window() as a:
            self.assertIsNone(a.acquire())
            self.lock.rename(self.root/"old");self.lock.touch(mode=0o600)
            self.assertFalse(a.ready())
    def test_missing_priority_and_queue_unknown(self):
        with closing(sqlite3.connect(self.db)) as c, c:c.execute("DELETE FROM jobs")
        with self.window() as a:self.assertEqual(a.acquire(),"JODATA_TICK_UNKNOWN")
        self.db.unlink()
        with self.window() as a:self.assertEqual(a.acquire(),"JODATA_TICK_UNKNOWN")
    def test_exception_releases_window(self):
        with self.assertRaises(RuntimeError):
            with self.window() as a:
                self.assertIsNone(a.acquire())
                raise RuntimeError("fixture")
        self.assertEqual(self.child_try(),0)
