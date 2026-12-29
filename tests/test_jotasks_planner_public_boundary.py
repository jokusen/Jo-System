import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from JoTasks import planner_preview as preview
from JoTasks.planning_batch import plan_batch
from JoTasks.resource_policy import HostSnapshot, JobSpec, decide

class PublicBoundaryTests(unittest.TestCase):
    def test_unknown_job_kind_never_echoes_arbitrary_text(self):
        rows = [(1, "PRIVATE_VALUE", 50, "queued", 0)]
        result = plan_batch(rows, HostSnapshot(8,8192,.2,True,"inactive"), {}, now_seconds=10)
        self.assertEqual(result[0]["kind"], "unknown")
        self.assertNotIn("PRIVATE_VALUE", json.dumps(result))

    def test_untyped_stability_never_recommends_execution(self):
        host = HostSnapshot(8,8192,.2,"false","inactive")
        self.assertNotEqual(decide(JobSpec("test"),host).route,"local")

    def test_copy_cli_does_not_modify_database(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"copy.db"
            with contextlib.closing(sqlite3.connect(p)) as c:
                c.execute("CREATE TABLE jobs (id INTEGER, kind TEXT, priority INTEGER,status TEXT,due REAL,title TEXT)")
                c.execute("INSERT INTO jobs VALUES (1,'system',50,'queued',0,'PRIVATE_TITLE')")
                c.execute("CREATE TABLE job_runs (id INTEGER,job_id INTEGER,kind TEXT,status TEXT,passed INTEGER,failed INTEGER,errors INTEGER,duration_ms INTEGER,git_revision TEXT,suite_signature TEXT,provenance TEXT)")
                c.commit()
            before = hashlib.sha256(p.read_bytes()).digest()
            output = io.StringIO()
            with patch.object(preview,"read_linux_snapshot",return_value=HostSnapshot(8,8192,.2)),contextlib.redirect_stdout(output):
                self.assertEqual(preview.main([str(p)]), 0)
            result=json.loads(output.getvalue())
            self.assertFalse(result["host_verified_stable"])
            self.assertEqual(result["jobs"][0]["recommendation"],"defer")
            self.assertNotIn("PRIVATE_TITLE",output.getvalue())
            self.assertEqual(before,hashlib.sha256(p.read_bytes()).digest())
            self.assertEqual(list(Path(d).iterdir()),[p])

    def test_cli_rejects_nonexistent_copy_without_creating_file(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"missing.db"
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(preview.main([str(p)]),2)
            self.assertFalse(p.exists())

    def test_history_rejects_non_numeric_job_identifier(self):
        with contextlib.closing(sqlite3.connect(":memory:")) as c:
            c.execute("CREATE TABLE job_runs (id INTEGER,job_id,kind TEXT,status TEXT,passed INTEGER,failed INTEGER,errors INTEGER,duration_ms INTEGER,git_revision TEXT,suite_signature TEXT,provenance TEXT)")
            c.execute("INSERT INTO job_runs VALUES (1,'PRIVATE_ID','jolight_cpu_smoke','done',1,0,0,10,'','','legacy_last')")
            self.assertEqual(preview.preview_history(c), [])

    def test_cli_rejects_wal_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"copy.db"
            with contextlib.closing(sqlite3.connect(p)) as c:
                c.execute("CREATE TABLE jobs (id INTEGER)")
                c.commit()
            Path(str(p)+"-wal").write_bytes(b"unfinished")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(preview.main([str(p)]), 2)

    def test_schedule_remains_advisory(self):
        from JoTasks.project_schedule import Schedule, Observation, preview
        schedule=Schedule("example",1,"a"*64,1000,1)
        obs=Observation(schedule.digest(),1,True,"a"*64,True,"inactive",1000,(),0,frozenset(),None,True)
        self.assertFalse(preview(schedule,obs,1000)["authorizes_execution"])
