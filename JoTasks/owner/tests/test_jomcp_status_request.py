"""Real private flock/SQLite fixtures and fault injection."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import jomcp_status_export as e
import jomcp_status_request as r
import resource_tick_lock as w


@unittest.skipUnless(w.fcntl is not None and sys.platform.startswith("linux"),"Linux flock")
class RequestTests(unittest.TestCase):
    def setUp(self):
        if os.getuid()==0:self.skipTest("non-root fixture required")
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.lock=self.root/"dauerbetrieb.lock"
        self.lock.touch(mode=0o600)
        self.db=self.root/"aufgaben.sqlite3"
        self.snap=self.root/"snapshot"
        self.snap.mkdir(mode=0o700)
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("CREATE TABLE jobs(name TEXT,priority INTEGER,due INTEGER,state TEXT)")
            db.executemany("INSERT INTO jobs VALUES (?,?,?,?)",
                [(name,0,int(time.time())+3600,"DONE") for name in w.REQUIRED_PRIORITY])
        self.calls=0

    def window(self):
        return w.TickWindow(_lock=self.lock,_queue=self.db,_residual=lambda:None)

    def try_lock(self):
        code="import fcntl,sys\nwith open(sys.argv[1],'rb') as f:\n try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\n except BlockingIOError:sys.exit(9)\n"
        return subprocess.run([sys.executable,"-I","-B","-c",code,str(self.lock)],
                              timeout=3).returncode

    def collect(self):
        self.assertEqual(self.try_lock(),9)
        self.calls+=1
        return json.dumps(dict(schema=e.SCHEMA,mode="read_only_snapshot",
            observed_at=int(time.time()),jotasks=dict.fromkeys(e.TASK_STATES,0),
            jodata=dict.fromkeys(e.DATA_STATES,0),active_or_pending_grants=0,
            services=dict.fromkeys(e.SERVICES,"active"),free_mib=100+self.calls)).encode()

    def request(self,collector=None,gate=lambda:None,clock=time.monotonic):
        return r._request(self.snap,collector or self.collect,self.window,gate,clock)

    def test_release_between_two_requests_including_cache(self):
        first=self.request()
        self.assertEqual(self.try_lock(),0)
        second=self.request()
        self.assertEqual(first,second)
        self.assertEqual(self.calls,1)
        self.assertEqual(self.try_lock(),0)

    def test_second_fresh_request_after_idle(self):
        now=int(time.time())
        with patch.object(time,"time",return_value=now):
            first=self.request()
        self.assertEqual(self.try_lock(),0)
        with patch.object(time,"time",return_value=now+5):
            second=self.request()
        self.assertEqual(second["observed_at"],first["observed_at"]+5)
        self.assertEqual(self.calls,2)
        self.assertEqual(self.try_lock(),0)

    def test_busy_denies_without_collection(self):
        with self.window() as window:
            self.assertIsNone(window.acquire())
            with self.assertRaisesRegex(r.StatusUnavailable,"WINDOW_WAIT"):self.request()
        self.assertEqual(self.calls,0)
        self.assertFalse((self.snap/"status.json").exists())
        self.assertEqual(self.try_lock(),0)

    def test_priority_due_denies_even_cached(self):
        self.request()
        with closing(sqlite3.connect(self.db)) as db,db:db.execute("UPDATE jobs SET due=0")
        with self.assertRaisesRegex(r.StatusUnavailable,"WINDOW_WAIT"):self.request()
        self.assertEqual(self.calls,1)
        self.assertEqual(self.try_lock(),0)

    def test_late_priority_prevents_publication(self):
        def changed():
            raw=self.collect()
            with closing(sqlite3.connect(self.db)) as db,db:db.execute("UPDATE jobs SET due=0")
            return raw
        with self.assertRaisesRegex(r.StatusUnavailable,"WINDOW_CHANGED"):self.request(changed)
        self.assertFalse((self.snap/"status.json").exists())
        self.assertEqual(self.try_lock(),0)

    def test_collector_exception_releases(self):
        def fail():raise ValueError("fixture")
        with self.assertRaisesRegex(ValueError,"fixture"):self.request(fail)
        self.assertEqual(self.try_lock(),0)

    def test_gate_error_releases_without_collection(self):
        calls=iter([None,r.StatusUnavailable("gate")])
        def gate():
            result=next(calls)
            if result:raise result
        with self.assertRaisesRegex(r.StatusUnavailable,"gate"):self.request(gate=gate)
        self.assertEqual(self.calls,0)
        self.assertEqual(self.try_lock(),0)

    def test_final_gate_denies_cached_value(self):
        self.request()
        calls=iter([None,None,r.StatusUnavailable("final")])
        def gate():
            result=next(calls)
            if result:raise result
        with self.assertRaisesRegex(r.StatusUnavailable,"final"):self.request(gate=gate)
        self.assertEqual(self.try_lock(),0)
        self.assertEqual(self.calls,1)

    def test_deadline_denies_before_collection(self):
        ticks=iter([100,108])
        with self.assertRaisesRegex(r.StatusUnavailable,"WINDOW_EXPIRED"):
            self.request(clock=lambda:next(ticks))
        self.assertEqual(self.calls,0)
        self.assertEqual(self.try_lock(),0)

    def test_fixed_gate_requires_real_boolean_and_zero(self):
        with patch.object(r.resources,"reasons",return_value=("IO_PRESSURE",)):
            with self.assertRaisesRegex(r.StatusUnavailable,"RESOURCE_WAIT"):r._gate()
        with patch.object(r.resources,"reasons",return_value=()):
            for bad in (None,{"qualified_window":1,"error_count":0},
                        {"qualified_window":True,"error_count":False},
                        {"qualified_window":True,"error_count":1}):
                with patch.object(r.kernel,"read",return_value=bad):
                    with self.assertRaisesRegex(r.StatusUnavailable,"KERNEL_WAIT"):r._gate()
