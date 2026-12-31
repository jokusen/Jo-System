"""Browser-form ingress tests with the real owner and a temporary database."""
import http.cookies
import io
import json
from pathlib import Path
import re
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import codex_jobs
import jotasks


class DevelopmentFormsTests(unittest.TestCase):
    def setUp(self):
        # This test-only pseudo-host is NOT trusted by the deployed owner.
        self.enterContext(patch.object(
            jotasks, "TRUSTED_POST_HOSTS", jotasks.TRUSTED_POST_HOSTS | {"local"}))
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        data, cfg = Path(tmp) / "data", Path(tmp) / "cfg"
        for name, value in dict(DATA=data, CFG=cfg, DB=data / "jobs.sqlite3",
                                CONF=cfg / "config.json", BOOT=cfg / "pairing-code.txt",
                                SESSIONS={"owner": time.time() + 60},
                                DEVELOPMENT_QUEUE_ATTEMPTS=[]).items():
            self.enterContext(patch.object(jotasks, name, value))
        jotasks.init()
        # A real GitHub Draft-PR has a nonempty diff and distinct base/head.
        # Newly scoped work must be GitHub-bound at creation, not merely at CI.
        import jocontrol_handoff
        def current_pr(*args):
            self.assertEqual(args[:3], ("api", "--hostname", "github.com"))
            part = args[3].rsplit("/pulls/", 1)
            self.assertEqual(len(part), 2)
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({
                    "number": int(part[1]), "state":"open", "draft":True,
                    "head":{"sha":"b"*40,
                            "repo":{"full_name":"jo-reference-owner/JoTasks"}},
                    "base":{"sha":"a"*40, "ref":"feature/scoped-base",
                            "repo":{"full_name":"jo-reference-owner/JoTasks"}},
                }))
        self.enterContext(patch.object(jocontrol_handoff, "limited_gh",
                                       side_effect=current_pr))
        self.cookies = http.cookies.SimpleCookie("jt_session=owner")

    def request(self, path="/development", form=None, *, origin="https://local", use_cookies=True):
        h = object.__new__(jotasks.Handler)
        h.path = path
        raw = urlencode(form or {}).encode()
        h.headers = {"Host": "local", "Origin": origin,
                     "Content-Type": "application/x-www-form-urlencoded",
                     "Content-Length": str(len(raw))}
        if use_cookies:
            # Request cookies have no response attributes.
            h.headers["Cookie"] = "; ".join(f"{name}={m.coded_value}" for name, m in self.cookies.items())
        h.rfile, h.wfile = io.BytesIO(raw), io.BytesIO()
        statuses, headers = [], {}
        h.send_response = statuses.append
        h.send_header = headers.__setitem__
        h.end_headers = lambda: None
        (h.do_GET if form is None else h.do_POST)()
        if "Set-Cookie" in headers:
            new = http.cookies.SimpleCookie(headers["Set-Cookie"])
            for key, morsel in new.items():
                if morsel["max-age"] == "0":
                    self.cookies.pop(key, None)
                else:
                    self.cookies[key] = morsel
        return statuses[0], headers, h.wfile.getvalue().decode()

    def draft(self, kind="system", title="Probe", priority=50, repeat=0):
        status, _, page = self.request()
        self.assertEqual(status, 200)
        csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', page)
        self.assertIsNotNone(csrf)
        return dict(csrf=csrf[1], kind=kind, title=title, priority=priority, repeat_seconds=repeat)

    def prepare(self, **kwargs):
        form = self.draft(**kwargs)
        status, headers, _ = self.request("/development/prepare", form)
        self.assertEqual(status, 303)
        location = headers["Location"]
        request_id = location.rsplit("=", 1)[1]
        return location, dict(csrf=form["csrf"], request_id=request_id)

    def test_issue_preview_uses_existing_auth_csrf_rate_limit_and_never_queues(self):
        form = {"csrf": self.draft()["csrf"]}
        path = "/development/handoff/issue-preview"
        self.assertIn(path, self.request()[2])
        preview = {"candidate": None, "examined": 0, "eligible": 0}
        with patch.object(jotasks, "owner_preview_work_issue", return_value=preview) as call:
            self.assertEqual(self.request(path, form, use_cookies=False)[0], 401)
            self.assertEqual(self.request(path, form, origin="https://foreign")[0], 403)
            self.assertEqual(self.request(path, {"csrf": "bad"})[0], 403)
            self.assertEqual(self.request(path, form | {"command": "no"})[0], 400)
            call.assert_not_called()
            self.assertEqual(self.request(path, form)[0], 200)
            call.assert_called_once()
            with patch.object(jotasks, "_development_write_allowed", return_value=False):
                self.assertEqual(self.request(path, form)[0], 429)
            call.assert_called_once()
        self.assertEqual(jotasks.list_jobs(), [])

    def test_issue_preview_session_revoked_during_read(self):
        form = {"csrf": self.draft()["csrf"]}
        def revoked():
            jotasks.SESSIONS.clear()
            return {"candidate": None, "examined": 0, "eligible": 0}
        with patch.object(jotasks, "owner_preview_work_issue", side_effect=revoked):
            self.assertEqual(self.request("/development/handoff/issue-preview", form)[0], 401)
        self.assertEqual(jotasks.list_jobs(), [])

    def test_issue_registration_authenticated_end_to_end_and_no_execution(self):
        from test_work_issue_preview import issue, pull, fields, BASE
        import jocontrol_work_pilot as pilot
        import jocontrol_handoff
        item = issue(priority=70)
        branch = {"name":pilot.TARGET, "commit":{"sha":BASE}}
        csrf = self.draft()["csrf"]
        path = "/development/handoff/issue-register"
        form = fields(item) | {"csrf":csrf}
        with patch.object(jocontrol_handoff, "_read", side_effect=[branch,[item],[pull()],branch]):
            status, _, page = self.request("/development/handoff/issue-preview", {"csrf":csrf})
        self.assertEqual(status, 200)
        self.assertIn(path, page)
        self.assertIn(form["selection_sha256"], page)
        with patch.object(jocontrol_handoff, "_read") as read:
            self.assertEqual(self.request(path, form, use_cookies=False)[0],401)
            self.assertEqual(self.request(path, form, origin="https://foreign")[0],403)
            self.assertEqual(self.request(path, form | {"csrf":"bad"})[0],403)
            self.assertEqual(self.request(path, form | {"command":"no"})[0],400)
            read.assert_not_called()
        with patch.object(jocontrol_handoff, "_read", side_effect=[branch,item,pull(),branch]):
            status, headers, _ = self.request(path, form)
        self.assertEqual(status,303)
        req = pilot.issue_request_id(item["number"])
        self.assertEqual(headers["Location"],"/development?handoff="+req)
        jobs = jotasks.list_jobs()
        self.assertEqual(len(jobs),1)
        self.assertEqual(jobs[0]["status"],"paused")
        self.assertEqual(jobs[0]["priority"],70)
        self.assertFalse(jotasks.run_next())
        page = self.request(headers["Location"])[2]
        self.assertIn("Issue #10",page)
        self.assertIn("tests/test_example.py",page)
        with patch.object(jocontrol_handoff, "_read", side_effect=[branch,[item,issue(11)],[],branch]):
            status, _, page = self.request("/development/handoff/issue-preview", {"csrf":csrf})
        self.assertEqual(status,200)
        self.assertIn("Issue #11",page)
        self.assertNotIn("Issue #10",page)
        self.assertEqual(len(jotasks.list_jobs()),1)

    def test_work_event_readonly_ingress_and_session_recheck(self):
        req = "f"*32
        form = {"csrf":self.draft()["csrf"],"request_id":req}
        path = "/development/handoff/work-event"
        observed = {"decision":"EVENT_RECEIPT_UNCONFIRMED","work_head":"b"*40,
                    "trigger_candidates":[]}
        with patch.object(jotasks,"owner_observe_work_event",return_value=observed) as call:
            self.assertEqual(self.request(path,form,use_cookies=False)[0],401)
            self.assertEqual(self.request(path,form,origin="https://foreign")[0],403)
            self.assertEqual(self.request(path,form|{"csrf":"bad"})[0],403)
            self.assertEqual(self.request(path,form|{"execute":"yes"})[0],400)
            call.assert_not_called()
            self.assertEqual(self.request(path,form)[0],200)
            call.assert_called_once_with(req)
            with patch.object(jotasks,"_development_write_allowed",return_value=False):
                self.assertEqual(self.request(path,form)[0],429)
        def revoked(request_id):
            jotasks.SESSIONS.clear()
            return observed
        with patch.object(jotasks,"owner_observe_work_event",side_effect=revoked):
            self.assertEqual(self.request(path,form)[0],401)
        self.assertEqual(jotasks.list_jobs(),[])

    def test_review_never_queues_and_reload_replays_same_job(self):
        location, confirm = self.prepare()
        self.assertEqual(jotasks.list_jobs(), [])
        self.assertIn("Probe", self.request(location)[2])
        self.assertEqual(self.request("/development/confirm", confirm)[0], 303)
        self.assertIn("Auftrag #1 eingereiht", self.request(location)[2])
        self.assertEqual(self.request("/development/confirm", confirm)[0], 303)
        self.assertEqual(len(jotasks.list_jobs()), 1)

    def test_session_origin_and_csrf_are_required(self):
        form = self.draft()
        self.assertEqual(self.request("/development/prepare", form, use_cookies=False)[0], 401)
        for bad_origin in ("https://foreign", "", "null"):
            self.assertEqual(self.request("/development/prepare", form, origin=bad_origin)[0], 403)
        self.assertEqual(self.request("/development/prepare", {**form, "csrf": "wrong"})[0], 403)
        self.assertEqual(jotasks.list_jobs(), [])

    def test_rejects_unknown_action_and_nonfixed_software_template(self):
        for invalid in ({"kind": "custom"}, {"kind": "software_acceptance_v1"},
                        {"kind": "safe_system_overview_v1", "repeat_seconds": 86400},
                        {"command": "bash"}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.request("/development/prepare", self.draft() | invalid)[0], 400)
        self.assertEqual(jotasks.list_jobs(), [])

    def test_software_without_grant_stays_blocked(self):
        location, confirm = self.prepare(kind="software_acceptance_v1", title="")
        self.assertEqual(self.request("/development/confirm", confirm)[0], 400)
        self.assertIn("Bestätigung ausstehend", self.request(location)[2])
        self.assertEqual(jotasks.list_jobs(), [])

    def test_new_software_draft_is_blocked_while_prior_one_is_pending(self):
        form = self.draft(kind="software_acceptance_v1", title="")
        location, confirm = self.prepare(kind="software_acceptance_v1", title="")
        self.assertEqual(self.request("/development/prepare", form)[0], 409)
        self.assertIn(confirm["request_id"], self.request(location)[2])
        self.assertEqual(self.request("/development/dismiss", confirm)[0], 303)
        self.assertEqual(self.request("/development/confirm", confirm)[0], 400)
        self.assertEqual(jotasks.list_jobs(), [])

    def test_lost_software_response_recovers_receipt_even_after_grant_is_gone(self):
        location, confirm = self.prepare(kind="software_acceptance_v1", title="")
        owner = jotasks.route_control_job

        def accepted_then_disconnected(*args, source_ref, **kwargs):
            jotasks.queue_codex_task(codex_jobs.Task(confirm["request_id"], "a" * 40,
                                                    kind="local_software_smoke"))
            raise RuntimeError("lost response")

        with patch.object(jotasks, "route_control_job", accepted_then_disconnected):
            self.assertEqual(self.request("/development/confirm", confirm)[0], 503)
        self.assertIn("Auftrag #1 eingereiht", self.request(location)[2])
        with patch.object(jotasks, "route_control_job", wraps=owner) as route:
            self.assertEqual(self.request("/development/confirm", confirm)[0], 303)
            route.assert_not_called()
        self.assertEqual(len(jotasks.list_jobs()), 1)

    def test_browser_owner_worker_result_and_duplicate_confirmation(self):
        # Real owner form, persistent SQLite state and worker transition,
        # but a deterministic fixed result: no live host/device/model call.
        location, confirm = self.prepare(kind="system", title="JoControl Rundlauf")
        self.assertEqual(self.request("/development/confirm", confirm)[0], 303)
        queued = self.request("/development?filter=queued")[2]
        self.assertIn("JoControl Rundlauf", queued)
        self.assertIn("geplant", queued)
        self.assertIn("Keine Aufträge in dieser Ansicht.", self.request("/development?filter=done")[2])
        jobs = jotasks.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["source_ref"], "jocontrol:" + confirm["request_id"])

        with patch.object(jotasks, "run_job", return_value="FIXED_OFFLINE_RESULT") as fixed, \
             patch.object(jotasks, "RUNNER_OWNER", None), \
             patch.object(jotasks, "DELIVERY_RUNTIME", None), \
             patch.object(jotasks, "INTERVALS_DELIVERY_RUNTIME", None):
            self.assertTrue(jotasks.run_next())
        fixed.assert_called_once_with("system")
        jobs = jotasks.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["status"], "done")
        self.assertEqual(jobs[0]["last_outcome"], "done")
        self.assertEqual(jobs[0]["result"], "FIXED_OFFLINE_RESULT")
        done = self.request("/development?filter=done")[2]
        self.assertIn("JoControl Rundlauf", done)
        self.assertIn("FIXED_OFFLINE_RESULT", done)
        self.assertIn("Keine Aufträge in dieser Ansicht.", self.request("/development?filter=queued")[2])
        # Lost confirmation followed by a retry never queues another job.
        self.assertEqual(self.request("/development/confirm", confirm)[0], 303)
        self.assertEqual(len(jotasks.list_jobs()), 1)

    def test_manual_work_records_and_verifies_the_matching_draft_pr(self):
        form = dict(csrf=self.draft()["csrf"], request_id="a" * 32,
                    title="JoControl verbessert die Ergebnisanzeige", pr=48, parent="b" * 40)
        self.assertEqual(self.request("/development/handoff/start", form, origin="https://foreign")[0], 403)
        status, headers, _ = self.request("/development/handoff/start", form)
        self.assertEqual(status, 303)
        location = headers["Location"]
        self.assertEqual(self.request("/development/handoff/start", form)[0], 303)
        self.assertEqual(self.request("/development/handoff/start", form | {"pr": 49})[0], 409)
        self.assertEqual(len(jotasks.list_jobs()), 1)
        self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
        self.assertFalse(jotasks.run_next())
        page = self.request(location)[2]
        self.assertIn("JoTasks-Request: " + "a" * 32, page)
        self.assertIn('id="work-prompt"', page)
        self.assertIn('id="copy-work-prompt"', page)
        self.assertIn("b" * 40, page)
        self.assertIn("Wartet auf Rückmeldung aus der manuellen KI-Übergabe", self.request("/development?filter=queued")[2])

        head = "c" * 40
        pr = {"number": 48, "state": "open", "draft": True,
              "head": {"sha": head, "repo": {"full_name": "jo-reference-owner/JoTasks"}},
              "base": {"repo": {"full_name": "jo-reference-owner/JoTasks"}}}
        commit = {"sha": head, "parents": [{"sha": "b" * 40}],
                  "commit": {"message": "Improve display\n\nJoTasks-Request: " + "a" * 32}}
        run = {"id": 123, "event": "pull_request", "workflow_id": 990000000002,
               "path": ".github/workflows/regression.yml", "head_sha": head,
               "pull_requests": [{"number": 48, "head": {"sha": head}}],
               "run_attempt": 1, "status": "completed", "conclusion": "success"}
        resources = {"/pulls/48": pr, "/commits/" + head: commit, "/actions/runs/123": run,
                     "/actions/runs?head_sha=" + head + "&event=pull_request&per_page=50":
                         {"total_count": 1, "workflow_runs": [run]}}

        def github(*args):
            self.assertEqual(args[:3], ("api", "--hostname", "github.com"))
            key = args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            return SimpleNamespace(returncode=0, stdout=json.dumps(resources[key]))

        result = dict(csrf=form["csrf"], request_id=form["request_id"], head=head, run=123)
        # Start and result checks share the existing write limiter. Move its
        # window forward before testing the feedback phase.
        jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
        with patch.object(jotasks, "gh", side_effect=github):
            self.assertEqual(self.request("/development/handoff/check", result | {"head": "d" * 40})[0], 409)
            commit["commit"]["message"] = "Unrelated commit"
            self.assertEqual(self.request("/development/handoff/check", result)[0], 409)
            self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
            commit["commit"]["message"] += "\n\nJoTasks-Request: " + "a" * 32
            run["pull_requests"][0]["number"] = 49
            self.assertEqual(self.request("/development/handoff/check", result)[0], 409)
            run["pull_requests"][0]["number"] = 48
            run["conclusion"] = "failure"
            self.assertEqual(self.request("/development/handoff/check", result)[0], 303)
            failed_page = self.request(location)[2]
            self.assertIn("CI fehlgeschlagen", failed_page)
            self.assertIn("Quellcode bereits bestätigt.", failed_page)
            self.assertNotIn('id="work-prompt"', failed_page)
            self.assertNotIn('id="copy-work-prompt"', failed_page)
            self.assertIn('action="/development/handoff/auto-check"', failed_page)
            run["conclusion"] = "success"
            self.assertEqual(self.request("/development/handoff/check", result)[0], 303)
        page = self.request(location)[2]
        self.assertIn("CI bestanden", page)
        self.assertIn("Auftrag abgeschlossen.", page)
        self.assertNotIn('id="work-prompt"', page)
        self.assertNotIn('id="copy-work-prompt"', page)
        self.assertIn("https://github.com/jo-reference-owner/JoTasks/actions/runs/123", page)
        self.assertEqual(jotasks.list_jobs()[0]["status"], "done")
        self.assertIn("GitHub-CI bestanden", self.request("/development?filter=done")[2])

    def test_work_handoff_auto_finds_current_pr_and_latest_ci(self):
        form = dict(csrf=self.draft()["csrf"], request_id="d" * 32,
                    title="Lokalen JoControl-Test verbessern", pr=48, parent="b" * 40)
        status, headers, _ = self.request("/development/handoff/start", form)
        self.assertEqual(status, 303)
        location = headers["Location"]
        self.assertIn('action="/development/handoff/auto-check"', self.request(location)[2])
        head = "c" * 40
        pr = {"number": 48, "state": "open", "draft": True,
              "head": {"sha": head, "repo": {"full_name": "jo-reference-owner/JoTasks"}},
              "base": {"repo": {"full_name": "jo-reference-owner/JoTasks"}, "ref": "base", "sha": "e" * 40}}
        commit = {"sha": head, "parents": [{"sha": "b" * 40}],
                  "commit": {"message": "Change\n\nJoTasks-Request: " + "d" * 32}}
        base = {"event": "pull_request", "workflow_id": 990000000002,
                "path": ".github/workflows/regression.yml", "head_sha": head,
                "pull_requests": [{"number": 48, "head": {"sha": head}}],
                "run_attempt": 1, "status": "completed"}
        old = dict(base, id=123, conclusion="success")
        newest = dict(base, id=124, conclusion="failure")
        urls = {"/pulls/48": pr, "/commits/" + head: commit,
                "/actions/runs/123": old, "/actions/runs/124": newest,
                "/actions/runs?head_sha=" + head + "&event=pull_request&per_page=50":
                    {"total_count": 2, "workflow_runs": [old, newest]}}
        queried = []
        def github(*args):
            self.assertEqual(args[:3], ("api", "--hostname", "github.com"))
            key = args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            queried.append(key)
            return SimpleNamespace(returncode=0, stdout=json.dumps(urls[key]))

        fields = {"csrf": form["csrf"], "request_id": form["request_id"]}
        jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
        with patch.object(jotasks, "gh", side_effect=github):
            self.assertEqual(self.request("/development/handoff/auto-check", fields,
                                          origin="https://foreign")[0], 403)
            self.assertEqual(self.request("/development/handoff/auto-check",
                                          fields | {"head": head})[0], 400)
            self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
            # The newest matching run failed; older green evidence must not win.
            self.assertEqual(self.request("/development/handoff/auto-check", fields)[0], 303)
            self.assertIn("CI fehlgeschlagen", self.request(location)[2])
            self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
            self.assertIn("/actions/runs/124", queried)
            self.assertNotIn("/actions/runs/123", queried)
            # The manual fallback must obey the same latest-run rule.
            self.assertEqual(self.request("/development/handoff/check",
                                          fields | {"head": head, "run": 123})[0], 409)
            self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
            newest["conclusion"] = "success"
            self.assertEqual(self.request("/development/handoff/auto-check", fields)[0], 303)
            self.assertEqual(jotasks.list_jobs()[0]["status"], "done")
            self.assertIn("CI bestanden", self.request(location)[2])

    def test_work_handoff_auto_does_not_claim_an_unrelated_delivery(self):
        form = dict(csrf=self.draft()["csrf"], request_id="e" * 32,
                    title="Unbestätigter Codeauftrag", pr=48, parent="b" * 40)
        status, headers, _ = self.request("/development/handoff/start", form)
        self.assertEqual(status, 303)
        head = "c" * 40
        pr = {"number": 48, "state": "open", "draft": True,
              "head": {"sha": head, "repo": {"full_name": "jo-reference-owner/JoTasks"}},
              "base": {"repo": {"full_name": "jo-reference-owner/JoTasks"}, "ref": "base", "sha": "f" * 40}}
        commit = {"sha": head, "parents": [{"sha": "b" * 40}],
                  "commit": {"message": "Unrelated work"}}
        run = {"id": 125, "event": "pull_request", "workflow_id": 990000000002,
               "path": ".github/workflows/regression.yml", "head_sha": head,
               "pull_requests": [{"number": 48, "head": {"sha": head}}],
               "run_attempt": 1, "status": "completed", "conclusion": "success"}
        urls = {"/pulls/48": pr, "/commits/" + head: commit,
                "/actions/runs/125": run,
                "/actions/runs?head_sha=" + head + "&event=pull_request&per_page=50":
                    {"total_count": 1, "workflow_runs": [run]}}
        def github(*args):
            key = args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            return SimpleNamespace(returncode=0, stdout=json.dumps(urls[key]))
        fields = {"csrf": form["csrf"], "request_id": form["request_id"]}
        jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
        with patch.object(jotasks, "gh", side_effect=github):
            self.assertEqual(self.request("/development/handoff/auto-check", fields)[0], 409)
            self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
            commit["commit"]["message"] += "\n\nJoTasks-Request: " + "e" * 32
            run["pull_requests"][0]["number"] = 49
            self.assertEqual(self.request("/development/handoff/auto-check", fields)[0], 409)
            self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
            run["pull_requests"][0]["number"] = 48
            urls["/actions/runs?head_sha=" + head + "&event=pull_request&per_page=50"] = {"total_count": 0, "workflow_runs": []}
            self.assertEqual(self.request("/development/handoff/auto-check", fields)[0], 409)
            self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")

    def test_opt_in_background_work_watch_only_checks_newly_enrolled_jobs(self):
        import jocontrol_handoff
        csrf = self.draft()["csrf"]
        legacy = dict(csrf=csrf, request_id="a" * 32, title="Nicht überwachen",
                      pr=48, parent="b" * 40)
        watched = dict(csrf=csrf, request_id="d" * 32, title="GitHub automatisch",
                       pr=48, parent="b" * 40, monitor="on")
        self.assertEqual(self.request("/development/handoff/start", legacy)[0], 303)
        self.assertEqual(self.request("/development/handoff/start", watched)[0], 303)
        self.assertEqual(self.request("/development/handoff/start", watched)[0], 303)
        # Immutable opt-in: same request ID cannot toggle monitor after storing.
        self.assertEqual(self.request("/development/handoff/start",
                                      {k:v for k,v in watched.items() if k!="monitor"})[0], 409)
        with jotasks.db() as conn:
            old = jocontrol_handoff.load(conn, legacy["request_id"])
            new = jocontrol_handoff.load(conn, watched["request_id"])
        self.assertNotIn("monitor", old["record"])
        self.assertTrue(new["record"]["monitor"])
        self.assertIn("Überwachung: aktiv", self.request("/development?handoff=" +
                                                       watched["request_id"])[2])
        head = "c" * 40
        pr = {"number": 48, "state": "open", "draft": True,
              "head": {"sha": head, "repo": {"full_name": "jo-reference-owner/JoTasks"}},
              "base": {"repo": {"full_name": "jo-reference-owner/JoTasks"},
                       "sha": "e" * 40, "ref": "base"}}
        commit = {"sha": head, "parents": [{"sha": watched["parent"]}],
                  "commit": {"message": "Bound delivery\n\nJoTasks-Request: " +
                             watched["request_id"]}}
        run = {"id": 123, "event": "pull_request", "workflow_id": 990000000002,
               "path": ".github/workflows/regression.yml", "head_sha": head,
               "pull_requests": [{"number": 48, "head": {"sha": head}}],
               "run_attempt": 1, "status": "completed", "conclusion": "success"}
        urls = {"/pulls/48": pr, "/commits/" + head: commit,
                "/actions/runs/123": run,
                "/actions/runs?head_sha=" + head + "&event=pull_request&per_page=50":
                    {"total_count": 1, "workflow_runs": [run]}}
        requests = []
        def github(*args):
            key = args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            requests.append(key)
            return SimpleNamespace(returncode=0, stdout=json.dumps(urls[key]))
        # With only the old paused job eligible, no GitHub call.
        cursor = jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now(),
                                                 after_id=old["id"])
        self.assertEqual(cursor, new["id"])
        self.assertIn("/commits/" + head, requests)
        self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
        self.assertEqual(jotasks.list_jobs()[1]["status"], "done")
        before = len(requests)
        jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now(), after_id=0)
        self.assertEqual(len(requests), before)
        with jotasks.db() as conn:
            self.assertIsNone(jocontrol_handoff.load(conn, legacy["request_id"])["record"].get("proof"))

    def test_monitor_wraps_past_legacy_tail_without_empty_tick(self):
        import jocontrol_handoff as handoff
        records = []
        for i, watched in enumerate((True, True, False), start=1):
            req = str(i) * 32
            form = {"request_id":req,"title":"Synthetic handoff",
                    "pr":str(100+i),"parent":"b"*40}
            if watched:
                form["monitor"]="on"
            with jotasks.db() as conn:
                handoff.start(conn,form,jotasks.now())
                records.append(handoff.load(conn,req))
        calls = []
        def github(*args):
            calls.append(args[3])
            raise OSError("synthetic transport unavailable")
        cursor = 0
        for selected in (0,1,0,1):
            calls.clear()
            cursor = handoff.monitor_once(jotasks.db,github,jotasks.now(),after_id=cursor)
            self.assertEqual(cursor,records[selected]["id"])
            self.assertEqual(calls,["repos/jo-reference-owner/JoTasks/pulls/"+str(101+selected)])
        with jotasks.db() as conn:
            for i,original in enumerate(records,start=1):
                self.assertEqual(handoff.load(conn,str(i)*32),original)
            self.assertEqual(conn.execute("SELECT SUM(attempts) FROM jobs").fetchone()[0],0)

    def test_monitor_does_not_wrap_before_exhausting_bounded_page(self):
        import jocontrol_handoff as handoff
        with jotasks.db() as conn:
            req="a"*32
            handoff.start(conn,{"request_id":req,"title":"First watched","pr":"101",
                "parent":"b"*40,"monitor":"on"},jotasks.now())
            first=handoff.load(conn,req)["id"]
            for i in range(200):
                handoff.start(conn,{"request_id":format(i+256,"032x"),"title":"Legacy",
                    "pr":"102","parent":"b"*40},jotasks.now())
            req="b"*32
            handoff.start(conn,{"request_id":req,"title":"Last watched","pr":"103",
                "parent":"b"*40,"monitor":"on"},jotasks.now())
            last=handoff.load(conn,req)["id"]
        calls=[]
        def github(*args):
            calls.append(args[3])
            raise OSError("synthetic transport unavailable")
        cursor=handoff.monitor_once(jotasks.db,github,jotasks.now(),after_id=first)
        self.assertEqual(cursor,last-1)
        self.assertEqual(calls,[])
        cursor=handoff.monitor_once(jotasks.db,github,jotasks.now(),after_id=cursor)
        self.assertEqual(cursor,last)
        self.assertEqual(calls,["repos/jo-reference-owner/JoTasks/pulls/103"])
        calls.clear()
        cursor=handoff.monitor_once(jotasks.db,github,jotasks.now(),after_id=cursor)
        self.assertEqual(cursor,first)
        self.assertEqual(calls,["repos/jo-reference-owner/JoTasks/pulls/101"])

    def test_opt_in_monitor_stays_paused_on_unverified_or_changed_result(self):
        import jocontrol_handoff
        csrf = self.draft()["csrf"]
        watched = dict(csrf=csrf, request_id="e" * 32,
                       title="Neuer Work-Auftrag", pr=48, parent="b" * 40, monitor="on")
        self.assertEqual(self.request("/development/handoff/start", watched)[0], 303)
        calls = []
        def github(*args):
            calls.append(args)
            raise OSError("blocked")
        cursor = jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now())
        self.assertEqual(cursor, 1)
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
        with jotasks.db() as conn:
            row = jocontrol_handoff.load(conn, watched["request_id"])
            self.assertNotIn("proof", row["record"])

    def test_monitor_cas_does_not_overwrite_concurrent_manual_update(self):
        import jocontrol_handoff
        csrf = self.draft()["csrf"]
        request_id = "f" * 32
        form = dict(csrf=csrf, request_id=request_id, title="Race protected",
                    pr=48, parent="b" * 40, monitor="on")
        self.assertEqual(self.request("/development/handoff/start", form)[0], 303)
        head = "c" * 40
        pr = {"number": 48, "state": "open", "draft": True,
              "head": {"sha": head, "repo": {"full_name": "jo-reference-owner/JoTasks"}},
              "base": {"repo": {"full_name": "jo-reference-owner/JoTasks"},
                       "sha": "e" * 40, "ref": "base"}}
        commit = {"sha": head, "parents": [{"sha": form["parent"]}],
                  "commit": {"message": "Bound delivery\n\nJoTasks-Request: " + request_id}}
        run = {"id": 123, "event": "pull_request", "workflow_id": 990000000002,
               "path": ".github/workflows/regression.yml", "head_sha": head,
               "pull_requests": [{"number": 48, "head": {"sha": head}}],
               "run_attempt": 1, "status": "completed", "conclusion": "success"}
        urls = {"/pulls/48": pr, "/commits/" + head: commit,
                "/actions/runs/123": run,
                "/actions/runs?head_sha=" + head + "&event=pull_request&per_page=50":
                    {"total_count": 1, "workflow_runs": [run]}}
        changed = [False]
        def github(*args):
            key = args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            if not changed[0]:
                changed[0] = True
                with jotasks.db() as conn:
                    conn.execute("UPDATE jobs SET result=? WHERE id=1",
                                 (json.dumps({"pr": 48, "parent": "b"*40,
                                             "monitor": True, "operator_note": "newer"}),))
            return SimpleNamespace(returncode=0, stdout=json.dumps(urls[key]))
        jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now())
        with jotasks.db() as conn:
            row = jocontrol_handoff.load(conn, request_id)
        self.assertEqual(row["status"], "paused")
        self.assertEqual(row["record"]["operator_note"], "newer")
        self.assertNotIn("proof", row["record"])

    def test_structured_scope_handoff_blocks_wrong_files_even_with_green_ci(self):
        import jocontrol_handoff
        request_id = "9" * 32
        form = dict(csrf=self.draft()["csrf"], request_id=request_id,
                    title="Dokumentation sicher verbessern", pr=64,
                    parent="b"*40, monitor="on",
                    intent="documentation_only",
                    paths="docs/scope_example.md\ndocs/handoff_notes.md",
                    scope_ack="on")
        initial = self.request()
        self.assertIn('name="intent"', initial[2])
        self.assertIn('name="paths"', initial[2])
        self.assertIn('name="scope_ack"', initial[2])
        self.assertIn("keine Ausführungsfreigabe", initial[2])
        self.assertEqual(self.request("/development/handoff/start", form,
                                      origin="https://other")[0], 403)
        status, headers, _ = self.request("/development/handoff/start", form)
        self.assertEqual(status, 303)
        self.assertEqual(self.request("/development/handoff/start", form)[0], 303)
        self.assertEqual(self.request("/development/handoff/start",
                                      form | {"paths":"docs/different.md"})[0], 409)
        self.assertEqual(self.request("/development/handoff/start",
                                      {k:v for k,v in form.items()
                                       if k not in ("paths","intent","scope_ack")})[0], 409)
        self.assertEqual(len(jotasks.list_jobs()), 1)
        self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")
        self.assertFalse(jotasks.run_next())
        with jotasks.db() as conn:
            row = jocontrol_handoff.load(conn, request_id)
        self.assertTrue(row["record"]["monitor"])
        scope = row["record"]["scope"]
        self.assertIs(scope["execution_authorized"], False)
        self.assertEqual(scope["decision"], "BLOCKED_OPERATOR_APPROVAL_REQUIRED")
        self.assertEqual(scope["paths"], ["docs/handoff_notes.md", "docs/scope_example.md"])
        self.assertEqual(row["record"]["pr_base_sha"], "a"*40)
        self.assertEqual(row["record"]["pr_base_ref"], "feature/scoped-base")
        details = self.request(headers["Location"])[2]
        self.assertIn("JoTasks-Scope: " + scope["proposal_sha256"], details)
        self.assertIn("docs/scope_example.md", details)
        self.assertIn("nur Entwurf, kein Grant", details)

        head = "c" * 40
        pr = {"number":64,"state":"open","draft":True,
              "head":{"sha":head,"repo":{"full_name":"jo-reference-owner/JoTasks"}},
              "base":{"sha":"a"*40,"ref":"feature/scoped-base",
                      "repo":{"full_name":"jo-reference-owner/JoTasks"}}}
        commit = {"sha":head, "parents":[{"sha":"b"*40}],
                  "commit":{"message":"Document change\n\nJoTasks-Request: "+request_id+
                            "\nJoTasks-Scope: "+scope["proposal_sha256"]},
                  "files":[{"filename":"jotasks.py", "status":"modified",
                            "patch":"@@ -1 +1 @@\n-before\n+after"}]}
        run = {"id":123,"event":"pull_request","workflow_id":990000000002,
               "path":".github/workflows/regression.yml","head_sha":head,
               "pull_requests":[{"number":64,"head":{"sha":head}}],
               "run_attempt": 1, "status":"completed","conclusion":"success"}
        endpoints = {
            "/pulls/64":pr,
            "/commits/"+head:commit,
            "/actions/runs/123":run,
            "/actions/runs?head_sha="+head+"&event=pull_request&per_page=50":
                {"total_count": 1, "workflow_runs":[run]},
        }
        requests = []
        def github(*args):
            key = args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            requests.append(key)
            return SimpleNamespace(returncode=0,stdout=json.dumps(endpoints[key]))
        fields = dict(csrf=form["csrf"], request_id=request_id)
        jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
        with patch.object(jotasks,"gh",side_effect=github):
            pr["base"]["sha"]="e"*40
            self.assertEqual(self.request("/development/handoff/auto-check",fields)[0],409)
            pr["base"]["sha"]="a"*40
            pr["base"]["ref"]="feature/retargeted"
            self.assertEqual(self.request("/development/handoff/auto-check",fields)[0],409)
            pr["base"]["ref"]="feature/scoped-base"
            self.assertEqual(self.request("/development/handoff/auto-check",fields)[0],409)
            self.assertEqual(jotasks.list_jobs()[0]["status"],"paused")
            # A missing bound scope marker cannot be repaired by a green CI.
            commit["files"]=[{"filename":"docs/scope_example.md",
                              "status":"modified","patch":"@@ -1 +1 @@\n-old\n+new"}]
            commit["commit"]["message"]="Document change\n\nJoTasks-Request: "+request_id
            self.assertEqual(self.request("/development/handoff/auto-check",fields)[0],409)
            self.assertEqual(jotasks.list_jobs()[0]["status"],"paused")
            commit["commit"]["message"] += "\nJoTasks-Scope: "+scope["proposal_sha256"]
            self.assertEqual(self.request("/development/handoff/auto-check",fields)[0],303)
        self.assertEqual(jotasks.list_jobs()[0]["status"],"done")
        self.assertIn("CI bestanden", self.request(headers["Location"])[2])
        self.assertTrue(any(url.startswith("/commits/") for url in requests))

    def test_scoped_source_receipt_without_ci_stays_paused(self):
        import jocontrol_handoff
        rid = "2" * 32
        form = dict(csrf=self.draft()["csrf"], request_id=rid,
                    title="Native source delivery", pr=64, parent="b"*40,
                    monitor="on", intent="test_only",
                    paths="tests/test_native.py", scope_ack="on")
        status, headers, _ = self.request("/development/handoff/start", form)
        self.assertEqual(status, 303)
        with jotasks.db() as conn:
            record = jocontrol_handoff.load(conn, rid)["record"]
        head = "c"*40
        pr = {"number":64,"state":"open","draft":True,
              "head":{"sha":head,"repo":{"full_name":"jo-reference-owner/JoTasks"}},
              "base":{"sha":"a"*40,"ref":"feature/scoped-base",
                      "repo":{"full_name":"jo-reference-owner/JoTasks"}}}
        commit = {"sha":head,"parents":[{"sha":form["parent"]}],
                  "commit":{"message":"Bound native source"},
                  "files":[{"filename":"tests/test_native.py","status":"added",
                            "patch":"@@ -0,0 +1 @@\n+pass"}]}
        runs = {"total_count": 0, "workflow_runs":[]}
        endpoints = {"/pulls/64":pr, "/commits/"+head:commit,
                     "/actions/runs?head_sha="+head+"&event=pull_request&per_page=50":runs}
        def github(*args):
            key = args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            return SimpleNamespace(returncode=0, stdout=json.dumps(endpoints[key]))
        # Without the original request and scope markers, no source receipt.
        jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now())
        with jotasks.db() as conn:
            self.assertNotIn("proof", jocontrol_handoff.load(conn,rid)["record"])
            self.assertNotIn("source_receipt", jocontrol_handoff.load(conn,rid)["record"])
        commit["commit"]["message"] += ("\nJoTasks-Request: "+rid+
            "\nJoTasks-Scope: "+record["scope"]["proposal_sha256"])
        commit["files"][0]["filename"] = "jotasks.py"
        jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now())
        with jotasks.db() as conn:
            self.assertNotIn("proof", jocontrol_handoff.load(conn,rid)["record"])
            self.assertNotIn("source_receipt", jocontrol_handoff.load(conn,rid)["record"])
        commit["files"][0]["filename"] = "tests/test_native.py"
        # Successful source proof is read-only and not a CI pass or execution grant.
        jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now())
        with jotasks.db() as conn:
            row = jocontrol_handoff.load(conn,rid)
        self.assertEqual(row["status"],"paused")
        self.assertNotIn("proof",row["record"])
        self.assertEqual(row["record"]["source_receipt"]["head"],head)
        self.assertIsNone(row["record"]["source_receipt"]["run"])
        self.assertEqual(row["record"]["source_receipt"]["ci"],"pending")
        self.assertFalse(row["record"]["scope"]["execution_authorized"])
        # Receipt does not change the original immutable request.
        self.assertEqual(self.request("/development/handoff/start", form)[0],303)
        self.assertEqual(len(jotasks.list_jobs()),1)
        page = self.request(headers["Location"])[2]
        self.assertIn("Quellcode bestätigt, kein zugeordneter CI-Lauf.",page)
        self.assertIn("Quellcode bereits bestätigt.",page)
        self.assertNotIn('id="work-prompt"',page)
        self.assertIn("GitHub-Überwachung: aktiv",page)
        self.assertNotIn("/actions/runs/None",page)
        self.assertNotIn("CI bestanden",page)
        self.assertFalse(jotasks.run_next())
        run = {"id":123,"event":"pull_request","workflow_id":990000000002,
               "path":".github/workflows/regression.yml","head_sha":head,
               "pull_requests":[{"number":64,"head":{"sha":head}}],
               "run_attempt": 1, "status":"completed","conclusion":"success"}
        runs.update(total_count=1, workflow_runs=[run])
        endpoints["/actions/runs/123"]=run
        jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now())
        self.assertEqual(jotasks.list_jobs()[0]["status"],"done")
        done_page = self.request(headers["Location"])[2]
        self.assertIn("CI bestanden",done_page)
        self.assertIn("GitHub-Überwachung: beendet",done_page)
        self.assertNotIn('id="work-prompt"',done_page)
        with jotasks.db() as conn:
            row = jocontrol_handoff.load(conn,rid)
            self.assertNotIn("source_receipt",row["record"])
            self.assertEqual(row["record"]["proof"]["run"],123)
            with self.assertRaises(jocontrol_handoff.Conflict):
                jocontrol_handoff.save(conn,row,{"head":head,"run":None,
                    "ci":"pending","checked":jotasks.now()},jotasks.now())
        self.assertEqual(jotasks.list_jobs()[0]["status"],"done")

    def test_scoped_workflow_recovers_from_failed_and_incomplete_ci_without_replay(self):
        import jocontrol_handoff
        rid = "7" * 32
        form = dict(csrf=self.draft()["csrf"], request_id=rid,
                    title="Repeatable development example", pr=64, parent="b"*40,
                    monitor="on", intent="test_only",
                    paths="tests/test_example.py", scope_ack="on")
        status, headers, _ = self.request("/development/handoff/start", form)
        self.assertEqual(status, 303)
        def row():
            with jotasks.db() as conn:
                return jocontrol_handoff.load(conn, rid)
        initial = row()
        scope = initial["record"]["scope"]
        self.assertFalse(scope["execution_authorized"])
        self.assertEqual(initial["status"], "paused")
        self.assertFalse(jotasks.run_next())
        head = "c"*40
        pr = {"number":64, "state":"open", "draft":True,
              "head":{"sha":head,"repo":{"full_name":"jo-reference-owner/JoTasks"}},
              "base":{"sha":"a"*40,"ref":"feature/scoped-base",
                      "repo":{"full_name":"jo-reference-owner/JoTasks"}}}
        commit = {"sha":head, "parents":[{"sha":form["parent"]}],
                  "commit":{"message":"Example test\n\nJoTasks-Request: "+rid+
                            "\nJoTasks-Scope: "+scope["proposal_sha256"]},
                  "files":[{"filename":"tests/test_example.py","status":"added",
                            "patch":"@@ -0,0 +1 @@\n+pass"}]}
        run = {"id":123,"event":"pull_request","workflow_id":990000000002,
               "path":".github/workflows/regression.yml","head_sha":head,
               "pull_requests":[{"number":64,"head":{"sha":head}}],
               "run_attempt":1,"status":"completed","conclusion":"failure"}
        runs = {"total_count":0,"workflow_runs":[]}
        endpoints = {"/pulls/64":pr, "/commits/"+head:commit,
                     "/actions/runs/123":run,
                     "/actions/runs?head_sha="+head+"&event=pull_request&per_page=50":runs}
        requests = []
        def github(*args):
            self.assertEqual(args[:3], ("api", "--hostname", "github.com"))
            key = args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            requests.append(key)
            return SimpleNamespace(returncode=0, stdout=json.dumps(endpoints[key]))
        def check():
            # A fresh owner database context and default cursor each time.
            jocontrol_handoff.monitor_once(jotasks.db, github, jotasks.now())
            current = row()
            self.assertEqual(current["id"],initial["id"])
            self.assertEqual(current["record"]["scope"],scope)
            self.assertEqual(len(jotasks.list_jobs()),1)
            self.assertFalse(jotasks.run_next())
            return current
        source = check()
        self.assertEqual(source["status"],"paused")
        self.assertEqual(source["record"]["source_receipt"]["head"],head)
        self.assertNotIn("proof",source["record"])
        runs.update(total_count=1, workflow_runs=[dict(run)])
        failed = check()
        self.assertEqual(failed["status"],"paused")
        self.assertEqual(failed["record"]["proof"]["ci"],"failed")
        self.assertNotIn("source_receipt",failed["record"])
        self.assertNotIn("CI bestanden",self.request(headers["Location"])[2])

        # Detail looks green, but the list is incomplete. Keep failed evidence
        # and the exact durable job record until complete evidence is available.
        run.update(run_attempt=2, conclusion="success")
        runs.update(total_count=2, workflow_runs=[dict(run)])
        incomplete = check()
        self.assertEqual(incomplete["result"],failed["result"])
        self.assertEqual(incomplete["status"],"paused")
        self.assertNotIn("CI bestanden",self.request(headers["Location"])[2])

        run.update(status="in_progress",conclusion=None)
        runs.update(total_count=1, workflow_runs=[dict(run)])
        pending = check()
        self.assertEqual(pending["status"],"paused")
        self.assertEqual(pending["record"]["proof"]["ci"],"pending")

        run.update(status="completed",conclusion="success")
        runs.update(total_count=1, workflow_runs=[dict(run)])
        done = check()
        self.assertEqual(done["status"],"done")
        self.assertEqual(done["record"]["proof"]["ci"],"passed")
        self.assertEqual(done["record"]["proof"]["head"],head)
        self.assertIn("CI bestanden",self.request(headers["Location"])[2])
        count = len(requests)
        self.assertEqual(check()["result"],done["result"])
        self.assertEqual(len(requests),count)
        self.assertEqual(self.request("/development/handoff/start",form)[0],303)
        self.assertEqual(len(jotasks.list_jobs()),1)
        self.assertEqual(row()["status"],"done")

    def test_real_pr_creation_rejects_missing_diff_stale_head_or_foreign_base(self):
        import jocontrol_handoff
        data=dict(csrf=self.draft()["csrf"],request_id="6"*32,
                  title="B0 PR mit sicherer Basis",pr=64,parent="b"*40,
                  intent="documentation_only",paths="docs/b0_readme.md",
                  scope_ack="on")
        good={
            "number":64,"state":"open","draft":True,
            "head":{"sha":"b"*40,"repo":{"full_name":"jo-reference-owner/JoTasks"}},
            "base":{"sha":"a"*40,"ref":"feature/scoped-base",
                    "repo":{"full_name":"jo-reference-owner/JoTasks"}},
        }
        errors=(
            {"head":{"sha":"c"*40,"repo":{"full_name":"jo-reference-owner/JoTasks"}}},
            {"base":{"sha":"b"*40,"ref":"feature/scoped-base",
                     "repo":{"full_name":"jo-reference-owner/JoTasks"}}},
            {"base":{"sha":"a"*40,"ref":"feature/scoped-base",
                     "repo":{"full_name":"jo-reference-owner/JoHome"}}},
            {"state":"closed"},
            {"draft":False},
            {"base":{"sha":"a"*40,"ref":"invalid ref !",
                     "repo":{"full_name":"jo-reference-owner/JoTasks"}}},
        )
        for changed in errors:
            with self.subTest(changed=changed):
                jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
                item=good | changed
                gh=lambda *args: SimpleNamespace(returncode=0,
                                                 stdout=json.dumps(item))
                with patch.object(jocontrol_handoff,"limited_gh",side_effect=gh):
                    self.assertEqual(
                        self.request("/development/handoff/start",data)[0],409)
                self.assertEqual(jotasks.list_jobs(),[])
        jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
        self.assertEqual(self.request("/development/handoff/start",data)[0],303)
        # Retrying the exact stored job after GitHub advances remains
        # idempotent and NEVER adopts a new PR/head/base.
        with patch.object(jocontrol_handoff,"limited_gh",
                          side_effect=AssertionError("MUST_NOT_RECHECK")):
            self.assertEqual(self.request("/development/handoff/start",data)[0],303)
        with jotasks.db() as db:
            record=jocontrol_handoff.load(db,data["request_id"])["record"]
        self.assertEqual(record["pr_base_sha"],"a"*40)
        self.assertEqual(record["pr_base_ref"],"feature/scoped-base")
        self.assertEqual(record["parent"],"b"*40)
        self.assertNotIn("approval",record)
        self.assertFalse(record["scope"]["execution_authorized"])

    def test_structured_scope_invalid_form_and_csrf_rejected_before_job(self):
        base = dict(csrf=self.draft()["csrf"], request_id="7"*32,
                    title="Testumfang einreichen", pr=64,
                    parent="b"*40, intent="test_only",
                    paths="tests/test_new_scope.py", scope_ack="on")
        bad = (
            {"scope_ack":""},
            {"intent":"documentation_only"},
            {"paths":"jotasks.py"},
            {"paths":"tests/test_new_scope.py\n../secret.py"},
            {"paths":"tests/test_a.py\ntests/test_b.py\ntests/test_c.py\ntests/test_d.py"},
            {"paths":"tests/test_a.py\ntests/test_a.py"},
            {"paths":"tests/test_new_scope.py", "cmd":"sudo"},
        )
        for changes in bad:
            with self.subTest(changes=changes):
                jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
                self.assertEqual(self.request("/development/handoff/start",
                                              base | changes)[0],400)
                self.assertEqual(jotasks.list_jobs(),[])
        self.assertEqual(self.request("/development/handoff/start",
                                      base | {"csrf":"wrong"})[0],403)
        self.assertEqual(self.request("/development/handoff/start",
                                      base, use_cookies=False)[0],401)
        self.assertEqual(jotasks.list_jobs(),[])

    def test_structured_scope_on_test_only_allows_only_test_python_modules(self):
        import jocontrol_handoff
        form = dict(csrf=self.draft()["csrf"], request_id="8"*32,
                    title="Tests dokumentieren", pr=64, parent="b"*40,
                    intent="test_only", paths="tests/test_a.py",
                    scope_ack="on")
        self.assertEqual(self.request("/development/handoff/start", form)[0],303)
        with jotasks.db() as conn:
            stored = jocontrol_handoff.load(conn, form["request_id"])
        self.assertEqual(stored["record"]["scope"]["paths"],["tests/test_a.py"])
        self.assertNotIn("monitor",stored["record"])
        self.assertFalse(jotasks.run_next())

    def test_legacy_paused_handoff_never_enters_monitor(self):
        import jocontrol_handoff
        csrf = self.draft()["csrf"]
        form = dict(csrf=csrf, request_id="a"*32, title="Old handoff",
                    pr=48, parent="b"*40)
        self.assertEqual(self.request("/development/handoff/start", form)[0], 303)
        def forbidden(*args):
            raise AssertionError("Legacy job must never call GitHub")
        self.assertGreaterEqual(jocontrol_handoff.monitor_once(
            jotasks.db, forbidden, jotasks.now()), 1)
        self.assertEqual(jotasks.list_jobs()[0]["status"], "paused")

    def test_filter_includes_last_failed_attempt_outside_initial_thirty(self):
        first = jotasks.add_job("system", "Früherer Fehler", 30)
        for _ in range(31):
            jotasks.add_job("services", "Aktiver Auftrag", 70)
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET last_outcome='failed' WHERE id=?", (first,))
        page = self.request("/development?filter=failed")[2]
        self.assertIn("Früherer Fehler", page)
        self.assertNotIn("Aktiver Auftrag", page)
