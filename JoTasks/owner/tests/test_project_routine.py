"""Drive a fixed routine through HTTPS, the real owner daemon and user systemd."""
import json
import secrets
import subprocess
import sys
import time
import unittest

import jotasks
import test_project_development as owner_fixture
import test_project_remote as remote_fixture


@unittest.skipUnless(owner_fixture.SYSTEMD.is_socket() and owner_fixture.CODEX.is_file(),
                     "local systemd and installed Codex sandbox required")
class RoutineTests(unittest.TestCase):
    def setUp(self):
        self.http = remote_fixture.RemoteTests("test_only_auth_typed_submission_reaches_owner")
        self.addCleanup(self.http.doCleanups)
        self.http.setUp()
        self.fixture = self.http.fixture
        self.fixture.owner_stack.close()
        config = json.loads(self.fixture.config.read_text())
        config["projects"] = {
            "alpha": {"root": str(self.fixture.root), "routine": "fixed-software-test-v1"},
        }
        self.fixture.config.write_text(json.dumps(config))
        self.fixture.root.joinpath("project-check.py").write_text(
            "from pathlib import Path\nPath('unexpected-execution').touch()\nraise SystemExit(17)\n"
        )
        self.service = None
        self.addCleanup(self.stop_service)

    def start_service(self):
        # The HTTPS fixture points at this real owner via its temporary worker socket.
        # The child starts its normal daemon and worker, bound to loopback only.
        bootstrap = """
from pathlib import Path
import sys
import control
import jotasks

root = Path(sys.argv[1])
jotasks.DATA, jotasks.CFG = root / 'data', root / 'config'
jotasks.DB = jotasks.DATA / 'jobs.sqlite3'
jotasks.CONF, jotasks.BOOT = jotasks.CFG / 'config.json', jotasks.CFG / 'boot.txt'
jotasks.TLS_CRT, jotasks.TLS_KEY = root / 'tls-cert', root / 'tls-key'
control.WORKER_SOCKET = jotasks.DATA / 'worker.sock'
jotasks.PORT = 0
jotasks.serve('127.0.0.1')
"""
        self.log = self.fixture.path / "service.log"
        with self.log.open("w") as output:
            self.service = subprocess.Popen(
                [sys.executable, "-B", "-c", bootstrap, str(self.fixture.path)],
                cwd=jotasks.ROOT, stdout=output, stderr=subprocess.STDOUT,
            )
        self.wait_for(lambda: "JoTasks HTTPS on" in self.log.read_text())

    def stop_service(self):
        if self.service is not None:
            self.service.terminate()
            try:
                self.service.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.service.kill()
                self.service.wait(timeout=5)
                self.fail("isolated owner did not stop")
            finally:
                self.service = None

    def wait_for(self, probe, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and self.service.poll() is None:
            result = probe()
            if result:
                return result
            time.sleep(0.05)
        self.fail("isolated owner deadline or unexpected exit")

    def job_rows(self):
        with jotasks.db() as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT id,status,attempts,result FROM jobs ORDER BY id"
            )]

    def test_single_activation_automatic_runs_audit_and_persistent_revoke(self):
        self.start_service()
        self.assertEqual(self.http.post()[0], 409)
        self.assertEqual(self.fixture.activate(), 1)
        payload = {"project": "alpha", "request_id": secrets.token_hex(16)}
        self.assertEqual(self.http.post({**payload, "routine": "install"})[0], 400)
        self.assertFalse(self.fixture.queue(command="/usr/bin/false")["ok"])
        first, second = self.http.post(payload), self.http.post()
        self.assertEqual((first[0], second[0]), (201, 201))
        self.assertEqual(self.http.post(payload)[0], 409)
        job_ids = [first[1]["id"], second[1]["id"]]
        expected = [(job_id, "done", 1, "DONE") for job_id in job_ids]
        self.wait_for(lambda: self.job_rows() == expected)
        self.assertFalse(self.fixture.root.joinpath("unexpected-execution").exists())
        events = self.fixture.entries()
        self.assertEqual(sum(row["event"] == "activate" for row in events), 1)
        for job_id in job_ids:
            receipt = [(row["event"], row["outcome"]) for row in events if row["job_id"] == job_id]
            for pair in (("decision", "allowed"), ("start", "authorized"),
                         ("stop_confirmed", "done"), ("result", "done")):
                self.assertIn(pair, receipt)
        self.assertTrue(any(row["outcome"] == "request_consumed" for row in events))
        self.assertTrue(any(row["outcome"] == "policy_fields" for row in events))

        revoke = self.fixture.send("revoke", self.fixture.operator, generation=1)
        self.assertEqual(revoke, {"ok": True, "result": {"generation": 2}})
        self.assertFalse(self.fixture.queue()["ok"])
        previous_pid = self.service.pid
        self.stop_service()
        self.start_service()
        self.assertNotEqual(self.service.pid, previous_pid)
        self.assertEqual(self.http.post()[0], 409)
        self.assertFalse(self.fixture.send("activate", self.fixture.operator, generation=1)["ok"])
        self.assertEqual(self.job_rows(), expected)
        self.assertEqual(sum(row["event"] == "revoke" for row in self.fixture.entries()), 1)
        with jotasks.db() as conn:
            self.assertEqual(tuple(conn.execute(
                "SELECT generation,active FROM project_development_permissions WHERE project='alpha'"
            ).fetchone()), (2, 0))
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        print("operator interventions: activate=1 automatic jobs=0 revoke=1", flush=True)

    def test_worktree_replacement_is_denied_until_fresh_authorization(self):
        self.start_service()
        self.assertEqual(self.fixture.activate(), 1)
        self.fixture.root.rename(self.fixture.path / "original-alpha")
        self.fixture.root.mkdir(mode=0o700)
        self.assertEqual(self.http.post()[0], 409)
        self.assertEqual(self.job_rows(), [])
        self.assertTrue(any(row["outcome"] == "routine_denied" for row in self.fixture.entries()))

        self.stop_service()
        self.start_service()
        self.assertEqual(self.http.post()[0], 409)
        self.assertFalse(self.fixture.send("activate", self.fixture.operator, generation=1)["ok"])
        self.assertEqual(self.job_rows(), [])

    def test_different_legacy_grant_does_not_authorize_the_fixed_test(self):
        fixed_config = self.fixture.config.read_text()
        config = json.loads(fixed_config)
        config["projects"]["alpha"] = str(self.fixture.root)
        self.fixture.config.write_text(json.dumps(config))
        self.start_service()
        self.assertEqual(self.fixture.activate(), 1)
        self.stop_service()

        self.fixture.config.write_text(fixed_config)
        self.start_service()
        self.assertEqual(self.http.post()[0], 409)
        self.assertEqual(self.job_rows(), [])
        self.assertTrue(any(row["outcome"] == "routine_denied" for row in self.fixture.entries()))

    def test_claim_rechecks_the_worktree_after_admission(self):
        # Use the existing owner loop entry directly to fix the order of these events.
        self.fixture.start_owner()
        self.assertEqual(self.fixture.activate(), 1)
        status, response = self.http.post()
        self.assertEqual(status, 201)
        self.fixture.root.rename(self.fixture.path / "original-alpha")
        self.fixture.root.mkdir(mode=0o700)
        self.assertTrue(jotasks.run_next())
        self.assertEqual(self.job_rows(), [(response["id"], "cancelled", 0, "START_DENIED")])
        receipt = [row for row in self.fixture.entries() if row["job_id"] == response["id"]]
        self.assertEqual([(row["event"], row["outcome"]) for row in receipt],
                         [("decision", "allowed"), ("decision", "start_denied")])

    def test_repeatable_cases_use_fresh_grants_and_verified_cleanup(self):
        from pathlib import Path
        import os

        config = json.loads(self.fixture.config.read_text())
        config["projects"]["alpha"]["routine"] = "repeatable-software-tests-v1"
        self.fixture.config.write_text(json.dumps(config))
        self.start_service()

        def submit(case, value):
            return self.http.post({"project": "alpha", "request_id": secrets.token_hex(16),
                                   "case": case, "value": value})

        self.assertEqual(submit("check", 1)[0], 409)
        self.assertEqual(self.fixture.activate(), 1)
        self.assertEqual(submit("root", 1)[0], 400)
        self.assertEqual(submit("repair", True)[0], 400)
        self.assertFalse(self.fixture.queue(case="repair", value=0, command="sudo")["ok"])
        ids = []
        for case, value, result in (("check", 1, "DONE"), ("repair", 0, "REPAIRED"), ("check", 1, "DONE")):
            status, job = submit(case, value)
            self.assertEqual(status, 201)
            job_id = job["id"]
            ids.append(job_id)
            self.wait_for(lambda: (job_id, "done", 1, result) in self.job_rows())

        with jotasks.db() as conn:
            records = conn.execute("SELECT unit,retry_id FROM project_development_jobs ORDER BY job_id").fetchall()
            self.assertEqual(len(records), 3)
            self.assertEqual(len({row[0] for row in records}), 3)
            self.assertIsNotNone(records[1][1])
            self.assertIsNone(records[0][1])
            self.assertIsNone(records[2][1])
            for unit, _ in records:
                self.assertFalse(Path(f"/run/user/{os.getuid()}", unit.removesuffix(".service")).exists())
        events = self.fixture.entries()
        self.assertEqual(sum(row["event"] == "activate" for row in events), 1)
        repair = [row["event"] for row in events if row["job_id"] == ids[1]]
        self.assertIn("fixture_mismatch", repair)
        self.assertIn("retry_verified", repair)
        self.assertEqual(sum(row["event"] == "scratch_absent" for row in events), 3)
        self.assertFalse(self.fixture.root.joinpath("unexpected-execution").exists())
        self.assertTrue(self.fixture.send("revoke", self.fixture.operator, generation=1)["ok"])
        self.stop_service()
        self.start_service()
        self.assertFalse(self.fixture.queue(case="check", value=1)["ok"])
        print("repeatable tests: one activation, three jobs, one bounded retry, zero job prompts")

    def test_repeatable_queue_stops_overflow_replay_and_revoked_start(self):
        config = json.loads(self.fixture.config.read_text())
        config["projects"]["alpha"]["routine"] = "repeatable-software-tests-v1"
        self.fixture.config.write_text(json.dumps(config))
        self.fixture.start_owner()
        self.assertEqual(self.fixture.activate(), 1)
        request = secrets.token_hex(16)
        self.assertTrue(self.fixture.queue(request_id=request, case="check", value=1)["ok"])
        self.assertFalse(self.fixture.queue(request_id=request, case="check", value=1)["ok"])
        for _ in range(2):
            self.assertTrue(self.fixture.queue(case="repair", value=0)["ok"])
        self.assertFalse(self.fixture.queue(case="repair", value=0)["ok"])
        events = {row["outcome"] for row in self.fixture.entries()}
        self.assertTrue({"request_consumed", "routine_queue_limit"} <= events)
        self.assertTrue(self.fixture.send("revoke", self.fixture.operator, generation=1)["ok"])
        self.assertFalse(jotasks.run_next())
        self.assertEqual([(status, attempts) for _, status, attempts, _ in self.job_rows()],
                         [("cancelled", 0)] * 3)
