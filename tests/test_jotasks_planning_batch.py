"""Synthetic-only regression tests for single-slot JoControl planning.

No real DB, disk, worker, network, credentials, hardware, or cloud calls.
"""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from JoTasks.resource_policy import ExternalBudget, HostSnapshot, JobSpec
from JoTasks.planning_batch import plan_batch, recovery_advice


class BatchPlannerTests(unittest.TestCase):
    def setUp(self):
        self.host = HostSnapshot(8, 8192, 0.4, True, "inactive")
        self.specs = {
            "system": JobSpec("diagnostic", ram_mib=128),
            "disks": JobSpec("diagnostic", ram_mib=128, io_heavy=True),
            "cpu_test": JobSpec("test", cpu_threads=2, ram_mib=1024,
                                io_heavy=True),
            "analysis": JobSpec("analysis", expected_local_seconds=3600,
                                external_ok=True, data_class="sanitized",
                                estimated_external_eur=0.25),
            "private_analysis": JobSpec("analysis", expected_local_seconds=3600,
                                        external_ok=True, data_class="private",
                                        estimated_external_eur=0.25),
        }

    def run_plan(self, rows, host=None, budget=None):
        return plan_batch(rows, self.host if host is None else host, self.specs,
                          now_seconds=100, budget=budget or ExternalBudget())

    def test_priority_and_one_local_slot(self):
        rows = [(1, "system", 30, "queued", 0),
                (2, "system", 90, "queued", 0),
                (3, "system", 50, "queued", 0)]
        out = self.run_plan(rows)
        self.assertEqual([x["job_id"] for x in out], [2, 3, 1])
        self.assertEqual([x["recommendation"] for x in out],
                         ["local", "defer", "defer"])

    def test_running_job_occupies_slot(self):
        out = self.run_plan([(1, "system", 20, "running", 0),
                             (2, "system", 80, "queued", 0)])
        self.assertEqual([x["recommendation"] for x in out], ["defer", "defer"])
        self.assertIn("bereits", out[0]["reason"])

    def test_paused_future_do_not_reserve(self):
        out = self.run_plan([(1, "system", 99, "paused", 0),
                             (2, "system", 90, "queued", 200),
                             (3, "system", 20, "queued", 0)])
        self.assertEqual(next(x for x in out if x["job_id"] == 3)
                         ["recommendation"], "local")

    def test_unknown_kind_fails_closed(self):
        out = self.run_plan([(1, "shell", 99, "queued", 0),
                             (2, "system", 20, "queued", 0)])
        self.assertEqual([x["recommendation"] for x in out],
                         ["blocked", "local"])

    def test_default_host_unverified(self):
        host = HostSnapshot(8, 8192, 0.4)
        out = self.run_plan([(1, "system", 50, "queued", 0)], host)
        self.assertEqual(out[0]["recommendation"], "defer")

    def test_rescue_active_or_unknown_blocks_io(self):
        for state in ("active", "unknown"):
            with self.subTest(state=state):
                host = HostSnapshot(8, 8192, 0.4, True, state)
                out = self.run_plan([(1, "disks", 50, "queued", 0)], host)
                self.assertEqual(out[0]["recommendation"], "defer")

    def test_no_external_without_explicit_budget(self):
        out = self.run_plan([(1, "analysis", 50, "queued", 0)])
        self.assertEqual(out[0]["recommendation"], "defer")

    def test_external_is_candidate_only(self):
        budget = ExternalBudget(True, "openai_api", 2.0, 0.5)
        out = self.run_plan([(1, "analysis", 50, "queued", 0)], budget=budget)
        self.assertEqual(out[0]["recommendation"], "external_candidate")
        self.assertEqual(set(out[0]), {"job_id", "kind", "priority", "status",
                                       "recommendation", "reason"})

    def test_private_data_never_external(self):
        budget = ExternalBudget(True, "openai_api", 2.0, 0.5)
        out = self.run_plan([(1, "private_analysis", 50, "queued", 0)],
                            budget=budget)
        self.assertEqual(out[0]["recommendation"], "defer")

    def test_no_over_budget(self):
        budget = ExternalBudget(True, "openai_api", 0.1, 0.2)
        out = self.run_plan([(1, "analysis", 50, "queued", 0)], budget=budget)
        self.assertEqual(out[0]["recommendation"], "defer")

    def test_metadata_rejection(self):
        invalid = [
            [(True, "system", 50, "queued", 0)],
            [(1, "system", True, "queued", 0)],
            [(1, "system", 101, "queued", 0)],
            [(1, "system", 50, "unknown", 0)],
            [(1, "system", 50, "queued", float("nan"))],
            [(1, "system", 50, "queued", 0),
             (1, "system", 50, "queued", 0)],
        ]
        for rows in invalid:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.run_plan(rows)

    def test_bound_batch_and_time(self):
        with self.assertRaises(ValueError):
            self.run_plan([(i + 1, "system", 50, "queued", 0)
                           for i in range(21)])
        with self.assertRaises(ValueError):
            plan_batch([], self.host, self.specs, now_seconds=float("inf"))

    def test_no_title_result_output(self):
        out = self.run_plan([(1, "system", 50, "queued", 0)])
        value = json.dumps(out)
        self.assertNotIn("result", value)
        self.assertNotIn("title", value)
        self.assertNotIn("token", value)


    def test_recovery_advice_uses_known_observation_and_never_grants(self):
        for reason, expected in (
                ("RATE_LIMITED","wait_capacity"),
                ("APPSERVER_FRESH_GRANT_REQUIRED","review_permission"),
                ("RESOURCE_LIMITER_UNAVAILABLE","inspect_environment"),
                ("FUNCTIONAL_TEST_REJECTED","prepare_correction"),
                ("OWNER_RESTART_NO_REPLAY","reconcile_evidence"),
                ("CI_TIMED_OUT","inspect_timeout"),
                ("CI_CANCELLED","inspect_ci"),
                ("CI_PENDING","observe_ci"),
                ("CI_CAUSE_UNKNOWN","inspect_ci"),
                ("<untrusted>","diagnose_unknown"), (None,"diagnose_unknown"),
                (["FUNCTIONAL_TEST_REJECTED"],"diagnose_unknown")):
            with self.subTest(reason=reason):
                advice=recovery_advice("paused",reason)
                self.assertEqual(advice["recommendation"],expected)
                self.assertFalse(advice["execution_authorized"])
                self.assertFalse(advice["retry_authorized"])
                self.assertNotIn("<untrusted>",json.dumps(advice))

    def test_recovery_never_plans_running_done_or_cancelled_job(self):
        for status in ("running","queued","done","cancelled",None,["paused"]):
            self.assertIsNone(recovery_advice(status,"FUNCTIONAL_TEST_REJECTED"))

    def test_repeated_recovery_is_pure_and_independent_local_slot_remains(self):
        a=recovery_advice("failed","FUNCTIONAL_TEST_REJECTED")
        a["retry_authorized"]=True
        for _ in range(100):
            self.assertFalse(recovery_advice("failed","FUNCTIONAL_TEST_REJECTED")["retry_authorized"])
        out=self.run_plan([(1,"system",99,"paused",0),(2,"system",20,"queued",0)])
        self.assertEqual(out[0]["recommendation"],"local")
        self.assertEqual(out[1]["recommendation"],"defer")


if __name__ == "__main__":
    unittest.main()
