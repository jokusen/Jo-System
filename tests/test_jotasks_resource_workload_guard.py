"""Read-only observation and fixture process-lifetime tests."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from JoTasks import resource_workload_guard as g
from JoTasks import resource_tick_lock as w

class ParserTests(unittest.TestCase):
    def test_known_unit_and_pending_job(self):
        name="jotasks-project-"+"a"*32+".service"
        self.assertTrue(g.listed_units(name+" loaded active running description"))
        self.assertTrue(g.listed_units("1 "+name+" start waiting",jobs=True))
        self.assertFalse(g.listed_units("1 other.service start running",jobs=True))
        self.assertFalse(g.listed_units(""))
    def test_malformed_and_oversize_unknown(self):
        for raw in ("unknown", "a"*65537, "jotasks-project-bad.service loaded active running"):
            with self.assertRaises(ValueError):g.listed_units(raw)
    def test_missing_db_or_host_unknown(self):
        self.assertEqual(g.reason(Path("/nonexistent/fixture.db")),g.UNKNOWN)
        self.assertEqual(g.reason(),g.UNKNOWN)

@unittest.skipUnless(w.fcntl is not None and sys.platform.startswith("linux"),"Linux fixture")
class CrashTests(unittest.TestCase):
    def test_surviving_worker_blocks_after_owner_death(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            lock=root/"lock";lock.touch(mode=0o600)
            db=root/"queue.db"
            with closing(sqlite3.connect(db)) as c,c:
                c.execute("CREATE TABLE jobs(name text,priority int,due int,state text)")
                c.executemany("INSERT INTO jobs VALUES (?,?,?,?)",[(n,0,int(time.time())+3600,"DONE") for n in w.REQUIRED_PRIORITY])
            holder=subprocess.Popen([sys.executable,"-I","-B","-c",
              "import fcntl,sys,time\nwith open(sys.argv[1],'a') as f:\n fcntl.flock(f,fcntl.LOCK_EX);print('READY',flush=True);time.sleep(30)",str(lock)],stdout=subprocess.PIPE,text=True)
            worker=subprocess.Popen([sys.executable,"-I","-B","-c","import time;time.sleep(30)"])
            try:
                import select
                self.assertTrue(select.select([holder.stdout],[],[],3)[0])
                self.assertEqual(holder.stdout.readline().strip(),"READY")
                with w.TickWindow(_lock=lock,_queue=db,_residual=lambda:None) as a:
                    self.assertEqual(a.acquire(),"JODATA_TICK_BUSY")
                holder.kill();holder.wait(timeout=3)
                self.assertIsNone(worker.poll())
                # Simulated independent observation, not real systemd evidence.
                with w.TickWindow(_lock=lock,_queue=db,_residual=lambda:g.BUSY if worker.poll() is None else None) as a:
                    self.assertEqual(a.acquire(),g.BUSY)
                    self.assertFalse(a.valid())
                worker.terminate();worker.wait(timeout=3)
                with w.TickWindow(_lock=lock,_queue=db,_residual=lambda:g.BUSY if worker.poll() is None else None) as a:
                    self.assertIsNone(a.acquire())
            finally:
                for p in (holder,worker):
                    if p.poll() is None:p.kill()
                    p.wait(timeout=3)
                holder.stdout.close()
