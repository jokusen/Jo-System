"""Actual owner path with disposable queue and mocked launch; no host work."""
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
import project_development as d
import jotasks
import resource_tick_lock as w
import test_project_scoped_schedule as fixture

@unittest.skipUnless(w.fcntl is not None,"flock fixture")
class OwnerCoordinationTests(unittest.TestCase):
    def setUp(self):
        self.assertIs(jotasks.project_development,d)
        self.assertIs(d.tick_lock,w)
        self.f=fixture.ScopedScheduleTests("test_default_no_evidence_no_activation_no_job")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.owner=self.f.owner
        self.f.f.activate()
        self.job=self.owner.schedule_tick()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        self.lock=root/"dauerbetrieb.lock";self.lock.touch(mode=0o600)
        self.queue=root/"queue.db"
        with closing(sqlite3.connect(self.queue)) as c, c:
            c.execute("CREATE TABLE jobs(name text,priority int,due int,state text)")
            c.executemany("INSERT INTO jobs VALUES (?,?,?,?)",[(n,0,int(time.time())+3600,"DONE") for n in w.REQUIRED_PRIORITY])
        self.window=w.TickWindow(_lock=self.lock,_queue=self.queue,_residual=lambda:None)
    def result(self):
        with jotasks.db() as c:return tuple(c.execute("select status,attempts from jobs where id=?",(self.job,)).fetchone())
    def test_busy_before_claim_does_not_consume_attempt(self):
        with self.lock.open("a") as lock:
            w.fcntl.flock(lock,w.fcntl.LOCK_EX|w.fcntl.LOCK_NB)
            with patch.object(d.tick_lock,"TickWindow",return_value=self.window),patch.object(d,"cgroup_command") as launch:
                self.owner.run(self.job)
                launch.assert_not_called()
        self.assertEqual(self.result(),("queued",0))
        with jotasks.db() as c:
            self.assertIsNone(c.execute("SELECT unit FROM project_development_jobs WHERE job_id=?",(self.job,)).fetchone()[0])
            self.assertEqual(c.execute("SELECT outcome FROM project_development_audit WHERE event='resource_defer' AND job_id=?",(self.job,)).fetchone()[0],"JODATA_TICK_BUSY")
    def test_held_through_watch_and_cleanup(self):
        class Result:returncode=0
        def held(*args,**kwargs):
            self.assertTrue(self.window.ready())
            with self.lock.open("a") as competing:
                with self.assertRaises(BlockingIOError):w.fcntl.flock(competing,w.fcntl.LOCK_EX|w.fcntl.LOCK_NB)
            return Result()
        with patch.object(d.tick_lock,"TickWindow",return_value=self.window),patch.object(d,"sandbox_argv",return_value=["fixed"]),patch.object(d,"cgroup_command",side_effect=held) as launch,patch.object(self.owner,"watch",side_effect=held) as watch,patch.object(d,"stop_unit",side_effect=held) as stop:
            self.owner.run(self.job)
            launch.assert_called_once();watch.assert_called_once();stop.assert_called_once()
        self.assertFalse(self.window.valid())
        self.assertEqual(self.result(),("running",1))
        self.assertEqual(self.owner.active,{})

    def test_short_busy_retry_skips_expensive_source_recheck(self):
        with self.lock.open("a") as lock:
            w.fcntl.flock(lock,w.fcntl.LOCK_EX|w.fcntl.LOCK_NB)
            with patch.object(d.tick_lock,"TickWindow",return_value=self.window):
                self.owner.run(self.job)
                with jotasks.db() as c:
                    due=c.execute("SELECT due FROM jobs WHERE id=?",(self.job,)).fetchone()[0]
                    self.assertLessEqual(due-time.time(),5)
                    c.execute("UPDATE jobs SET due=0 WHERE id=?",(self.job,))
                with patch.object(self.owner,"fixed_test_allowed",side_effect=AssertionError("expensive recheck")):
                    self.owner.run(self.job)
        self.assertEqual(self.result(),("queued",0))
        with jotasks.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM project_development_audit WHERE event='resource_defer' AND job_id=?",(self.job,)).fetchone()[0],1)

    def test_busy_retry_retains_full_resource_delay(self):
        with self.lock.open("a") as lock:
            w.fcntl.flock(lock,w.fcntl.LOCK_EX|w.fcntl.LOCK_NB)
            with patch.object(d.tick_lock,"TickWindow",return_value=self.window):
                self.owner.run(self.job)
                with jotasks.db() as c:c.execute("UPDATE jobs SET due=0 WHERE id=?",(self.job,))
                with patch.object(d.resource_gate,"reasons",return_value=("IO_PRESSURE",)):
                    self.owner.run(self.job)
        with jotasks.db() as c:
            due=c.execute("SELECT due FROM jobs WHERE id=?",(self.job,)).fetchone()[0]
            self.assertGreater(due-time.time(),55)
        self.assertEqual(self.result(),("queued",0))

    def test_free_window_revalidates_authority(self):
        with self.lock.open("a") as lock:
            w.fcntl.flock(lock,w.fcntl.LOCK_EX|w.fcntl.LOCK_NB)
            with patch.object(d.tick_lock,"TickWindow",return_value=self.window):
                self.owner.run(self.job)
        with jotasks.db() as c:c.execute("UPDATE jobs SET due=0 WHERE id=?",(self.job,))
        with patch.object(d.tick_lock,"TickWindow",return_value=self.window),patch.object(self.owner,"fixed_test_allowed",return_value=False) as check,patch.object(d,"cgroup_command") as launch:
            self.owner.run(self.job)
            check.assert_called_once();launch.assert_not_called()
        self.assertEqual(self.result(),("cancelled",0))
        self.assertFalse(self.window.valid())
