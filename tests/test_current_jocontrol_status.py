"""Existing JoControl snapshot logic with only artificial database contents."""
import hashlib
import json
from pathlib import Path
import sqlite3
import shutil
import tempfile
import unittest
from unittest.mock import patch

try:
    from JoTasks import jocontrol_tasks as tasks, jocontrol_trends as trends
    from JoTasks import jocontrol_provider_health as health, jocontrol_view as view
except ImportError:
    tasks=trends=health=view=None


def run(i,status="done",passed=32,failed=0,duration=1200,signature="b"*64,
        provenance="measured",**changes):
    return dict(dict(id=i,job_id=i,attempt=1,kind="jolight_cpu_smoke",
                     status=status,passed=passed,failed=failed,errors=0,
                     skipped=0,duration_ms=duration,suite_signature=signature,
                     provenance=provenance,git_revision="a"*40),**changes)


class TrendTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(trends,"public status components missing")

    def test_no_history_legacy_baseline(self):
        self.assertEqual(trends.summarize([])["state"],"no_history")
        self.assertEqual(trends.summarize([run(2,provenance="legacy_last")])["state"],"legacy")
        self.assertEqual(trends.summarize([run(3),run(2,provenance="legacy_last")])["state"],"baseline")

    def test_same_tests_success_then_failure_is_regression(self):
        self.assertEqual(trends.summarize([run(2,"failed",31,1),run(1)])["state"],"regression")

    def test_successful_recovery_from_previous_failure(self):
        self.assertEqual(trends.summarize([run(3),run(2,"failed",31,1)])["state"],"recovered")

    def test_changed_suite_or_number_of_tests_not_comparable(self):
        self.assertEqual(trends.summarize([run(2,signature="c"*64),run(1)])["state"],"incomparable")
        self.assertEqual(trends.summarize([run(2,passed=31),run(1)])["state"],"incomparable")

    def test_missing_revision_fails_closed_even_if_suite_matches(self):
        self.assertEqual(trends.summarize([run(2,git_revision=""),run(1)])["state"],"incomparable")

    def test_runtime_warning_only_advisory(self):
        result=trends.summarize([run(2,duration=2800),run(1,duration=1200)])
        self.assertEqual(result["state"],"stable")
        self.assertTrue(result["runtime_notice"])

    def test_invalid_counts_never_claim_comparable_success(self):
        for row in (run(2,passed=-1),run(2,passed=True),run(2,passed=None),
                    run(2,failed=1),run(2,signature="not-a-sha"),
                    run(2,status="queued"),run(2,id=1),run(2,kind="other")):
            with self.subTest(row=row):
                self.assertEqual(trends.summarize([row,run(1)])["state"],"incomparable")

    def test_all_skipped_is_not_recovery(self):
        previous=run(1,"failed",31,1)
        latest=run(2,"done",0,0,skipped=32)
        self.assertEqual(trends.summarize([latest,previous])["state"],"incomparable")

    def test_crashed_new_run_is_failure_not_zero_tests(self):
        crashed=run(2,"failed",None,None,errors=None,skipped=None,duration=None)
        self.assertEqual(trends.summarize([crashed,run(1)])["state"],"regression")


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(tasks,"public status components missing")
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.db=self.root/"snapshot.sqlite"
        with sqlite3.connect(self.db) as c:
            c.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY,
                title TEXT,kind TEXT,status TEXT,priority INTEGER,origin TEXT,
                created TEXT,started TEXT,finished TEXT,due REAL,repeat_seconds INTEGER,
                attempts INTEGER,last_outcome TEXT,result TEXT,source_ref TEXT,github_synced INTEGER)""")

    def add(self,i,status="done",*,last="done",priority=50,origin="jocontrol",ref=None,
            sync=0,title="Synthetic <script>alert(1)</script>"):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (i,title,"system",status,priority,origin,"2026-01-01",None,None,0,0,
                       1,last,"do not include private result",ref,sync))

    def add_history(self):
        with sqlite3.connect(self.db) as c:
            c.execute("""CREATE TABLE job_runs (id INTEGER PRIMARY KEY,job_id INT,attempt INT,kind TEXT,
              status TEXT,started TEXT,finished TEXT,passed INT,failed INT,errors INT,skipped INT,
              duration_ms INT,git_revision TEXT,suite_signature TEXT,provenance TEXT)""")
            for r in (run(1),run(2,"failed",31,1)):
                c.execute("INSERT INTO job_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (r["id"],r["job_id"],r["attempt"],r["kind"],r["status"],
                           "2026-01-01","2026-01-02",r["passed"],r["failed"],r["errors"],
                           r["skipped"],r["duration_ms"],r["git_revision"],r["suite_signature"],
                           r["provenance"]))

    def test_counts_filters_and_read_only_hash(self):
        self.add(1,"paused",last="failed"); self.add(2,"cancelled")
        self.add(3,"queued",last="failed"); self.add(4,"running")
        self.add(5,"done"); self.add(6,"failed",last="failed")
        before=hashlib.sha256(self.db.read_bytes()).digest()
        for selected,expected in (("paused",{1}),("cancelled",{2}),("queued",{1,3,4}),
                                  ("failed",{1,3,6})):
            result=tasks.tasks_snapshot(self.db,job_filter=selected)
            self.assertEqual({row["id"] for row in result["jobs"]},expected)
            self.assertEqual(result["total"],6)
            self.assertIsNone(result["worker_online"])
            self.assertEqual(result["worker"]["state"],"unknown")
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).digest(),before)
        self.assertEqual(list(self.root.iterdir()),[self.db])

    def test_original_paging_preserves_active_priority_then_id(self):
        for i in range(1,36):
            self.add(i,"done")
        self.add(36,"queued",priority=70)
        first=tasks.tasks_snapshot(self.db)
        self.assertEqual(first["jobs"][0]["id"],36)
        self.assertEqual(len(first["jobs"]),30)
        self.assertEqual(first["job_page_count"],2)
        second=tasks.tasks_snapshot(self.db,page=99)
        self.assertEqual(second["job_page"],2)
        self.assertEqual(len(second["jobs"]),6)
        self.assertFalse(set(r["id"] for r in first["jobs"])&set(r["id"] for r in second["jobs"]))

    def test_legacy_sync_distinguishes_invalid_unknown_and_confirmed_locally(self):
        for i,ref,sync in ((1,"github:12",0),(2,"github:13",-1),(3,"github:14",-2),
                           (4,"github:15",1),(5,"github:bad",1),(6,"github:16",9)):
            self.add(i,origin="github",ref=ref,sync=sync)
        self.add(7,"queued",origin="github",ref="github:17",sync=1)
        result=tasks.tasks_snapshot(self.db)
        legacy=result["legacy_github_sync"]
        self.assertEqual(legacy["counts"],dict.fromkeys(tasks.LEGACY_SYNC_STATES,1))
        self.assertEqual(legacy["attention_total"],3)
        self.assertEqual({r["id"] for r in legacy["attention"]},{2,5,6})
        self.assertNotIn("github:12",json.dumps(result))
        self.assertNotIn("do not include private result",json.dumps(result))

    def test_null_origin_never_gets_github_delivery_label(self):
        self.add(1,origin=None,ref=None)
        result=tasks.tasks_snapshot(self.db)
        self.assertEqual(sum(result["legacy_github_sync"]["counts"].values()),0)
        self.assertNotIn("legacy_sync_state",result["jobs"][0])

    def test_wal_main_file_without_sidecars_is_not_a_complete_copy(self):
        conn=sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("INSERT INTO jobs(id,title,kind,status,priority,attempts,repeat_seconds) "
                         "VALUES (1,'one','system','done',50,1,0)")
            conn.commit()
            copied=self.root/"detached-main.sqlite"
            shutil.copyfile(self.db,copied)
            self.assertEqual(copied.read_bytes()[18:20],b"\x02\x02")
            with self.assertRaises(RuntimeError):
                tasks.tasks_snapshot(copied)
            from JoTasks import planner_preview
            with patch.object(planner_preview,"read_linux_snapshot",side_effect=AssertionError("host read")):
                self.assertEqual(planner_preview.main([str(copied)]),2)
        finally:
            conn.close()

    def test_missing_sync_columns_are_not_zero_backlog(self):
        with sqlite3.connect(self.db) as c:
            c.execute("ALTER TABLE jobs DROP COLUMN github_synced")
        self.add_history()
        result=tasks.tasks_snapshot(self.db)
        self.assertEqual(result["legacy_github_sync"],{"available":False})
        self.assertTrue(result["test_history"]["available"])
        self.assertEqual(result["test_history"]["comparison"]["state"],"regression")

    def test_bad_numeric_history_is_not_a_crash_receipt(self):
        self.add_history()
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE job_runs SET passed=-1,failed=-1,errors=-1,skipped=-1 WHERE id=2")
        result=tasks.tasks_snapshot(self.db)
        self.assertEqual(result["test_history"]["comparison"]["state"],"incomparable")

    def test_report_does_not_render_nonprojected_provider_field(self):
        raw={"state":"connected","checked":"untrusted-provider-payload"}
        rendered=view.render(tasks.tasks_snapshot(self.db),native_connection=raw)
        self.assertNotIn("untrusted-provider-payload",rendered)
        self.assertIn("Nicht bestätigt",rendered)

    def test_unknown_status_count_not_lost(self):
        self.add(1,"unrecognized-private-state")
        result=tasks.tasks_snapshot(self.db)
        self.assertEqual(result["total"],1)
        self.assertEqual(result["unknown_count"],1)
        self.assertEqual(result["jobs"][0]["status"],"unknown")
        self.assertNotIn("unrecognized-private-state",json.dumps(result))

    def test_invalid_input_and_live_wal_refused(self):
        for page in (True,0,-1):
            with self.assertRaises(ValueError):
                tasks.tasks_snapshot(self.db,page=page)
        with self.assertRaises(ValueError):
            tasks.tasks_snapshot(self.db,job_filter="all; DROP TABLE jobs")
        with self.assertRaises((ValueError,RuntimeError)):
            tasks.tasks_snapshot(self.root/"missing.sqlite")
        (self.root/(self.db.name+"-wal")).write_bytes(b"synthetic live WAL")
        with self.assertRaises(RuntimeError):
            tasks.tasks_snapshot(self.db)

    def test_query_schema_must_be_real_tables_not_view(self):
        with sqlite3.connect(self.db) as c:
            c.execute("ALTER TABLE jobs RENAME TO private_jobs")
            c.execute("CREATE VIEW jobs AS SELECT * FROM private_jobs")
        with self.assertRaises(RuntimeError):
            tasks.tasks_snapshot(self.db)

    def test_view_escapes_titles_no_result_no_action_no_external_link(self):
        self.add(1)
        result=tasks.tasks_snapshot(self.db)
        rendered=view.render(result)
        self.assertIn("JoControl",rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;",rendered)
        self.assertNotIn("<script",rendered.lower())
        self.assertNotIn("<form",rendered.lower())
        self.assertNotIn("do not include private result",rendered)
        self.assertIn("kein aktueller",rendered.lower())
        destination=self.root/"status.html"
        view.write_report(destination,result)
        original=destination.read_bytes()
        with self.assertRaises(FileExistsError):
            view.write_report(destination,result)
        self.assertEqual(destination.read_bytes(),original)
        cli=self.root/"cli.html"
        self.assertEqual(view.main([str(self.db),str(cli),"--filter","done"]),0)
        self.assertIn("JoControl",cli.read_text())

    def test_provider_projection_minimal_fresh_and_not_a_permission(self):
        raw={"private":"secret","codex_remote":{"state":"connected","checked":100,
                                                "version":"0.175.0","environmentId":"private"}}
        self.assertEqual(health.project_status(raw,now=101),
                         {"state":"connected","checked":100,"version":"0.175.0"})
        for now in (99,146,float("nan"),True,"101"):
            self.assertEqual(health.project_status(raw,now=now),health.unknown())
        rendered=view.render(tasks.tasks_snapshot(self.db),native_connection=health.project_status(raw,now=101))
        self.assertIn("Verbunden",rendered)
        self.assertIn("keine Ausführungsfreigabe",rendered)
        self.assertNotIn("secret",rendered)

if __name__=="__main__":
    unittest.main()
