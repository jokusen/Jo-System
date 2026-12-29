"""Synthetic read-only tests for the JoControl planner preview."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from JoTasks.resource_policy import HostSnapshot
from JoTasks.planner_preview import preview_jobs, preview_history, preview_connection


class PlannerPreviewTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("""CREATE TABLE jobs (
            id INTEGER PRIMARY KEY, kind TEXT, priority INTEGER,
            status TEXT, due REAL, title TEXT, result TEXT)""")
        self.conn.execute("""CREATE TABLE job_runs (
            id INTEGER PRIMARY KEY, job_id INTEGER, kind TEXT, status TEXT,
            passed INTEGER, failed INTEGER, errors INTEGER, duration_ms INTEGER,
            git_revision TEXT, suite_signature TEXT,
            provenance TEXT, result_excerpt TEXT)""")
        self.host = HostSnapshot(8, 8192, 0.4, True, "inactive")

    def tearDown(self):
        self.conn.close()

    def add(self, jid, kind="system", status="queued", due=0, priority=50):
        self.conn.execute(
            "INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",
            (jid, kind, priority, status, due, "SECRET_TITLE", "SECRET_RESULT"))

    def test_due_queued_job_can_be_recommended_locally(self):
        self.add(1)
        x = preview_jobs(self.conn, self.host, now_seconds=10)
        self.assertEqual((x[0]["job_id"], x[0]["recommendation"]), (1, "local"))

    def test_fail_closed_unverified_host(self):
        self.add(1)
        host = HostSnapshot(8, 8192, 0.4)
        self.assertEqual(preview_jobs(self.conn, host, now_seconds=10)[0]["recommendation"], "defer")

    def test_rescue_active_or_unknown_blocks_io_job(self):
        self.add(1, "jolight_cpu_smoke")
        for state in ("active", "unknown"):
            with self.subTest(state=state):
                host = HostSnapshot(8, 8192, 0.4, True, state)
                self.assertEqual(preview_jobs(self.conn, host, now_seconds=10)[0]["recommendation"], "defer")

    def test_running_is_never_duplicated(self):
        self.add(1, status="running")
        self.assertEqual(preview_jobs(self.conn, self.host, now_seconds=10)[0]["recommendation"], "defer")

    def test_paused_not_reactivated(self):
        self.add(1, status="paused")
        self.assertIn("pausiert", preview_jobs(self.conn, self.host, now_seconds=10)[0]["reason"])

    def test_future_job_not_scheduled(self):
        self.add(1, due=100)
        self.assertEqual(preview_jobs(self.conn, self.host, now_seconds=10)[0]["recommendation"], "defer")

    def test_unknown_job_kind_is_blocked(self):
        self.add(1, kind="arbitrary_shell")
        self.assertEqual(preview_jobs(self.conn, self.host, now_seconds=10)[0]["recommendation"], "blocked")

    def test_priority_order_and_limits(self):
        self.add(1, priority=30)
        self.add(2, priority=70)
        self.assertEqual([x["job_id"] for x in preview_jobs(self.conn, self.host, now_seconds=10)], [2, 1])
        self.assertEqual(len(preview_jobs(self.conn, self.host, now_seconds=10, limit=1)), 1)
        for bad in (0, -1, 21, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                preview_jobs(self.conn, self.host, now_seconds=10, limit=bad)

    def test_history_only_numeric_metrics_and_verified_provenance(self):
        self.conn.execute("""INSERT INTO job_runs VALUES
            (1,7,'jolight_cpu_smoke','done',32,0,0,1330,?,?,?,?)""",
            ("a" * 40, "b" * 64, "measured", "SECRET_OUTPUT"))
        row = preview_history(self.conn)[0]
        self.assertEqual(row["metrics"], {"passed": 32, "failed": 0, "errors": 0, "duration_ms": 1330})
        self.assertTrue(row["provenance_complete"])
        self.assertEqual(row["suite_signature"], "b" * 64)
        self.assertNotIn("SECRET", json.dumps(row))

    def test_legacy_is_not_trusted_comparison(self):
        self.conn.execute("""INSERT INTO job_runs VALUES
            (1,7,'jolight_cpu_smoke','done',32,0,0,1330,'','',?,?)""",
            ("legacy_last", "SECRET_OUTPUT"))
        row = preview_history(self.conn)[0]
        self.assertFalse(row["provenance_complete"])
        self.assertEqual(row["provenance"], "legacy_last")

    def test_invalid_metric_row_skipped(self):
        self.conn.execute("""INSERT INTO job_runs VALUES
            (1,7,'jolight_cpu_smoke','done',32,-4,0,1330,'','','measured','SECRET')""")
        self.assertEqual(preview_history(self.conn), [])

    def test_never_prints_job_titles_or_raw_result(self):
        self.add(3)
        self.conn.execute("""INSERT INTO job_runs VALUES
            (1,3,'jolight_cpu_smoke','failed',0,1,0,10,'','','legacy_last','TOKEN_SECRET')""")
        out = json.dumps(preview_connection(self.conn, self.host, now_seconds=10))
        self.assertNotIn("SECRET_TITLE", out)
        self.assertNotIn("SECRET_RESULT", out)
        self.assertNotIn("TOKEN_SECRET", out)

    def test_read_only_mode_is_compatible_with_sqlite_query_only(self):
        self.add(3)
        self.conn.execute("PRAGMA query_only=ON")
        before = self.conn.total_changes
        self.assertEqual(len(preview_jobs(self.conn, self.host, now_seconds=10)), 1)
        self.assertEqual(self.conn.total_changes, before)
        with self.assertRaises(sqlite3.OperationalError):
            self.conn.execute("UPDATE jobs SET kind='shell' WHERE id=3")


if __name__ == "__main__":
    unittest.main()
