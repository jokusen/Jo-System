"""PR-A2 real worker regression: entirely isolated temp SQLite and mocked commands."""
import json
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jotasks
import jocontrol_workflow as wf


class PersistentWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.patcher = patch.multiple(
            jotasks, DATA=root / "data", DB=root / "data" / "jobs.sqlite3",
            CFG=root / "cfg", CONF=root / "cfg" / "config.json",
            BOOT=root / "cfg" / "pairing-code.txt"
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        jotasks.init()

    @staticmethod
    def good(args, **kwargs):
        assert kwargs == {"timeout": 6, "required_success": True}
        data = {
            "uptime": "up 1 day, 3 hours\n",
            "free": "              total        used        free\nMem:          31Gi         5Gi        26Gi\n",
            "uname": "7.0.0-38-generic\n",
            "systemctl": "active\n",
            "ss": "State Recv-Q Send-Q Local Address:Port Peer Address:Port\nLISTEN 0 128 127.0.0.1:8782 0.0.0.0:*\n",
            "df": "Filesystem Size Used Avail Use% Mounted on\n/dev/nvme0n1p2 128G 42G 86G 33% /\n",
        }[args[0]]
        return "$ " + " ".join(args) + "\nExit 0\n" + data

    def add(self, **kwargs):
        return jotasks.add_job(wf.KIND, **kwargs)

    def db_records(self, job):
        with jotasks.db() as conn:
            run = conn.execute("SELECT * FROM jocontrol_runs WHERE job_id=?", (job,)).fetchone()
            steps = conn.execute(
                "SELECT * FROM jocontrol_steps WHERE job_id=? ORDER BY step_index", (job,)
            ).fetchall()
        return dict(run) if run else None, [dict(x) for x in steps]

    def job(self, job_id):
        return next(x for x in jotasks.list_jobs() if x["id"] == job_id)

    def test_happy_path_three_verified_durable_steps_and_one_report(self):
        job = self.add(origin="github", source_ref="github:9901")
        calls = []
        def fake(args, **kw):
            calls.append(args)
            return self.good(args, **kw)
        with patch.object(jotasks, "cmd", side_effect=fake):
            self.assertTrue(jotasks.run_next())
        self.assertEqual(self.job(job)["status"], "done")
        report = json.loads(self.job(job)["result"])
        self.assertEqual(report["summary"], {"verified": 3, "total": 3})
        self.assertEqual(report["hardware_action"], "NONE")
        self.assertEqual([x["kind"] for x in report["steps"]], ["system", "services", "disks"])
        self.assertEqual(len(calls), 8)
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "done")
        self.assertEqual(run["source_ref"], "github:9901")
        self.assertEqual(run["plan_sha256"], wf.PLAN_SHA256)
        self.assertEqual([x["state"] for x in steps], ["done"] * 3)
        self.assertTrue(all(len(x["evidence_sha256"]) == 64 for x in steps))
        self.assertNotIn("127.0.0.1", self.job(job)["result"])
        self.assertNotIn("/dev/", self.job(job)["result"])

    def test_executor_is_exact_static_allowlist_no_shell_or_smart(self):
        cmds = [args for _, step in wf.STEPS for args in step]
        self.assertEqual(len(cmds), 8)
        self.assertEqual({v[0] for v in cmds},
                         {"uptime", "free", "uname", "systemctl", "ss", "df"})
        self.assertEqual(cmds[-1], ("df", "-h", "/"))
        self.assertFalse(any("/dev/" in arg or "/media/" in arg for cmd in cmds for arg in cmd))
        self.assertNotIn("bash", str(cmds))
        self.assertNotIn("smartctl", str(cmds))
        self.assertNotIn("find", [c[0] for c in cmds])

    def test_fail_early_never_execute_later_steps(self):
        job = self.add()
        calls = []
        def fail(args, **kw):
            calls.append(args)
            if args[0] == "systemctl":
                raise RuntimeError("PRIVATE_TOKEN_MARKER")
            return self.good(args, **kw)
        with patch.object(jotasks, "cmd", side_effect=fail):
            self.assertTrue(jotasks.run_next())
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.job(job)["status"], "failed")
        self.assertNotIn("PRIVATE_TOKEN_MARKER", self.job(job)["result"])
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "failed")
        self.assertEqual(run["reason_code"], "EXECUTION_FAILED")
        self.assertEqual([s["state"] for s in steps], ["verified", "failed", "blocked"])

    def test_nonzero_exit_fails_closed(self):
        job = self.add()
        with patch.object(jotasks, "cmd", return_value="$ uptime -p\nExit 1\nError"):
            jotasks.run_next()
        self.assertEqual(self.db_records(job)[0]["reason_code"], "EXIT_OR_PROVENANCE_INVALID")

    def test_oversized_result_fails_closed(self):
        job = self.add()
        with patch.object(jotasks, "cmd", return_value="$ uptime -p\nExit 0\n" + "X" * 15000):
            jotasks.run_next()
        self.assertEqual(self.db_records(job)[0]["reason_code"], "INVALID_RESULT")

    def test_missing_result_structure_fails_closed(self):
        job = self.add()
        with patch.object(jotasks, "cmd", return_value="$ uptime -p\nExit 0\nOK"):
            jotasks.run_next()
        self.assertEqual(self.db_records(job)[0]["reason_code"], "UPTIME_INVALID")

    def test_replay_refused_even_when_previous_workflow_successful(self):
        job = self.add()
        with patch.object(jotasks, "cmd", side_effect=self.good):
            jotasks.run_next()
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='queued' WHERE id=?", (job,))
        with patch.object(jotasks, "cmd", side_effect=AssertionError("REPLAY")) as cmd:
            jotasks.run_next()
        self.assertEqual(cmd.call_count, 0)
        self.assertEqual(self.job(job)["status"], "failed")
        self.assertEqual(self.db_records(job)[0]["state"], "done")

    def test_interrupted_command_not_repeated_after_restart(self):
        job = self.add()
        called = []
        def crash(args, **kw):
            called.append(args)
            if len(called) == 4:
                raise SystemExit("simulate killed worker")
            return self.good(args, **kw)
        with patch.object(jotasks, "cmd", side_effect=crash):
            with self.assertRaises(SystemExit):
                jotasks.run_next()
        self.assertEqual(self.job(job)["status"], "running")
        jotasks.init(recover_running=True)
        self.assertEqual(self.job(job)["status"], "failed")
        self.assertEqual(self.job(job)["attempts"], 1)
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "blocked")
        self.assertEqual(run["reason_code"], "INTERRUPTED_UNCERTAIN")
        self.assertEqual([s["state"] for s in steps], ["verified", "blocked", "blocked"])
        self.assertFalse(jotasks.run_next())

    def test_crash_after_verified_last_step_blocks_without_replay(self):
        job = self.add()
        with patch.object(jotasks, "cmd", side_effect=self.good):
            with patch.object(wf, "finalize", side_effect=SystemExit("crash before job commit")):
                with self.assertRaises(SystemExit):
                    jotasks.run_next()
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "verified")
        self.assertEqual([s["state"] for s in steps], ["verified"] * 3)
        self.assertEqual(self.job(job)["status"], "running")
        jotasks.init(recover_running=True)
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "blocked")
        self.assertEqual(run["reason_code"], "INTERRUPTED_UNCERTAIN")
        self.assertEqual(self.job(job)["status"], "failed")
        self.assertEqual([s["state"] for s in steps], ["verified"] * 3)
        self.assertFalse(jotasks.run_next())

    def test_rollback_when_finalization_transaction_interrupted(self):
        job = self.add()
        # Simulate abrupt termination after finalization SQL but before the
        # enclosing parent job transaction can commit.
        with patch.object(jotasks, "cmd", side_effect=self.good):
            with patch.object(jotasks.run_history, "capture",
                              side_effect=SystemExit("crash before transaction commit")):
                with self.assertRaises(SystemExit):
                    jotasks.run_next()
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "verified")
        self.assertEqual([s["state"] for s in steps], ["verified"] * 3)
        self.assertEqual(self.job(job)["status"], "running")
        jotasks.init(recover_running=True)
        self.assertEqual(self.db_records(job)[0]["state"], "blocked")
        self.assertEqual(self.job(job)["status"], "failed")
        self.assertFalse(jotasks.run_next())

    def test_crash_between_claim_and_first_step_has_durable_audit(self):
        job = self.add()
        with patch.object(wf, "execute", side_effect=SystemExit("crash just after claim")):
            with self.assertRaises(SystemExit):
                jotasks.run_next()
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "gated")
        self.assertEqual([s["state"] for s in steps], ["queued"] * 3)
        jotasks.init(recover_running=True)
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "blocked")
        self.assertEqual([s["state"] for s in steps], ["blocked"] * 3)
        self.assertEqual(self.job(job)["status"], "failed")
        self.assertFalse(jotasks.run_next())

    def test_real_runner_rejects_truncation_before_proof_is_verified(self):
        from types import SimpleNamespace
        job = self.add()
        huge = SimpleNamespace(returncode=0, stdout="up 1 day\n" + ("Z" * 18000), stderr="")
        with patch.object(jotasks.subprocess, "run", return_value=huge):
            jotasks.run_next()
        run, steps = self.db_records(job)
        self.assertEqual(run["reason_code"], "EXECUTION_FAILED")
        self.assertEqual([s["state"] for s in steps], ["failed", "blocked", "blocked"])
        self.assertEqual(self.job(job)["status"], "failed")

    def test_sqlite_audit_failure_reaches_worker_recovery_instead_of_marking_done(self):
        from sqlite3 import OperationalError
        job = self.add(origin="github", source_ref="github:9921")
        with patch.object(wf, "_transition", side_effect=OperationalError("SQLITE_FULL")):
            with patch.object(jotasks, "cmd", side_effect=self.good) as command:
                with self.assertRaises(OperationalError):
                    jotasks.run_next()
        self.assertEqual(command.call_count, 0)
        # Failed writes must never yield a terminal jobs row while the
        # workflow audit remains gated, running or otherwise uncertain.
        self.assertEqual(self.job(job)["status"], "running")
        self.assertEqual(self.db_records(job)[0]["state"], "gated")
        with jotasks.db() as conn:
            wf.recover_abandoned(conn, jotasks.now())
        self.assertEqual(self.job(job)["status"], "failed")
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "blocked")
        self.assertEqual([step["state"] for step in steps], ["blocked"] * 3)
        self.assertFalse(jotasks.run_next())

    def test_sqlite_failure_record_error_never_becomes_normal_job_failure(self):
        from sqlite3 import OperationalError
        job = self.add()
        # Even a failure inside the error-reporting path is not a normal
        # command failure: it must reach the worker's database recovery gate.
        original = wf._transition
        def broken(db_open, job_id, index, before, after, now_fn, **extra):
            if before == "running" and after == "verified":
                raise OperationalError("failure audit write interrupted")
            return original(db_open, job_id, index, before, after, now_fn, **extra)
        with patch.object(wf, "_transition", side_effect=broken):
            with patch.object(jotasks, "cmd", side_effect=self.good):
                with self.assertRaises(OperationalError):
                    jotasks.run_next()
        self.assertEqual(self.job(job)["status"], "running")
        run, steps = self.db_records(job)
        self.assertEqual(run["state"], "running")
        self.assertEqual(steps[0]["state"], "running")
        with jotasks.db() as conn:
            wf.recover_abandoned(conn, jotasks.now())
        self.assertEqual(self.db_records(job)[0]["state"], "blocked")
        self.assertEqual(self.job(job)["status"], "failed")

    def test_worker_recovers_after_final_commit_db_error_without_restarting(self):
        job = self.add()
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='running',attempts=1 WHERE id=?", (job,))
            wf.prepare(conn, job, jotasks.now())
            conn.execute("UPDATE jocontrol_runs SET state='verified' WHERE job_id=?", (job,))
            conn.execute("UPDATE jocontrol_steps SET state='verified' WHERE job_id=?", (job,))
        class StopAfter:
            def __init__(self):
                self.count = 0
            def wait(self, delay):
                self.count += 1
                return self.count >= 3
        from sqlite3 import OperationalError
        def failure_then_verify(*args):
            if calls.call_count == 1:
                raise OperationalError("SQLITE_FULL test")
            # A2 must have been recovered before the worker tries another job.
            self.assertEqual(self.job(job)["status"], "failed")
            return False
        with patch.object(jotasks, "run_next", side_effect=failure_then_verify) as calls:
            with patch.object(jotasks, "poll_github"):
                with patch.object(jotasks, "sync_github"):
                    jotasks.worker(StopAfter())
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(self.db_records(job)[0]["state"], "blocked")
        self.assertEqual(self.job(job)["last_outcome"], "failed")
        self.assertFalse(jotasks.run_next())

    def test_duplicate_source_ref_only_one_parent(self):
        first = self.add(origin="github", source_ref="github:9902")
        second = self.add(origin="github", source_ref="github:9902")
        self.assertEqual(first, second)
        with patch.object(jotasks, "cmd", side_effect=self.good):
            jotasks.run_next()
        run, steps = self.db_records(first)
        self.assertEqual(len(steps), 3)
        self.assertEqual(run["state"], "done")

    def test_repeat_rejected_including_legacy_repeat_record(self):
        with self.assertRaises(ValueError):
            self.add(repeat_seconds=3600)
        job = self.add()
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET repeat_seconds=3600 WHERE id=?", (job,))
        with patch.object(jotasks, "cmd", side_effect=AssertionError("NO RUN")):
            jotasks.run_next()
        self.assertEqual(self.job(job)["status"], "failed")
        self.assertFalse(jotasks.run_next())

    def test_plan_revision_change_midrun_blocks_next_step(self):
        job = self.add()
        def tamper(args, **kw):
            result = self.good(args, **kw)
            if args[0] == "uname":
                with jotasks.db() as conn:
                    conn.execute("UPDATE jocontrol_runs SET plan_revision='wrong' WHERE job_id=?", (job,))
            return result
        with patch.object(jotasks, "cmd", side_effect=tamper) as calls:
            jotasks.run_next()
        self.assertEqual(calls.call_count, 3)
        self.assertEqual(self.db_records(job)[0]["reason_code"], "PLAN_OR_STATE_CHANGED")
        self.assertEqual(self.job(job)["status"], "failed")

    def test_scope_step_rewrite_midrun_blocks_next_step(self):
        job = self.add()
        def tamper(args, **kw):
            result = self.good(args, **kw)
            if args[0] == "uname":
                with jotasks.db() as conn:
                    conn.execute("""UPDATE jocontrol_steps SET step_kind='shell'
                                    WHERE job_id=? AND step_index=2""", (job,))
            return result
        with patch.object(jotasks, "cmd", side_effect=tamper) as calls:
            jotasks.run_next()
        self.assertEqual(calls.call_count, 3)
        self.assertEqual(self.db_records(job)[0]["reason_code"], "PLAN_OR_STATE_CHANGED")

    def test_strict_service_state_validated_not_only_exit(self):
        job = self.add()
        def inactive(args, **kw):
            if args[0] == "systemctl":
                return "$ " + " ".join(args) + "\nExit 0\ninactive\n"
            return self.good(args, **kw)
        with patch.object(jotasks, "cmd", side_effect=inactive) as calls:
            jotasks.run_next()
        self.assertEqual(calls.call_count, 4)
        self.assertEqual(self.db_records(job)[0]["reason_code"], "SERVICE_NOT_ACTIVE")

    def test_no_other_jobs_or_hardware_triggered(self):
        job = self.add()
        with patch.object(jotasks, "cmd", side_effect=self.good):
            jotasks.run_next()
        with jotasks.db() as conn:
            jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.assertEqual(jobs, 1)
        self.assertEqual(self.job(job)["attempts"], 1)


if __name__ == "__main__":
    unittest.main()
