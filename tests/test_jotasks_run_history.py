import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from JoTasks import run_history
from JoControl.trends import summarize

class RunHistoryTests(unittest.TestCase):
    def test_parse_passing_and_failing_pytest_output(self):
        ok=run_history.parse_result("Exit 0\n... [100%]\n32 passed in 1.33s\n")
        self.assertEqual((ok["passed"],ok["failed"],ok["duration_ms"]),(32,0,1330))
        bad=run_history.parse_result("Exit 1\n1 failed, 31 passed, 2 errors in 4.05s\n")
        self.assertEqual((bad["passed"],bad["failed"],bad["errors"],bad["duration_ms"]), (31,1,2,4050))

    def test_skip_unrelated_duration_and_choose_last_pytest_summary(self):
        sample = "setup completed in 0.20s\n2 passed in 0.15s\n1 failed, 31 passed in 4.05s\n"
        result = run_history.parse_result(sample)
        self.assertEqual((result["passed"], result["failed"], result["duration_ms"]), (31, 1, 4050))
        self.assertEqual(run_history.sanitized_pytest_summary(sample), "1 failed, 31 passed in 4.05s")

    def test_decorated_summary_and_warning_count(self):
        r=run_history.parse_result("==== 3 passed, 1 warning in 0.25s ====\n")
        self.assertEqual(r,dict(passed=3,failed=0,errors=0,skipped=0,duration_ms=250))
        self.assertEqual(run_history.sanitized_pytest_summary("==== 3 passed, 1 warning in 0.25s ====\n"),
                         "3 passed in 0.25s")

    def test_long_pytest_duration_replaces_previous_summary(self):
        log="3 passed in 0.1s\n=== 1 failed, 2 passed in 61.00s (0:01:01) ==="
        metrics=run_history.parse_result(log)
        self.assertEqual((metrics["failed"],metrics["passed"],metrics["duration_ms"]),(1,2,61000))
        self.assertEqual(run_history.sanitized_pytest_summary(log),"1 failed, 2 passed in 61.00s")
        self.assertTrue(all(v is None for v in run_history.parse_result(
            log+"\n=== 1 failed, 2 passed in 61.00s (private) ===").values()))

    def test_terminal_sgr_color_preserves_final_failure(self):
        log = "3 passed in 1.00s\n\x1b[1m=== \x1b[31m1 failed\x1b[0m, 2 passed\x1b[1m in 0.25s ===\x1b[0m"
        metrics = run_history.parse_result(log)
        self.assertEqual((metrics["passed"], metrics["failed"], metrics["duration_ms"]), (2, 1, 250))
        self.assertEqual(run_history.sanitized_pytest_summary(log), "1 failed, 2 passed in 0.25s")

    def test_no_collection_invalidates_earlier_summary(self):
        for final in ("no tests ran in 0.01s", "=== no tests ran in 0.01s ===",
                      "\x1b[33m=== no tests ran in 0.01s ===\x1b[0m"):
            with self.subTest(final=final):
                log = "3 passed in 1.00s\n" + final
                self.assertTrue(all(v is None for v in run_history.parse_result(log).values()))
                self.assertEqual(run_history.sanitized_pytest_summary(log), "")

    def test_no_partial_or_invented_counts(self):
        for log in ("secret command 3 passed in 1.0s","3 passed, 1 xfailed in 1.0s",
                    "3 passed, 4 passed in 1.0s","3 passed in "+("9"*400)+"s",
                    "999999999999 passed in 0.01s","0 passed in 0.00s",
                    "2 passed in 0.15s\n3 passed, 1 xfailed in 0.12s"):
            with self.subTest(log=log):
                self.assertTrue(all(v is None for v in run_history.parse_result(log).values()))
                self.assertEqual(run_history.sanitized_pytest_summary(log),"")

    def test_cli_no_raw_log_or_mutation_and_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"test.log"
            p.write_text("arbitrary private text\n2 failed, 30 passed in 1.4s\n")
            before=p.read_bytes()
            r=subprocess.run([sys.executable,'-B','-m','JoTasks.run_history',str(p)],
                             capture_output=True,text=True,check=True)
            data=json.loads(r.stdout)
            self.assertNotIn("private",r.stdout)
            self.assertEqual(data["metrics"]["failed"],2)
            self.assertEqual(p.read_bytes(),before)
            prev=run(1,passed=32)
            next=run(2,"failed")|data["metrics"]
            self.assertEqual(summarize([next,prev])["state"],"regression")
            p.write_text("x"*2097153)
            r=subprocess.run([sys.executable,'-B','-m','JoTasks.run_history',str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertIsNone(json.loads(r.stdout)["metrics"]["passed"])

def run(i,status="done",passed=32,failed=0,duration=1200,signature="b"*64,
        provenance="measured"):
    return {"id":i,"job_id":i,"attempt":1,"kind":"jolight_cpu_smoke",
            "status":status,"passed":passed,"failed":failed,"errors":0,
            "skipped":0,"duration_ms":duration,"suite_signature":signature,
            "provenance":provenance,"git_revision":"a"*40}

class TrendTests(unittest.TestCase):
    def test_no_history_or_legacy_is_not_a_regression(self):
        self.assertEqual(summarize([])["state"],"no_history")
        self.assertEqual(summarize([run(2,provenance="legacy_last")])["state"],"legacy")
        self.assertEqual(summarize([run(3),run(2,provenance="legacy_last")])["state"],"baseline")
    def test_same_tests_success_then_failure_is_regression(self):
        r=summarize([run(2,"failed",31,1),run(1)])
        self.assertEqual(r["state"],"regression")
    def test_successful_recovery_from_previous_failure(self):
        self.assertEqual(summarize([run(3),run(2,"failed",31,1)])["state"],"recovered")
    def test_changed_suite_or_number_of_tests_not_comparable(self):
        self.assertEqual(summarize([run(2,signature="c"*64),run(1)])["state"],"incomparable")
        self.assertEqual(summarize([run(2,passed=31),run(1)])["state"],"incomparable")
    def test_missing_revision_fails_closed_even_if_suite_matches(self):
        missing=run(2);missing["git_revision"]=""
        x=summarize([missing,run(1)])
        self.assertEqual(x["state"],"incomparable")
    def test_runtime_warning_does_not_claim_code_regression(self):
        result=summarize([run(2,duration=2800),run(1,duration=1200)])
        self.assertEqual(result["state"],"stable")
        self.assertTrue(result["runtime_notice"])
    def test_missing_counts_cannot_report_stable_or_recovered(self):
        for status in ("done","paused","running","cancelled"):
            latest=run(2,status)|dict(passed=None,failed=None,errors=None,skipped=None)
            self.assertEqual(summarize([latest,run(1)])["state"],"incomparable")
        self.assertEqual(summarize([run(2)|dict(passed=None,failed=None,errors=None,skipped=None),
                                    run(1,"failed",31,1)])["state"],"incomparable")

    def test_failed_counts_override_done_status_for_comparison(self):
        prev=run(1)
        latest=run(2)|dict(errors=1,passed=31)
        self.assertEqual(summarize([latest,prev])["state"],"regression")
        self.assertEqual(summarize([latest,run(1,"failed",31,1)])["state"],"failed")

    def test_invalid_runtime_not_reported_as_performance_change(self):
        r=summarize([run(2,duration=-1),run(1)])
        self.assertEqual(r["state"],"stable")
        self.assertIsNone(r["duration_delta_ms"])
        self.assertFalse(r["runtime_notice"])

    def test_proven_crash_is_regression_but_partial_metrics_not_comparable(self):
        crash=run(2,"failed")|dict(passed=None,failed=None,errors=None,skipped=None)
        self.assertEqual(summarize([crash,run(1)])["state"],"regression")
        for patch in ({"passed":None},{"passed":-1},{"errors":True}):
            self.assertEqual(summarize([run(2)|patch,run(1)])["state"],"incomparable")
