"""Opt-in real verifier + owner database integration; no provider or delivery.

Run from a reviewed clean checkout with a fresh private HOME, without any
production runtime or credentials:
    JOTASKS_ACTUAL_CORRECTION_E2E=1 python3 -B -m unittest discover \
        -s tests -p test_correction_actual_e2e.py -v

The unchanged pinned gate must provide the sandbox. An opted-in test fails
if the actual gate is unavailable, rather than silently accepting a mock.
Ordinary regression does not opt in (e.g. restricted CI namespaces).
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ai_software as ai
import codex_jobs as owner
import intervals_ci_contract as baseline
import intervals_functional as gate
import jotasks as j
import software_change_approval_b1 as approval


BROKEN = "def merge_intervals(intervals): return []"
STILL_BROKEN = "def merge_intervals(intervals): return intervals"
FIXED = """def merge_intervals(intervals):
    if type(intervals) is not list or len(intervals) > 128:
        raise ValueError()
    for item in intervals:
        if type(item) is not list or len(item) != 2:
            raise ValueError()
        a, b = item
        if type(a) is not int or type(b) is not int or not -1000000 <= a <= b <= 1000000:
            raise ValueError()
    result = []
    for a, b in sorted(intervals):
        if result and a <= result[-1][1] + 1:
            result[-1][1] = max(result[-1][1], b)
        else:
            result.append([a, b])
    return result
"""


@unittest.skipUnless(os.environ.get("JOTASKS_ACTUAL_CORRECTION_E2E") == "1",
                     "explicit local sandbox integration opt-in required")
class ActualCorrectionE2E(unittest.TestCase):
    def setUp(self):
        self.assertNotEqual(os.getuid(), 0)
        self.assertIsNone(j.RUNNER_OWNER)
        self.assertIsNone(j.APP_SERVER_RUNTIME)
        self.assertIsNone(j.INTERVALS_DELIVERY_RUNTIME)
        self.assertIsNone(j.DELIVERY_RUNTIME)
        root = Path(self.enterContext(tempfile.TemporaryDirectory(
            prefix="jotasks-actual-correction-")))
        self.enterContext(patch.multiple(j, DATA=root/"data", DB=root/"data/jobs.sqlite3",
            CFG=root/"cfg", CONF=root/"cfg/config.json", BOOT=root/"cfg/pair"))
        self.scratch = root/"scratch"
        self.scratch.mkdir(mode=0o700)
        j.init()
        self.assertFalse(j.read_conf()["github_enabled"])
        self.parent = baseline.BASELINE_SHA
        # Fixed test-only clock and key, never a real credential or operator grant.
        self.stamp = 200

    def prepare(self, source):
        task = owner.Task("1"*32, self.parent, kind=ai.KIND)
        job = j.queue_codex_task(task)
        req = ai.request(task.request_id, task.parent_sha)
        original = ai.candidate(json.dumps(dict(task_id=task.request_id,
            parent_sha=self.parent, spec_sha256=req["spec_sha256"],
            path=ai.PATH, content=BROKEN)), req)
        rejected = gate.run(original, task_id=task.request_id,
                            parent_sha=self.parent, scratch_root=self.scratch)
        self.assertEqual(rejected.get("functional_tests"), "FAILED", rejected)
        self.assertEqual(rejected["functional_reason"], "FUNCTIONAL_TEST_REJECTED")
        evidence = {k:v for k,v in original.items() if k not in
                    ("schema", "phase", "hardware_action")}
        evidence.update(rejected)
        with j.db() as conn:
            owner._finish(conn, job, "VALIDATION_REQUIRED",
                "APPSERVER_RESULT_REQUIRES_VALIDATION", j.now(), **evidence)
            self.assertIsNotNone(owner.register_correction_draft(conn, job, j.now()))
        with j.db() as conn:
            draft = owner.registered_correction_draft(conn, job)
            initial = tuple(conn.execute("SELECT status,attempts,result FROM jobs WHERE id=?",
                                        (job,)).fetchone())
        key = b"x"*32
        consent = dict(schema=approval.CORRECTION_SCHEMA, action=approval.CORRECTION_ACTION,
            approval_id="f"*32, operator_id="jo-operator-local-operator", job_id=job,
            request_id=task.request_id, draft_sha256=draft["draft_sha256"],
            base_sha=self.parent, max_attempts=1, issued_at=100, expires_at=400)
        consent["mac_sha256"] = hmac.new(key, json.dumps(consent, sort_keys=True,
            separators=(",", ":"), ensure_ascii=True).encode("ascii"),
            hashlib.sha256).hexdigest()
        with j.db() as conn:
            audit = owner.consume_correction_consent(conn, job_id=job,
                private_receipt=consent, trusted_parent_sha=self.parent,
                trusted_operator_id="jo-operator-local-operator", trusted_now=self.stamp,
                trusted_key=key)
        self.assertFalse(audit["execution_authorized"])
        self.assertEqual(audit["repair_iterations_authorized"], 0)
        with j.db() as conn:
            plan = owner.prepare_correction_plan(conn, job_id=job,
                trusted_parent_sha=self.parent, trusted_now=self.stamp)
        self.assertEqual(plan["execution_attempts_authorized"], 0)
        reply = dict(plan_sha256=plan["plan_sha256"], task_id=plan["candidate_request_id"],
            parent_sha=self.parent, spec_sha256=plan["spec_sha256"], path=ai.PATH,
            content=source)
        with j.db() as conn:
            stored = owner.store_manual_correction_candidate(conn, job_id=job,
                raw=json.dumps(reply), trusted_parent_sha=self.parent, trusted_now=self.stamp)
        self.assertEqual(stored["decision"], "STORED_PENDING_SEPARATE_VALIDATION")
        j.init(recover_running=True)
        self.assertFalse(j.run_next())
        return job, initial

    def validate(self, job):
        return owner.validate_manual_correction(j.db, job_id=job,
            trusted_parent_sha=self.parent, clock=lambda:self.stamp,
            scratch_root=self.scratch)

    def verify_durable(self, job, initial, result):
        j.init(recover_running=True)
        with j.db() as conn:
            stored = conn.execute("SELECT state,receipt FROM codex_correction_validation "
                                  "WHERE job_id=?", (job,)).fetchone()
            self.assertEqual(stored["state"], result["state"])
            self.assertEqual(json.loads(stored["receipt"]), result)
            self.assertEqual(tuple(conn.execute("SELECT status,attempts,result FROM jobs WHERE id=?",
                                               (job,)).fetchone()), initial)
            for table in ("jobs", "codex_correction_drafts", "codex_correction_consents",
                          "codex_correction_candidates", "codex_correction_validation"):
                self.assertEqual(conn.execute("SELECT count(*) FROM "+table).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT count(*) FROM codex_external_grants").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT attempts FROM codex_correction_drafts").fetchone()[0], 0)
            self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")
        with self.assertRaisesRegex(ValueError, "CORRECTION_VALIDATION_ALREADY_CLAIMED"):
            self.validate(job)
        self.assertFalse(j.run_next())
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_actual_corrected_fixture_passes_and_delivery_stays_blocked(self):
        job, initial = self.prepare(FIXED)
        result = self.validate(job)
        self.assertEqual(result["state"], "PASSED", result)
        self.assertEqual(result["functional_receipt"]["cases"], 157)
        self.assertFalse(result["execution_authorized"])
        self.verify_durable(job, initial, result)
        with j.db() as conn:
            before = list(conn.iterdump())
            preview = owner.correction_delivery_preview(conn, job_id=job,
                trusted_parent_sha=self.parent, trusted_now=self.stamp)
            self.assertEqual(preview["functional_cases"], 157)
            self.assertEqual(preview["decision"],
                "BLOCKED_MANUAL_ORIGIN_AND_SEPARATE_DELIVERY_AUTHORITY")
            self.assertFalse(preview["delivery_authorized"])
            self.assertEqual(preview["exact_head_ci"], "NOT_RUN")
            self.assertEqual(before, list(conn.iterdump()))

    def test_actual_failed_correction_is_terminal_and_not_deliverable(self):
        job, initial = self.prepare(STILL_BROKEN)
        result = self.validate(job)
        self.assertEqual(result["state"], "FAILED", result)
        self.assertFalse(result["functional_receipt"]["functional_pass"])
        self.verify_durable(job, initial, result)
        with j.db() as conn:
            with self.assertRaisesRegex(ValueError, "CORRECTION_DELIVERY_VALIDATION_UNAVAILABLE"):
                owner.correction_delivery_preview(conn, job_id=job,
                    trusted_parent_sha=self.parent, trusted_now=self.stamp)
