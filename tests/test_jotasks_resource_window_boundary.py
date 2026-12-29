import inspect
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from JoTasks import resource_tick_lock as w
from JoTasks import resource_workload_guard as g

@unittest.skipUnless(w.fcntl is not None and sys.platform.startswith("linux"), "Linux flock")
class ResourceWindowBoundary(unittest.TestCase):
    def test_explicit_lock_and_queue_are_required(self):
        parameters=inspect.signature(w.TickWindow).parameters
        self.assertEqual(parameters["_lock"].default,inspect.Parameter.empty)
        self.assertEqual(parameters["_queue"].default,inspect.Parameter.empty)

    def test_missing_residual_observation_never_opens_window(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            lock=root/"lock";lock.touch(mode=0o600)
            db=root/"queue.db"
            with closing(sqlite3.connect(db)) as c,c:
                c.execute("CREATE TABLE jobs (name text, priority int, due int, state text)")
                c.executemany("INSERT INTO jobs VALUES (?,?,?,?)",[(n,0,int(time.time())+3600,"DONE") for n in w.REQUIRED_PRIORITY])
            with patch.object(g,'reason',side_effect=AssertionError('unexpected host inspection')):
                with w.TickWindow(_lock=lock,_queue=db) as window:
                    self.assertEqual(window.acquire(),g.UNKNOWN)
                    self.assertFalse(window.valid())
            self.assertEqual(lock.read_bytes(),b"")

    def test_invalid_residual_is_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            lock=root/"lock";lock.touch(mode=0o600)
            db=root/"queue.db"
            with closing(sqlite3.connect(db)) as c,c:
                c.execute("CREATE TABLE jobs (name text, priority int, due int, state text)")
                c.executemany("INSERT INTO jobs VALUES (?,?,?,?)",[(n,0,int(time.time())+3600,"DONE") for n in w.REQUIRED_PRIORITY])
            with w.TickWindow(_lock=lock,_queue=db,_residual=lambda:False) as window:
                self.assertEqual(window.acquire(),g.UNKNOWN)
                self.assertFalse(window.valid())

    def test_new_residual_workload_invalidates_ready(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            lock=root/"lock";lock.touch(mode=0o600)
            db=root/"queue.db"
            with closing(sqlite3.connect(db)) as c,c:
                c.execute("CREATE TABLE jobs (name text, priority int, due int, state text)")
                c.executemany("INSERT INTO jobs VALUES (?,?,?,?)",[(n,0,int(time.time())+3600,"DONE") for n in w.REQUIRED_PRIORITY])
            statuses=[None]
            with w.TickWindow(_lock=lock,_queue=db,_residual=lambda:statuses[-1]) as window:
                self.assertIsNone(window.acquire())
                self.assertTrue(window.ready())
                statuses.append(g.BUSY)
                self.assertFalse(window.ready())

class WorkloadBoundary(unittest.TestCase):
    def test_command_is_observation_only(self):
        with patch.object(g.subprocess, "check_output") as run:
            with self.assertRaises(ValueError):
                g.command("stop","example.service")
            run.assert_not_called()
