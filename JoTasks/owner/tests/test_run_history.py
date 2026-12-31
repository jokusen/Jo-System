"""History parsing, persistence, and honest legacy import."""
import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import run_history
import jotasks

class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.conn=sqlite3.connect(":memory:")
        self.conn.row_factory=sqlite3.Row
        self.conn.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY,kind TEXT,
                 attempts INTEGER,last_outcome TEXT,status TEXT,
                 started TEXT,finished TEXT,result TEXT)""")
        run_history.create_schema(self.conn)
    def tearDown(self):
        self.conn.close()

    @unittest.skipUnless(os.name == "posix", "Byte-Dateinamen benötigen POSIX")
    def test_provenance_handles_invalid_utf8_git_status(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "config", "core.quotePath", "false"], check=True)
            digest = hashlib.sha256()
            for name in run_history.FILES:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"# synthetic test fixture\n")
                digest.update(name.encode() + b"\0" + path.read_bytes())
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.name=Test",
                            "-c", "user.email=test@localhost", "-c", "core.hooksPath=" + str(root / "no-hooks"),
                            "commit", "--no-gpg-sign", "-qm", "synthetic baseline"], check=True)
            with open(os.fsencode(root) + b"/invalid-\xff", "wb") as stream:
                stream.write(b"synthetic untracked file\n")
            raw = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"])
            self.assertIn(b"\xff", raw)
            with patch.object(run_history, "ROOT", root):
                revision, signature = run_history.provenance()
            self.assertEqual(revision, "")  # Dirty must never become a clean baseline.
            self.assertEqual(signature, digest.hexdigest())

    def test_provenance_handles_simulated_unicode_decode_error(self):
        for failing_call in (1, 2):
            with self.subTest(failing_call=failing_call):
                error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
                responses = [error] if failing_call == 1 else [SimpleNamespace(stdout="a" * 40), error]
                with patch.object(run_history.subprocess, "run", side_effect=responses):
                    self.assertEqual(run_history.provenance(), ("", ""))

    def test_provenance_error_finalizes_started_job_as_failed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.multiple(jotasks, DATA=root, DB=root / "jobs.sqlite3",
                                CFG=root / "config", CONF=root / "config/config.json",
                                BOOT=root / "config/pairing-code.txt"):
                jotasks.init()
                job_id = jotasks.add_job(run_history.KIND, "Provenienzfehler")
                def fail_provenance():
                    with jotasks.db() as conn:
                        row = conn.execute("SELECT status,attempts FROM jobs WHERE id=?", (job_id,)).fetchone()
                    self.assertEqual((row["status"], row["attempts"]), ("running", 1))
                    raise RuntimeError("synthetic provenance failure")
                with patch.object(run_history, "provenance", side_effect=fail_provenance), \
                     patch.object(jotasks, "run_job") as execute:
                    self.assertTrue(jotasks.run_next())
                    execute.assert_not_called()
                with jotasks.db() as conn:
                    job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                    runs = conn.execute("SELECT * FROM job_runs WHERE job_id=?", (job_id,)).fetchall()
                self.assertEqual((job["status"], job["last_outcome"], job["attempts"]), ("failed", "failed", 1))
                self.assertIsNotNone(job["finished"])
                self.assertIn("RuntimeError: synthetic provenance failure", job["result"])
                self.assertEqual(len(runs), 1)
                self.assertEqual((runs[0]["status"], runs[0]["git_revision"], runs[0]["suite_signature"]),
                                 ("failed", "", ""))
                self.assertIsNotNone(runs[0]["finished"])
                self.assertFalse(jotasks.run_next())


    def test_run_next_rechecks_cpu_provenance_after_execution(self):
        initial = ("a" * 40, "b" * 64)
        cases = (
            ("unchanged", initial, initial),
            ("git_head_changed", ("c" * 40, initial[1]), ("", "")),
            ("suite_modified", (initial[0], "d" * 64), ("", "")),
            ("checkout_dirty", ("", initial[1]), ("", "")),
            ("missing_files", ("", ""), ("", "")),
        )
        for label, final, expected in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with patch.multiple(jotasks, DATA=root, DB=root / "jobs.sqlite3",
                                    CFG=root / "config", CONF=root / "config/config.json",
                                    BOOT=root / "config/pairing-code.txt"):
                    jotasks.init()
                    job_id = jotasks.add_job(run_history.KIND, label)
                    def finish_cpu(kind):
                        self.assertEqual(kind, run_history.KIND)
                        with jotasks.db() as conn:
                            current = conn.execute(
                                "SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
                        self.assertEqual(current["status"], "running")
                        return "32 passed in 1.33s"
                    with patch.object(run_history, "provenance", side_effect=[initial, final]) as check, \
                         patch.object(jotasks, "run_job", side_effect=finish_cpu) as run:
                        self.assertTrue(jotasks.run_next())
                        self.assertEqual(check.call_count, 2)
                        run.assert_called_once_with(run_history.KIND)
                    with jotasks.db() as conn:
                        job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                        records = conn.execute("SELECT * FROM job_runs WHERE job_id=?", (job_id,)).fetchall()
                    self.assertEqual((job["status"], job["last_outcome"]), ("done", "done"))
                    self.assertEqual(len(records), 1)
                    self.assertEqual((records[0]["git_revision"], records[0]["suite_signature"]), expected)
                    self.assertEqual((records[0]["status"], records[0]["passed"]), ("done", 32))

    def test_run_next_provenance_recheck_failure_cannot_keep_clean_attribution(self):
        initial = ("a" * 40, "b" * 64)
        error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")
        for label, output, final, expected_status in (
            ("recheck_error", "32 passed in 1.33s", error, "done"),
            ("test_error", RuntimeError("synthetic test failure"), ("c" * 40, initial[1]), "failed"),
        ):
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with patch.multiple(jotasks, DATA=root, DB=root / "jobs.sqlite3",
                                    CFG=root / "config", CONF=root / "config/config.json",
                                    BOOT=root / "config/pairing-code.txt"):
                    jotasks.init()
                    job_id = jotasks.add_job(run_history.KIND, label)
                    with patch.object(run_history, "provenance", side_effect=[initial, final]) as check, \
                         patch.object(jotasks, "run_job", side_effect=output if isinstance(output, Exception) else None,
                                      return_value=output if isinstance(output, str) else None):
                        self.assertTrue(jotasks.run_next())
                        self.assertEqual(check.call_count, 2)
                    with jotasks.db() as conn:
                        job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                        record = conn.execute("SELECT * FROM job_runs WHERE job_id=?", (job_id,)).fetchone()
                    self.assertEqual((job["status"], job["last_outcome"]), (expected_status, expected_status))
                    self.assertEqual((record["git_revision"], record["suite_signature"]), ("", ""))
                    self.assertEqual(record["status"], expected_status)
                    self.assertIsNotNone(job["finished"])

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

    def test_failed_cpu_log_keeps_summary_when_truncated(self):
        p = SimpleNamespace(returncode=1, stdout="noisy " + "x" * jotasks.MAX_RESULT
                            + "\n1 failed, 31 passed in 4.05s\n", stderr="")
        with patch.object(jotasks.subprocess, "run", return_value=p):
            with self.assertRaises(RuntimeError) as raised:
                jotasks.cmd(["pytest", "-q"], required_success=True, keep_pytest_summary=True)
        output = str(raised.exception)
        self.assertLessEqual(len(output), jotasks.MAX_RESULT)
        self.assertIn("1 failed, 31 passed in 4.05s", output)
        self.assertEqual(run_history.parse_result(output)["failed"], 1)

    def test_run_next_long_failed_cpu_output_retains_sqlite_counts(self):
        cases = (
            ("1 failed, 31 passed in 4.05s", 1, (31, 1, 0, 0, 4050)),
            ("2 errors in 1.25s", 2, (0, 0, 2, 0, 1250)),
        )
        for summary, exit_code, expected in cases:
            with self.subTest(summary=summary), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with patch.multiple(jotasks, DATA=root, DB=root / "jobs.sqlite3",
                                    CFG=root / "config", CONF=root / "config/config.json",
                                    BOOT=root / "config/pairing-code.txt"):
                    jotasks.init()
                    job_id = jotasks.add_job(run_history.KIND, "Langer CPU-Fehlerbericht")
                    output = SimpleNamespace(returncode=exit_code,
                                             stdout="noisy " + "x" * jotasks.MAX_RESULT + "\n" + summary + "\n",
                                             stderr="")
                    source = ("a" * 40, "b" * 64)
                    with patch.object(run_history, "provenance", return_value=source), \
                         patch.object(jotasks.subprocess, "run", return_value=output):
                        self.assertTrue(jotasks.run_next())
                    with jotasks.db() as conn:
                        job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                        runs = conn.execute("SELECT * FROM job_runs WHERE job_id=?", (job_id,)).fetchall()
                    self.assertEqual((job["status"], job["last_outcome"]), ("failed", "failed"))
                    self.assertIsNotNone(job["finished"])
                    self.assertLessEqual(len(job["result"]), jotasks.MAX_RESULT)
                    self.assertTrue(job["result"].startswith("RuntimeError: $ nice -n 15 "))
                    self.assertTrue(job["result"].endswith("\n" + summary + "\n"))
                    self.assertEqual(len(runs), 1)
                    saved = runs[0]
                    self.assertEqual((saved["status"], saved["attempt"]), ("failed", 1))
                    self.assertEqual(tuple(saved[key] for key in
                                           ("passed", "failed", "errors", "skipped", "duration_ms")), expected)
                    self.assertEqual((saved["git_revision"], saved["suite_signature"]), source)
                    self.assertIsNotNone(saved["finished"])

    def test_inflight_recurring_job_imports_retained_previous_run(self):
        self.conn.execute("""INSERT INTO jobs VALUES
             (11,?,2,'done','running','new-start','old-finish',?)""",
             (run_history.KIND, "32 passed in 1.33s"))
        run_history.import_last_only(self.conn)
        records = self.conn.execute("SELECT * FROM job_runs WHERE job_id=11").fetchall()
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["attempt"], records[0]["passed"]), (1, 32))
        self.assertIsNone(records[0]["started"])
        self.assertEqual(records[0]["provenance"], "legacy_last")
        run_history.import_last_only(self.conn)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM job_runs").fetchone()[0], 1)

    def test_queued_pre_outcome_success_backfills_last_run(self):
        result = "$ nice -n 15 pytest\nExit 0\n32 passed in 1.33s\n"
        self.conn.execute("INSERT INTO jobs VALUES (21,?,4,'','queued','prior-start','prior-finish',?)",
                          (run_history.KIND, result))
        run_history.import_last_only(self.conn)
        saved=self.conn.execute("SELECT * FROM job_runs WHERE job_id=21").fetchone()
        self.assertEqual((saved["attempt"],saved["status"],saved["passed"]),(4,"done",32))
        self.assertEqual(saved["provenance"],"legacy_last")

    def test_running_pre_outcome_success_backfills_prior_attempt(self):
        result="$ nice -n 15 pytest\nExit 0\n32 passed in 1.33s\n"
        self.conn.execute("INSERT INTO jobs VALUES (22,?,5,'','running','current-start','old-finish',?)",
                          (run_history.KIND,result))
        run_history.import_last_only(self.conn)
        saved=self.conn.execute("SELECT * FROM job_runs WHERE job_id=22").fetchone()
        self.assertEqual((saved["attempt"],saved["status"]),(4,"done"))
        self.assertIsNone(saved["started"])

    def test_legacy_unknown_or_failed_run_does_not_gain_success(self):
        cases=((23,"$ nice -n 15 pytest\nExit 1\n1 failed in 2.0s\n"),
               (24,"$ nice -n 15 pytest\nExit 0\nRuntimeError: timeout\n"),
               (25,"32 passed in 1.33s"))
        for ident,result in cases:
            self.conn.execute("INSERT INTO jobs VALUES (?,?,2,'','queued','start','finish',?)",
                              (ident,run_history.KIND,result))
        run_history.import_last_only(self.conn)
        imported = self.conn.execute("SELECT job_id,status,failed,provenance FROM job_runs").fetchall()
        self.assertEqual([(x["job_id"], x["status"], x["failed"], x["provenance"])
                          for x in imported], [(23, "failed", 1, "legacy_last")])

    def test_pre_outcome_paused_and_cancelled_preserve_completed_history(self):
        report = "$ nice -n 15 pytest\nExit 0\n32 passed in 1.33s\n"
        for ident, state in ((31, "paused"), (32, "cancelled")):
            self.conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 4, '', ?, 'prior-start', 'prior-finish', ?)",
                (ident, run_history.KIND, state, report))
        run_history.import_last_only(self.conn)
        rows = self.conn.execute(
            "SELECT job_id,attempt,status,passed,provenance FROM job_runs ORDER BY job_id").fetchall()
        self.assertEqual([(r["job_id"], r["attempt"], r["status"], r["passed"], r["provenance"])
                          for r in rows],
                         [(31, 4, "done", 32, "legacy_last"),
                          (32, 4, "done", 32, "legacy_last")])
        self.assertEqual([r["status"] for r in self.conn.execute(
            "SELECT status FROM jobs WHERE id IN (31,32) ORDER BY id")],
                         ["paused", "cancelled"])
        run_history.import_last_only(self.conn)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM job_runs").fetchone()[0], 2)

    def test_pre_outcome_paused_and_cancelled_unverified_do_not_gain_success(self):
        cases = (
            (33, "paused", "$ nice -n 15 pytest\nExit 1\n1 failed in 2.0s\n"),
            (34, "cancelled", "$ nice -n 15 pytest\nExit 0\nRuntimeError: timeout\n"),
            (35, "paused", "32 passed in 1.33s"),
            (36, "cancelled", "$ nice -n 15 pytest\nExit 0\n1 failed, 31 passed in 2.0s\n"),
        )
        for ident, state, result in cases:
            self.conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 4, '', ?, 'prior-start', 'prior-finish', ?)",
                (ident, run_history.KIND, state, result))
        run_history.import_last_only(self.conn)
        records = self.conn.execute("SELECT job_id,status,failed FROM job_runs").fetchall()
        self.assertEqual([(r["job_id"], r["status"], r["failed"]) for r in records],
                         [(33, "failed", 1)])

    def test_legacy_failures_survive_retry_and_are_idempotent(self):
        # An old failed report must be retained even when the current job has
        # already been scheduled again, paused, cancelled or started a new run.
        old = "$ nice -n 15 pytest\nExit 1\n1 failed, 31 passed in 4.05s\n"
        old_error = "$ nice -n 15 pytest\nExit 2\n2 errors in 0.49s\n"
        cases = ((41, "queued", 4, old, 4, 1, 0),
                 (42, "running", 5, old, 4, 1, 0),
                 (43, "paused", 4, old_error, 4, 0, 2),
                 (44, "cancelled", 4, old, 4, 1, 0))
        for ident, state, attempts, result, _, _, _ in cases:
            self.conn.execute(
                "INSERT INTO jobs VALUES (?,?,?,'',?,'previous-start','previous-finish',?)",
                (ident, run_history.KIND, attempts, state, result))
        run_history.import_last_only(self.conn)
        records = self.conn.execute(
            "SELECT job_id,attempt,status,failed,errors,started,provenance FROM job_runs"
            " WHERE job_id BETWEEN 41 AND 44 ORDER BY job_id").fetchall()
        self.assertEqual(
            [(r["job_id"], r["attempt"], r["status"], r["failed"], r["errors"],
              r["provenance"]) for r in records],
            [(ident, attempt, "failed", failed, errors, "legacy_last")
             for ident, _, _, _, attempt, failed, errors in cases])
        self.assertIsNone(records[1]["started"])  # New running attempt is not the old start.
        self.assertEqual(
            [(r["status"], r["attempts"]) for r in self.conn.execute(
                "SELECT status,attempts FROM jobs WHERE id BETWEEN 41 AND 44 ORDER BY id")],
            [(state, attempts) for _, state, attempts, _, _, _, _ in cases])
        run_history.import_last_only(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT count(*) FROM job_runs WHERE job_id BETWEEN 41 AND 44").fetchone()[0], 4)

    def test_pre_outcome_failure_backfill_rejects_ambiguous_reports(self):
        cases = (
            (51, "$ nice -n 15 pytest\nExit 1\nRuntimeError: timed out\n"),
            (52, "$ nice -n 15 pytest\nExit 1\n32 passed in 2.0s\n"),
            (53, "$ nice -n 15 pytest\nExit 0\n1 failed in 2.0s\n"),
            (54, "Exit 1\n1 failed in 2.0s\n"),
            (55, "$ nice -n 15 pytest\nExit unknown\n1 failed in 2.0s\n"),
            (56, "$ nice -n 15 pytest\nExit 1\n2 skipped in 2.0s\n"),
            (57, "$ nice -n 15 pytest\nExit 1\nno pytest summary\n"),
        )
        for ident, result in cases:
            self.conn.execute(
                "INSERT INTO jobs VALUES (?,?,3,'','queued','old-start','old-finish',?)",
                (ident, run_history.KIND, result))
        run_history.import_last_only(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT count(*) FROM job_runs WHERE job_id BETWEEN 51 AND 57").fetchone()[0], 0)

    def test_unparseable_is_unknown_not_success(self):
        x=run_history.parse_result("RuntimeError: timed out")
        self.assertIsNone(x["passed"])
        self.assertIsNone(x["duration_ms"])

    def test_one_row_per_attempt_and_fixed_kind(self):
        data=dict(job_id=5,attempt=1,kind=run_history.KIND,status="done",
                  started="2026-10-16T09:00:00Z",finished="2026-10-16T09:00:02Z",
                  result="32 passed in 1.33s",revision="a"*40,signature="b"*64)
        run_history.capture(self.conn,**data)
        run_history.capture(self.conn,**data)
        run_history.capture(self.conn,**{**data,"job_id":7,"kind":"system"})
        self.assertEqual(self.conn.execute("SELECT count(*) FROM job_runs").fetchone()[0],1)
        row=self.conn.execute("SELECT * FROM job_runs").fetchone()
        self.assertEqual(row["passed"],32)
        self.assertEqual(row["duration_ms"],1330)
        self.assertEqual(row["provenance"],"measured")

    def test_legacy_only_last_outcome_not_all_attempts(self):
        self.conn.execute("""INSERT INTO jobs VALUES
             (6,?,?,?,'queued','2026-10-14','2026-10-15',?)""",
             (run_history.KIND,3,"done","32 passed in 2.69s"))
        run_history.import_last_only(self.conn)
        run_history.import_last_only(self.conn)
        x=self.conn.execute("SELECT * FROM job_runs").fetchone()
        self.assertEqual(x["attempt"],3)
        self.assertEqual(x["provenance"],"legacy_last")
        self.assertEqual(x["git_revision"],"")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM job_runs").fetchone()[0],1)

if __name__=="__main__":
    unittest.main()
