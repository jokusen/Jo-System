"""Test the existing HTTPS handler and typed owner socket through real TLS."""
import http.client
import http.server
import json
import secrets
import ssl
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

import jotasks
import project_development
import test_project_development as owner_fixture

ROUTE = "/api/development/projects/queue"


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.fixture = owner_fixture.OwnerTests("test_policy_uses_only_trusted_local_roots_and_operator_key")
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.key = jotasks.CFG / "project-remote-submit.key"
        self.key.write_text(self.fixture.submitter + "\n")
        self.key.chmod(0o600)
        self.token = secrets.token_hex(16)
        patches = self.fixture.stack
        self.sessions = {self.token:time.time()+60}
        patches.enter_context(patch.object(jotasks, "SESSIONS", self.sessions))
        patches.enter_context(patch.object(jotasks, "DEVELOPMENT_QUEUE_ATTEMPTS", []))
        cert, key = self.fixture.path/"tls-cert", self.fixture.path/"tls-key"
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes",
                        "-keyout",str(key),"-out",str(cert),"-days","1",
                        "-subj","/CN=localhost","-addext","subjectAltName=DNS:localhost"],
                       capture_output=True, check=True)
        self.tls = ssl.create_default_context(cafile=str(cert))
        server = http.server.ThreadingHTTPServer(("127.0.0.1",0), jotasks.Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert,key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval":0.01})
        thread.start()
        def stop():
            server.shutdown()
            server.server_close()
            thread.join()
        self.addCleanup(stop)

    def post(self, payload=None, *, route=ROUTE, auth=True, origin="https://localhost:8782",
             body=None, content_type="application/json"):
        if payload is None:
            payload = {"project":"alpha","request_id":secrets.token_hex(16)}
        headers = {"Host":"localhost:8782","Origin":origin,"X-JoTasks":"1",
                   "Content-Type":content_type}
        if auth:
            headers["Cookie"] = "jt_session=" + self.token
        conn = http.client.HTTPSConnection("localhost",self.port,context=self.tls,timeout=5)
        try:
            conn.request("POST",route,body or json.dumps(payload),headers)
            response = conn.getresponse()
            return response.status,json.loads(response.read())
        finally:
            conn.close()

    def test_only_auth_typed_submission_reaches_owner(self):
        self.fixture.activate()
        self.assertEqual(self.post(auth=False)[0], 401)
        self.assertEqual(self.post(origin="https://invalid.example")[0], 403)
        self.assertEqual(self.post(content_type="text/plain")[0], 415)
        self.assertEqual(self.post(body='{"project":"alpha","project":"beta","request_id":"x"}')[0],400)
        for fields in ({"sandboxPolicy":{"type":"dangerFullAccess"}},{"cwd":str(self.fixture.other)},
                       {"op":"activate"},{"credential":self.fixture.operator},{"method":"thread/shellCommand"}):
            with self.subTest(fields=tuple(fields)):
                self.assertEqual(self.post({"project":"alpha","request_id":secrets.token_hex(16),**fields})[0],400)
        status, row = self.post()
        self.assertEqual(status,201)
        self.assertEqual(set(row),{"ok","id"})
        audit = self.fixture.entries()
        self.assertTrue(any(event["job_id"]==row["id"] and event["outcome"]=="allowed" for event in audit))
        self.assertNotIn(self.fixture.submitter, json.dumps(audit))
        self.assertNotIn(self.token, json.dumps(audit))

    def test_remote_path_disabled_for_missing_or_untrusted_credential(self):
        self.fixture.activate()
        self.key.chmod(0o644)
        self.assertEqual(self.post()[0],503)
        self.key.unlink()
        self.assertEqual(self.post()[0],503)
        self.assertEqual(len([x for x in self.fixture.entries() if x["job_id"]]),0)

    def test_alternate_paths_cannot_submit_or_replay_typed_job(self):
        self.fixture.activate()
        route_fields = {"kind":"project_development_check_v1","title":"","priority":50,
                        "repeat_seconds":0,"request_id":secrets.token_hex(16)}
        for route in ("/api/jobs","/api/development/queue","/command/exec","/thread/start",ROUTE+"?debug=1"):
            self.assertNotIn(self.post(route_fields,route=route)[0], (200,201))
        status,row = self.post()
        self.assertEqual(status, 201)
        self.assertEqual(self.post({},route=f"/api/jobs/{row['id']}/retry")[0],409)

    def test_revocation_and_audit_failure_are_enforced_over_https(self):
        self.fixture.activate()
        status, row = self.post()
        self.assertEqual(status,201)
        with jotasks.db() as conn:
            conn.execute("""CREATE TRIGGER remote_audit_fault BEFORE INSERT ON project_development_audit
                BEGIN SELECT RAISE(FAIL,'synthetic'); END""")
        self.assertEqual(self.post()[0],503)
        self.assertFalse(self.fixture.send("revoke",self.fixture.operator,generation=1)["ok"])
        with jotasks.db() as conn:
            conn.execute("DROP TRIGGER remote_audit_fault")
        self.fixture.owner_stack.close()
        self.fixture.stack.enter_context(patch.object(project_development,"boot_id",return_value="new-test-boot"))
        jotasks.init(recover_running=True)
        self.fixture.start_owner()
        self.assertEqual(self.post()[0],409)
        self.assertFalse(jotasks.run_next())
        self.assertTrue(any(item["event"]=="revoke" and item["outcome"]=="audit_recovered"
                            for item in self.fixture.entries()))
        with jotasks.db() as conn:
            self.assertEqual(conn.execute("SELECT status FROM jobs WHERE id=?",(row["id"],)).fetchone()[0],
                             "cancelled")

    def https_queue(self, project="alpha"):
        status, result = self.post({"project":project, "request_id":secrets.token_hex(16)})
        if status == 201:
            return {"ok":True, "result":{"job_id":result["id"]}}
        self.assertEqual(status, 409)
        return {"ok":False}

    @unittest.skipUnless(owner_fixture.SYSTEMD.is_socket() and owner_fixture.CODEX.is_file(),
                         "local systemd and native Codex binary required")
    def test_https_started_job_stops_its_child_on_local_revoke(self):
        self.fixture.queue = self.https_queue
        self.fixture.exercise_stop(audit_failure=False)
        self.assertEqual(self.post()[0], 409)

    @unittest.skipUnless(owner_fixture.SYSTEMD.is_socket() and owner_fixture.CODEX.is_file(),
                         "local systemd and native Codex binary required")
    def test_https_started_job_stops_its_child_on_audit_failure(self):
        self.fixture.queue = self.https_queue
        self.fixture.exercise_stop(audit_failure=True)
        self.assertEqual(self.post()[0], 409)

    @unittest.skipUnless(owner_fixture.SYSTEMD.is_socket() and owner_fixture.CODEX.is_file(),
                         "local systemd and native Codex binary required")
    def test_https_started_job_isolates_worktrees_and_owner_database(self):
        self.fixture.queue = self.https_queue
        self.fixture.test_live_success_audit_and_project_isolation_both_directions()
