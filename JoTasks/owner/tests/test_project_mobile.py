"""Use the existing TLS test fixture and the real JoTasks Owner socket."""
import http.client
import json
import secrets
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

import jocontrol_forms
import jotasks
import project_development
import project_mobile
import project_test_suite
import test_project_development as owner_fixture
import test_project_remote as remote_fixture

PAGE = "/development/project-permissions"
PASSWORD = "synthetic-project-reauth-2026"


class ProjectMobileTests(unittest.TestCase):
    def setUp(self):
        self.http = remote_fixture.RemoteTests("test_only_auth_typed_submission_reaches_owner")
        self.addCleanup(self.http.doCleanups)
        self.http.setUp()
        self.fixture_lock = patch.object(project_mobile, "_ATTEMPTS", [])
        self.fixture_lock.start()
        self.addCleanup(self.fixture_lock.stop)
        self.fixture = self.http.fixture
        self.fixture.owner_stack.close()
        config = json.loads(self.fixture.config.read_text())
        config["projects"]["alpha"] = {"root": str(self.fixture.root),
                                        "routine": project_development.FIXED_TEST}
        config["projects"]["beta"] = {"root": str(self.fixture.other),
                                       "routine": project_development.FIXED_TEST}
        self.mobile_key = secrets.token_hex(32)
        config["mobile_operator_sha256"] = self.fixture.digest(self.mobile_key)
        config["mobile_projects"] = ["alpha"]
        self.fixture.config.write_text(json.dumps(config))
        self.key = jotasks.CFG / "project-mobile-operator.key"
        self.key.write_text(self.mobile_key + "\n")
        self.key.chmod(0o600)
        jotasks.set_password(PASSWORD)
        self.fixture.start_owner()
        self.policy = jotasks._PROJECT_DEVELOPMENT.configuration.projects["alpha"].digest()

    def request(self, method="GET", fields=None, *, auth=True, origin="https://localhost:8782"):
        headers = {"Host": "localhost:8782", "Origin": origin}
        if auth:
            headers["Cookie"] = "jt_session=" + self.http.token
        body = None
        if fields is not None:
            body = urlencode(fields)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn = http.client.HTTPSConnection("localhost", self.http.port, context=self.http.tls, timeout=5)
        try:
            conn.request(method, PAGE, body, headers)
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def decision(self, **overrides):
        return {
            "csrf": jocontrol_forms.csrf_token(self.http.token), "project": "alpha",
            "op": "activate", "generation": "0", "policy": self.policy, "password": PASSWORD,
        } | overrides

    def test_mobile_grant_then_owner_queue_and_durable_revoke(self):
        status, page = self.request()
        self.assertEqual(status, 200)
        self.assertIn("alpha", page)
        for secret in (self.mobile_key, PASSWORD, str(self.fixture.root), "beta"):
            self.assertNotIn(secret, page)
        self.assertEqual(self.request("POST", self.decision())[0], 303)
        self.assertEqual(self.http.post()[0], 201)
        self.assertEqual(self.request("POST", self.decision(op="revoke", generation="1"))[0], 303)
        self.fixture.owner_stack.close()
        self.fixture.start_owner()
        self.assertEqual(self.http.post()[0], 409)
        with jotasks.db() as conn:
            self.assertEqual(project_development.project_state(conn, "alpha")[:2], (2, 0))
            self.assertEqual(conn.execute("SELECT status FROM jobs").fetchall()[0][0], "cancelled")
        audit = json.dumps(self.fixture.entries())
        self.assertNotIn(self.mobile_key, audit)
        self.assertNotIn(PASSWORD, audit)

    def test_authentication_scope_replay_and_operator_separation(self):
        self.assertEqual(self.request(auth=False)[0], 401)
        self.assertEqual(self.request("POST", self.decision(), origin="https://untrusted.invalid")[0], 403)
        self.assertEqual(self.request("POST", self.decision(csrf="0" * 64))[0], 403)
        self.assertEqual(self.request("POST", self.decision(password="wrong-password"))[0], 401)
        self.assertEqual(self.request("POST", self.decision(policy="0" * 64))[0], 409)
        beta = jotasks._PROJECT_DEVELOPMENT.configuration.projects["beta"].digest()
        self.assertEqual(self.request("POST", self.decision(project="beta", policy=beta))[0], 409)
        self.assertFalse(self.fixture.send("activate", self.mobile_key, generation=0)["ok"])
        self.assertFalse(self.fixture.send("mobile_activate", self.fixture.submitter,
                                           generation=0, policy=self.policy)["ok"])
        self.assertEqual(self.request("POST", self.decision())[0], 303)
        self.assertEqual(self.request("POST", self.decision())[0], 409)

    def test_missing_or_untrusted_mobile_server_key_fails_closed(self):
        self.key.chmod(0o644)
        self.assertEqual(self.request()[0], 503)
        self.assertEqual(self.request("POST", self.decision())[0], 503)
        self.assertEqual(self.http.post()[0], 409)

    def test_mobile_page_explains_scope_and_shows_the_current_action(self):
        status, page = self.request()
        self.assertEqual(status, 200)
        self.assertIn("Projektfreigaben", page)
        self.assertIn("JoTasks-Passwort", page)
        self.assertIn("ohne weitere Bestätigung", page)
        self.assertIn("Routine freigeben", page)
        self.assertNotIn("Freigabe widerrufen", page)
        self.assertEqual(self.request("POST", self.decision())[0], 303)
        status, page = self.request()
        self.assertEqual(status, 200)
        self.assertIn("Freigabe hinterlegt", page)
        self.assertIn("Freigabe widerrufen", page)
        self.assertIn("Wartende Aufträge", page)
        self.assertNotIn("Routine freigeben", page)

    def test_mobile_revoke_closes_gate_if_audit_insert_fails(self):
        self.assertEqual(self.request("POST", self.decision())[0], 303)
        self.assertEqual(self.http.post()[0], 201)
        with jotasks.db() as conn:
            conn.execute("""CREATE TRIGGER mobile_audit_fault BEFORE INSERT ON project_development_audit
                 BEGIN SELECT RAISE(FAIL,'synthetic'); END""")
        # A failed receipt is reported as unavailable. The separate denial
        # must have committed and no queued work may start in the meantime.
        self.assertEqual(self.request("POST", self.decision(op="revoke", generation="1"))[0], 503)
        with jotasks.db() as conn:
            self.assertEqual(project_development.project_state(conn, "alpha")[:2], (2, 0))
            conn.execute("DROP TRIGGER mobile_audit_fault")
        self.fixture.owner_stack.close()
        self.fixture.start_owner()
        self.assertFalse(jotasks.run_next())
        self.assertEqual(self.http.post()[0], 409)
        self.assertTrue(any(event["outcome"] == "audit_recovered" for event in self.fixture.entries()))

    @unittest.skipUnless(owner_fixture.SYSTEMD.is_socket(), "local systemd user manager required")
    def test_mobile_grant_covers_two_automatic_cases_and_verified_cleanup(self):
        self.fixture.owner_stack.close()
        config = json.loads(self.fixture.config.read_text())
        config["projects"]["alpha"]["routine"] = project_test_suite.PROFILE
        self.fixture.config.write_text(json.dumps(config))
        self.fixture.start_owner()
        self.policy = jotasks._PROJECT_DEVELOPMENT.configuration.projects["alpha"].digest()
        self.assertEqual(self.request("POST", self.decision())[0], 303)
        expected = []
        for case, value, result in (("check", 1, "DONE"), ("repair", 0, "REPAIRED")):
            status, received = self.http.post({"project": "alpha", "request_id": secrets.token_hex(16),
                                               "case": case, "value": value})
            self.assertEqual(status, 201)
            self.assertTrue(jotasks.run_next())
            expected.append((received["id"], "done", result))
        with jotasks.db() as conn:
            self.assertEqual([tuple(row) for row in conn.execute(
                "SELECT id,status,result FROM jobs ORDER BY id")], expected)
            runs = [tuple(row) for row in conn.execute(
                "SELECT unit,retry_id FROM project_development_jobs ORDER BY job_id")]
        self.assertNotEqual(runs[0][0], runs[1][0])
        self.assertIsNotNone(runs[1][1])
        self.assertTrue(all(not project_test_suite.scratch_path(unit).exists() for unit, _ in runs))
        self.assertEqual(self.request("POST", self.decision(op="revoke", generation="1"))[0], 303)
        events = self.fixture.entries()
        self.assertEqual([e["event"] for e in events if e["outcome"] == "mobile_recorded"],
                         ["activate", "revoke"])
