"""PR-A3: selectable fixed workflow contracts; no host commands or devices."""
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jotasks
import jocontrol_workflow as wf


class StaticPlansA3Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        patcher = patch.multiple(
            jotasks, DATA=root / "data", DB=root / "data" / "jobs.sqlite3",
            CFG=root / "cfg", CONF=root / "cfg" / "config.json",
            BOOT=root / "cfg" / "pairing-code.txt"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        jotasks.init()

    @staticmethod
    def good(argv, **kw):
        assert kw == {"timeout": 6, "required_success": True}
        outputs = {
            "uptime": "up 1 day, 3 hours\n",
            "free": "             total used free\nMem:         31Gi 5Gi 26Gi\n",
            "uname": "7.0.0-38-generic\n",
            "systemctl": "active\n",
            "ss": "State Recv-Q Send-Q Local Address:Port Peer Address:Port\nLISTEN 0 128 127.0.0.1:8782 0.0.0.0:*\n",
            "df": "Filesystem Size Used Avail Use% Mounted on\n/dev/nvme0n1p3 128G 42G 86G 33% /\n",
        }
        return "$ " + " ".join(argv) + "\nExit 0\n" + outputs[argv[0]]

    def job(self, jid):
        return next(j for j in jotasks.list_jobs() if j["id"] == jid)

    def records(self, jid):
        with jotasks.db() as db:
            run = db.execute(
                "SELECT * FROM jocontrol_runs WHERE job_id=?", (jid,)
            ).fetchone()
            rows = db.execute(
                "SELECT * FROM jocontrol_steps WHERE job_id=? ORDER BY step_index",
                (jid,)
            ).fetchall()
        return dict(run) if run else None, [dict(x) for x in rows]

    def run_kind(self, kind, **kwargs):
        jid = jotasks.add_job(kind, **kwargs)
        calls = []
        def fake(argv, **kw):
            calls.append(tuple(argv))
            return self.good(argv, **kw)
        with patch.object(jotasks, "cmd", side_effect=fake):
            self.assertTrue(jotasks.run_next())
        return jid, calls

    def test_service_template_only_four_commands(self):
        jid, calls = self.run_kind(wf.SERVICE_KIND, origin="github", source_ref="github:33001")
        self.assertEqual(calls, list(wf.SERVICE_STEPS[0][1]))
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.job(jid)["status"], "done")
        report = json.loads(self.job(jid)["result"])
        self.assertEqual(report["schema"], "jocontrol-workflow-a3-v1")
        self.assertEqual(report["plan_kind"], wf.SERVICE_KIND)
        self.assertEqual(report["summary"], {"verified": 1, "total": 1})
        self.assertEqual([x["kind"] for x in report["steps"]], ["services"])
        self.assertEqual(report["hardware_action"], "NONE")
        run, steps = self.records(jid)
        self.assertEqual(run["plan_revision"], "a3-fixed-service-health-v1")
        self.assertEqual(run["state"], "done")
        self.assertEqual([x["state"] for x in steps], ["done"])
        self.assertEqual(run["source_ref"], "github:33001")
        self.assertNotIn("127.0.0.1", self.job(jid)["result"])

    def test_capacity_template_only_system_and_root_df(self):
        jid, calls = self.run_kind(wf.CAPACITY_KIND)
        expected = list(wf.STEPS[0][1]) + list(wf.STEPS[2][1])
        self.assertEqual(calls, expected)
        self.assertEqual(calls[-1], ("df", "-h", "/"))
        self.assertNotIn("systemctl", [cmd[0] for cmd in calls])
        self.assertEqual(self.job(jid)["status"], "done")
        report = json.loads(self.job(jid)["result"])
        self.assertEqual(report["plan_kind"], wf.CAPACITY_KIND)
        self.assertEqual(report["summary"], {"verified": 2, "total": 2})
        self.assertEqual([x["kind"] for x in report["steps"]], ["system", "disks"])
        self.assertEqual(report["hardware_action"], "NONE")
        run, steps = self.records(jid)
        self.assertEqual(run["state"], "done")
        self.assertEqual([x["state"] for x in steps], ["done", "done"])
        self.assertEqual(run["plan_sha256"], wf._hash_plan(wf.CAPACITY_STEPS))
        self.assertNotIn("/dev/", self.job(jid)["result"])

    def test_existing_a2_plan_hash_and_result_contract_preserved(self):
        self.assertEqual(wf.REVISION, "a2-fixed-system-services-df-v1")
        self.assertEqual(
            wf.PLAN_SHA256,
            "a628005b9f402a2e5f8e20f1f43f2bf4c3317234fd9ab79ba2946b81087bc37a"
        )
        jid, calls = self.run_kind(wf.KIND)
        self.assertEqual(len(calls), 8)
        report = json.loads(self.job(jid)["result"])
        self.assertEqual(report["schema"], "jocontrol-workflow-a2-v1")
        self.assertNotIn("plan_kind", report)
        self.assertEqual(report["summary"], {"verified": 3, "total": 3})
        self.assertEqual(self.records(jid)[0]["plan_sha256"], wf.PLAN_SHA256)

    def test_exactly_three_developer_defined_plans_no_dynamic_commands(self):
        self.assertEqual(set(wf.WORKFLOW_KINDS), {
            wf.KIND, wf.SERVICE_KIND, wf.CAPACITY_KIND
        })
        self.assertEqual(set(wf.WORKFLOW_KINDS) & set(jotasks.KINDS), set(wf.WORKFLOW_KINDS))
        allowed = {"uptime", "free", "uname", "systemctl", "ss", "df"}
        for kind, (revision, steps, digest) in wf.PLANS.items():
            self.assertEqual(digest, wf._hash_plan(steps))
            self.assertTrue(revision)
            self.assertGreaterEqual(len(steps), 1)
            for _, commands in steps:
                for cmd in commands:
                    self.assertIsInstance(cmd, tuple)
                    self.assertIn(cmd[0], allowed)
                    self.assertNotIn(cmd[0], {"sudo", "sh", "bash", "smartctl", "find", "du", "dd"})
        with self.assertRaises(ValueError):
            jotasks.add_job("bash")
        with self.assertRaises(ValueError):
            jotasks.add_job("safe_anything_custom")

    def test_all_templates_reject_repeating_jobs(self):
        for kind in wf.WORKFLOW_KINDS:
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError):
                    jotasks.add_job(kind, repeat_seconds=3600)
        with jotasks.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_duplicate_issue_is_idempotent(self):
        jid = jotasks.add_job(wf.SERVICE_KIND, origin="github", source_ref="github:33002")
        second = jotasks.add_job(wf.SERVICE_KIND, origin="github", source_ref="github:33002")
        self.assertEqual(jid, second)
        with patch.object(jotasks, "cmd", side_effect=self.good):
            jotasks.run_next()
        self.assertEqual(self.job(jid)["attempts"], 1)
        with jotasks.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)

    def test_service_bad_state_fails_without_accepting_result(self):
        jid = jotasks.add_job(wf.SERVICE_KIND)
        def bad(argv, **kw):
            if argv[0] == "systemctl":
                return "$ " + " ".join(argv) + "\nExit 0\ninactive\n"
            return self.good(argv, **kw)
        with patch.object(jotasks, "cmd", side_effect=bad) as calls:
            jotasks.run_next()
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(self.job(jid)["status"], "failed")
        run, steps = self.records(jid)
        self.assertEqual(run["reason_code"], "SERVICE_NOT_ACTIVE")
        self.assertEqual([x["state"] for x in steps], ["failed"])

    def test_capacity_first_step_bad_output_blocks_disk_check(self):
        jid = jotasks.add_job(wf.CAPACITY_KIND)
        with patch.object(jotasks, "cmd", return_value="$ uptime -p\nExit 0\nbad") as calls:
            jotasks.run_next()
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(self.records(jid)[0]["reason_code"], "UPTIME_INVALID")
        self.assertEqual([x["state"] for x in self.records(jid)[1]], ["failed", "blocked"])

    def test_plan_hash_changed_midrun_blocks_later_steps(self):
        jid = jotasks.add_job(wf.CAPACITY_KIND)
        def tamper(argv, **kw):
            result = self.good(argv, **kw)
            if argv[0] == "uname":
                with jotasks.db() as db:
                    db.execute(
                        "UPDATE jocontrol_runs SET plan_sha256='bad' WHERE job_id=?", (jid,)
                    )
            return result
        with patch.object(jotasks, "cmd", side_effect=tamper) as calls:
            jotasks.run_next()
        self.assertEqual(calls.call_count, 3)
        self.assertEqual(self.job(jid)["status"], "failed")
        self.assertEqual(self.records(jid)[0]["reason_code"], "PLAN_OR_STATE_CHANGED")

    def test_new_plan_crash_after_first_step_never_replays(self):
        jid = jotasks.add_job(wf.CAPACITY_KIND)
        calls = []
        def fake(argv, **kw):
            calls.append(argv)
            if len(calls) == 4:
                raise SystemExit("interrupted")
            return self.good(argv, **kw)
        with patch.object(jotasks, "cmd", side_effect=fake):
            with self.assertRaises(SystemExit):
                jotasks.run_next()
        self.assertEqual(self.job(jid)["status"], "running")
        jotasks.init(recover_running=True)
        self.assertEqual(self.job(jid)["status"], "failed")
        run, steps = self.records(jid)
        self.assertEqual(run["state"], "blocked")
        self.assertEqual([x["state"] for x in steps], ["verified", "blocked"])
        self.assertFalse(jotasks.run_next())

    def test_new_plan_crash_between_claim_and_execute(self):
        jid = jotasks.add_job(wf.SERVICE_KIND)
        with patch.object(wf, "execute", side_effect=SystemExit("crash")):
            with self.assertRaises(SystemExit):
                jotasks.run_next()
        self.assertEqual(self.records(jid)[0]["state"], "gated")
        jotasks.init(recover_running=True)
        run, steps = self.records(jid)
        self.assertEqual(run["state"], "blocked")
        self.assertEqual([x["state"] for x in steps], ["blocked"])
        self.assertEqual(self.job(jid)["status"], "failed")

    def test_unknown_kind_never_allocated_or_executed(self):
        self.assertNotIn("safe_custom_plan_v1", jotasks.KINDS)
        with self.assertRaises(wf.WorkflowFailure):
            wf._plan("safe_custom_plan_v1")

    def test_new_plan_legacy_requeued_parent_cannot_run_twice(self):
        jid, _ = self.run_kind(wf.CAPACITY_KIND)
        with jotasks.db() as db:
            db.execute("UPDATE jobs SET status='queued' WHERE id=?", (jid,))
        with patch.object(jotasks, "cmd", side_effect=AssertionError("replay")) as mock:
            jotasks.run_next()
        self.assertEqual(mock.call_count, 0)
        self.assertEqual(self.job(jid)["status"], "failed")
        self.assertEqual(self.records(jid)[0]["state"], "done")

    def test_new_plan_stays_readonly_from_github_title(self):
        jid = jotasks.add_job(wf.SERVICE_KIND, title="; rm -rf /", origin="github", source_ref="github:33003")
        with patch.object(jotasks, "cmd", side_effect=self.good) as mocked:
            jotasks.run_next()
        self.assertEqual(mocked.call_count, 4)
        self.assertEqual(self.job(jid)["status"], "done")
        self.assertNotIn("rm", self.job(jid)["result"])

    def test_new_plan_sqlite_error_propagates_for_worker_recovery(self):
        jid = jotasks.add_job(wf.SERVICE_KIND)
        with patch.object(wf, "_transition", side_effect=sqlite3.OperationalError("SQLITE_FULL")):
            with patch.object(jotasks, "cmd", side_effect=AssertionError("never dispatch")) as mocked:
                with self.assertRaises(sqlite3.OperationalError):
                    jotasks.run_next()
        self.assertEqual(mocked.call_count, 0)
        self.assertEqual(self.records(jid)[0]["state"], "gated")
        with jotasks.db() as db:
            wf.recover_abandoned(db, jotasks.now())
        self.assertEqual(self.records(jid)[0]["state"], "blocked")
        self.assertEqual(self.job(jid)["status"], "failed")


if __name__ == "__main__":
    unittest.main()
