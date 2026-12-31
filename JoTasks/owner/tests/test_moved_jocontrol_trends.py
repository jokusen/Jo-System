"""Regression comparison safety: no false positives from incomparable suites."""
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import jocontrol_tasks
import jocontrol_trends

def run(i,status="done",passed=32,failed=0,duration=1200,signature="s"*64,
        provenance="measured"):
    return {"id":i,"job_id":i,"attempt":1,"kind":"jolight_cpu_smoke",
            "status":status,"passed":passed,"failed":failed,"errors":0,
            "skipped":0,"duration_ms":duration,"suite_signature":signature,
            "provenance":provenance,"git_revision":"a"*40}

class TrendTests(unittest.TestCase):
    def test_no_history_or_legacy_is_not_a_regression(self):
        self.assertEqual(jocontrol_trends.summarize([])["state"],"no_history")
        self.assertEqual(jocontrol_trends.summarize([run(2,provenance="legacy_last")])["state"],"legacy")
        self.assertEqual(jocontrol_trends.summarize([run(3),run(2,provenance="legacy_last")])["state"],"baseline")
    def test_same_tests_success_then_failure_is_regression(self):
        r=jocontrol_trends.summarize([run(2,"failed",31,1),run(1)])
        self.assertEqual(r["state"],"regression")
    def test_successful_recovery_from_previous_failure(self):
        self.assertEqual(jocontrol_trends.summarize([run(3),run(2,"failed",31,1)])["state"],"recovered")
    def test_changed_suite_or_number_of_tests_not_comparable(self):
        self.assertEqual(jocontrol_trends.summarize([run(2,signature="b"*64),run(1)])["state"],"incomparable")
        self.assertEqual(jocontrol_trends.summarize([run(2,passed=31),run(1)])["state"],"incomparable")
    def test_missing_revision_fails_closed_even_if_suite_matches(self):
        missing=run(2);missing["git_revision"]=""
        x=jocontrol_trends.summarize([missing,run(1)])
        self.assertEqual(x["state"],"incomparable")
    def test_runtime_warning_does_not_claim_code_regression(self):
        result=jocontrol_trends.summarize([run(2,duration=2800),run(1,duration=1200)])
        self.assertEqual(result["state"],"stable")
        self.assertTrue(result["runtime_notice"])
    def test_read_only_sqlite_history_and_bound(self):
        with tempfile.TemporaryDirectory() as temp:
            db=Path(temp)/"jotasks.sqlite3"
            with sqlite3.connect(db) as conn:
                conn.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY,
                    title TEXT, kind TEXT, status TEXT, priority INT, origin TEXT,
                    created TEXT,started TEXT,finished TEXT,due REAL,repeat_seconds INT,
                    attempts INT,last_outcome TEXT,result TEXT)""")
                conn.execute("""CREATE TABLE job_runs (
                    id INTEGER PRIMARY KEY,job_id INT,attempt INT,kind TEXT,
                    status TEXT,started TEXT,finished TEXT,passed INT,failed INT,
                    errors INT,skipped INT,duration_ms INT,git_revision TEXT,
                    suite_signature TEXT,provenance TEXT)""")
                conn.execute("""INSERT INTO job_runs VALUES
                    (1,6,3,'jolight_cpu_smoke','done','2026-10-15','2026-10-15',
                    32,0,0,0,2690,'','', 'legacy_last')""")
                conn.execute("""INSERT INTO job_runs VALUES
                    (2,8,1,'jolight_cpu_smoke','done','2026-10-16','2026-10-16',
                    32,0,0,0,1330,'','', 'legacy_last')""")
            original=hashlib.sha256(db.read_bytes()).digest()
            with patch.object(jocontrol_tasks,"worker_state",return_value={"state":"active"}):
                snapshot=jocontrol_tasks.tasks_snapshot(db)
            self.assertEqual(len(snapshot["test_history"]["runs"]),2)
            self.assertEqual(snapshot["test_history"]["comparison"]["state"],"legacy")
            self.assertEqual(original,hashlib.sha256(db.read_bytes()).digest())
if __name__=="__main__":
    unittest.main()
