"""True owner SQLite transaction B1c tests; no host keys, provider or network."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import patch

import jocontrol_handoff
import jocontrol_owner_approval as b1c
import jotasks
import software_change_issuer_b1b as b1b

BASE = "b" * 40
KEY = b"TEST-ONLY-OWNER-B1C-KEY-NOT-FOR-LIVE-HOST!!"
NOW = 1794400000
PASSWORD = "test-only-fake-relogin-password"
REQ = "a" * 32
PR = 64


def pull(*, pr=PR, base="a"*40, head=BASE, state="open", draft=True,
         repo="jo-reference-owner/JoTasks", ref="feature/scoped"):
    return {
        "number": pr, "state": state, "draft": draft,
        "head": {"sha": head, "repo": {"full_name": repo}},
        "base": {"sha": base, "ref": ref,
                 "repo": {"full_name": repo}},
    }


class B1cOwnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(self.tmp)
        data, cfg = root / "data", root / "config"
        for name, value in dict(DATA=data, CFG=cfg, DB=data / "jobs.sqlite3",
                                CONF=cfg / "config.json",
                                BOOT=cfg / "pairing-code.txt",
                                DEVELOPMENT_QUEUE_ATTEMPTS=[]).items():
            self.enterContext(patch.object(jotasks, name, value))
        jotasks.init()
        self.gh_calls = []
        self.current = pull()

        def gh(*args):
            self.gh_calls.append(args)
            self.assertEqual(args[:3], ("api", "--hostname", "github.com"))
            self.assertEqual(args[3], "repos/jo-reference-owner/JoTasks/pulls/64")
            return SimpleNamespace(returncode=0, stdout=json.dumps(self.current))

        self.enterContext(patch.object(jocontrol_handoff, "limited_gh", side_effect=gh))
        self.new_handoff(REQ)

    def new_handoff(self, request_id, *, paths="docs/b1c_approval.md",
                    pr=PR, parent=BASE, title="Geprüfte Beschreibung"):
        with jotasks.db() as conn:
            return jocontrol_handoff.start(
                conn, {
                    "request_id": request_id,
                    "title": title,
                    "pr": str(pr),
                    "parent": parent,
                    "intent": "documentation_only",
                    "paths": paths,
                    "scope_ack": "on",
                }, "2026-11-11T23:20:00+00:00")

    def row(self, request_id=REQ):
        with jotasks.db() as conn:
            return jocontrol_handoff.load(conn, request_id)

    def issue(self, request_id=REQ, *, approval_id=None):
        record = self.row(request_id)["record"]
        scope = record["scope"]
        proposal = {
            "version": scope["schema"],
            "issue_id": scope["source_issue_id"],
            "repository": scope["repository"],
            "base_sha": scope["expected_base_sha"],
            "intent": scope["intent"], "paths": scope["paths"],
            "test_profile": scope["test_profile"],
        }
        session = object()
        preview = b1b.prepare_approval_preview(
            proposal, expected_base_sha=BASE, trusted_session=session)
        out = b1b.issue_local_receipt(
            proposal, expected_base_sha=BASE,
            trusted_now=NOW, trusted_operator_id=b1b.OPERATOR_ID,
            trusted_key=KEY, session_authenticated=True,
            csrf_origin_verified=True, password=PASSWORD,
            password_verifier=lambda supplied: supplied == PASSWORD,
            confirmation=preview["confirmation"], trusted_session=session,
            trusted_preview_state=preview["trusted_preview_state"])
        receipt = out["private_receipt"]
        self.assertEqual(out["audit"]["decision"], "ISSUED_BUT_NOT_CONSUMED")
        return receipt

    def accept(self, receipt=None, request_id=REQ, *, trusted_now=NOW):
        receipt = receipt if receipt is not None else self.issue(request_id)
        return jotasks.owner_consume_scoped_approval(
            request_id, receipt, trusted_key=KEY, trusted_now=trusted_now)

    def test_trusted_issuer_to_owner_receipt_is_consumed_atomically_once(self):
        prior = self.row()
        private = self.issue()
        result = self.accept(private)
        new = self.row()
        self.assertEqual(result["job_id"], prior["id"])
        self.assertEqual(result["decision"], b1c.AUDIT_DECISION)
        self.assertEqual(new["status"], "paused")
        self.assertEqual(new["record"]["scope"], prior["record"]["scope"])
        self.assertEqual(new["record"]["approval"]["checked_at"], NOW)
        self.assertEqual(new["record"]["approval"]["provider_dispatch"], "NONE")
        self.assertEqual(new["record"]["approval"]["code_execution"], "NONE")
        self.assertEqual(new["record"]["approval"]["hardware_action"], "NONE")
        self.assertEqual(new["record"]["approval"]["production_deployment"], "NONE")
        self.assertIn("HARD_TOKEN_AND_COST_BUDGET",
                      new["record"]["approval"]["waiting_for"])
        self.assertNotIn(private["approval_id"], json.dumps(new))
        self.assertNotIn(private["mac_sha256"], json.dumps(new))
        self.assertNotIn(KEY.hex(), json.dumps(new))
        self.assertFalse(jotasks.run_next())
        self.assertEqual(len(jotasks.list_jobs()), 1)
        with self.assertRaises(b1c.IntakeBlocked):
            self.accept(private)
        self.assertEqual(new, self.row())

    def test_expired_future_tampered_and_wrong_operator_or_key_refused(self):
        original = self.issue()
        for changed, changed_time in (
            (original, NOW+301),
            (original, NOW-1),
            (dict(original, mac_sha256="0"*64), NOW),
            (dict(original, base_sha="c"*40), NOW),
            (dict(original, proposal_sha256="0"*64), NOW),
            (dict(original, action="deploy"), NOW),
        ):
            with self.subTest(changed=str(changed)[:75], time=changed_time):
                with self.assertRaises(b1c.IntakeBlocked):
                    self.accept(changed, trusted_now=changed_time)
                self.assertNotIn("approval", self.row()["record"])
        with self.assertRaises(b1c.IntakeBlocked):
            jotasks.owner_consume_scoped_approval(
                REQ, original, trusted_key=b"Y"*40, trusted_now=NOW)
        self.assertNotIn("approval", self.row()["record"])

    def test_pr_change_and_wrong_repo_fail_closed_without_db_write(self):
        private = self.issue()
        for changed in (
            pull(base="c"*40),
            pull(ref="feature/retargeted"),
            pull(head="c"*40),
            pull(state="closed"),
            pull(draft=False),
            pull(repo="jo-reference-owner/JoHome"),
            pull(pr=65),
            {"number": PR, "state": "open"},
        ):
            with self.subTest(changed=changed):
                self.current = changed
                with self.assertRaises(b1c.IntakeBlocked):
                    self.accept(private)
                self.assertNotIn("approval", self.row()["record"])
        self.current = pull()
        self.assertEqual(self.accept(private)["decision"], b1c.AUDIT_DECISION)

    def test_ambiguous_same_scope_different_requests_refused(self):
        different = "c"*32
        self.new_handoff(different)
        before = self.row()
        private = self.issue()
        with self.assertRaisesRegex(b1c.IntakeBlocked, "AMBIGUOUS_SCOPE"):
            self.accept(private)
        self.assertEqual(self.row(), before)
        self.assertNotIn("approval", self.row(different)["record"])

    def test_legacy_and_tampered_scope_unavailable(self):
        legacy = "d"*32
        with jotasks.db() as conn:
            jocontrol_handoff.start(
                conn, {"request_id": legacy, "title": "Legacy",
                       "pr":"64","parent":BASE},
                "2026-11-11T23:20:00+00:00")
        with self.assertRaises(b1c.IntakeBlocked):
            self.accept(self.issue(), request_id=legacy)
        corrupted = self.row()
        corrupted["record"]["scope"]["execution_authorized"] = True
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET result=? WHERE id=?",
                         (json.dumps(corrupted["record"]), corrupted["id"]))
        with self.assertRaises(b1c.IntakeBlocked):
            self.accept({"invalid": "receipt"})
        self.assertNotIn("approval", self.row()["record"])

    def test_replay_same_receipt_id_different_proposal_rejected(self):
        receipt = self.issue()
        self.accept(receipt)
        # A distinct approval request, different B0 scope digest, can't
        # re-use a previous MAC / approval id even though it's same owner.
        second = "e"*32
        self.new_handoff(second, paths="docs/other_b1c.md")
        with self.assertRaises(b1c.IntakeBlocked):
            self.accept(receipt, request_id=second)
        self.assertNotIn("approval", self.row(second)["record"])

    def test_closed_and_current_job_state_never_accepts_private_receipt(self):
        receipt = self.issue()
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='done' WHERE source_ref=?",
                         (jocontrol_handoff.PREFIX + REQ,))
        with self.assertRaises(b1c.IntakeBlocked):
            self.accept(receipt)
        self.assertNotIn("approval", self.row()["record"])

    def test_github_unavailable_fails_without_any_job_mutation(self):
        receipt = self.issue()
        before = self.row()
        with patch.object(jocontrol_handoff, "limited_gh",
                          side_effect=OSError("network offline")):
            with self.assertRaises(OSError):
                self.accept(receipt)
        self.assertEqual(self.row(), before)

    def test_two_concurrent_consume_attempts_one_wins(self):
        receipt = self.issue()
        barrier = threading.Barrier(2)
        # Ensure both sessions reach the same GitHub branch before racing.
        def gh_race(*args):
            barrier.wait(timeout=8)
            return SimpleNamespace(returncode=0,stdout=json.dumps(pull()))
        errors = []
        wins = []
        with patch.object(jocontrol_handoff,"limited_gh", side_effect=gh_race):
            def worker():
                try: wins.append(self.accept(receipt))
                except Exception as err: errors.append(err)
            t1=threading.Thread(target=worker)
            t2=threading.Thread(target=worker)
            t1.start();t2.start();t1.join(10);t2.join(10)
        self.assertFalse(t1.is_alive() or t2.is_alive())
        self.assertEqual(len(wins), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], b1c.IntakeBlocked)
        self.assertEqual(self.row()["status"], "paused")

    def test_existing_owner_b1b_preview_reauth_and_b1c_atomic_handoff(self):
        session = object()
        with patch.object(jotasks, "verify_password",
                          side_effect=lambda password: password == PASSWORD) as check:
            preview = jotasks.owner_preview_scoped_approval(
                REQ, trusted_session=session)
            self.assertEqual(preview["decision"], "PREVIEW_ONLY_NO_APPROVAL")
            self.assertEqual(preview["paths"], ["docs/b1c_approval.md"])
            self.assertTrue(preview["confirmation"].startswith("FREIGABE #64 "))
            self.assertIsNotNone(preview["trusted_preview_state"])
            self.assertNotIn("mac_sha256", preview)
            self.assertNotIn("approval_id", preview)
            kwargs = dict(
                trusted_session=session,
                trusted_preview_state=preview["trusted_preview_state"],
                trusted_key=KEY, trusted_now=NOW,
                session_authenticated=True, csrf_origin_verified=True,
                password=PASSWORD, confirmation=preview["confirmation"])
            result = jotasks.owner_confirm_scoped_approval(REQ, **kwargs)
            self.assertEqual(result["decision"], b1c.AUDIT_DECISION)
            self.assertNotIn("mac_sha256", result)
            self.assertNotIn("private_receipt", result)
            self.assertEqual(check.call_count, 1)
        with self.assertRaises((b1c.IntakeBlocked,b1b.IssuerRejected)):
            jotasks.owner_confirm_scoped_approval(REQ, **kwargs)
        self.assertFalse(jotasks.run_next())

    def test_owner_full_confirm_blocks_bad_reauth_origin_session_and_git_head(self):
        session = object()
        preview = jotasks.owner_preview_scoped_approval(REQ, trusted_session=session)
        kwargs = dict(
            trusted_session=session,
            trusted_preview_state=preview["trusted_preview_state"],
            trusted_key=KEY, trusted_now=NOW,
            session_authenticated=True, csrf_origin_verified=True,
            password=PASSWORD, confirmation=preview["confirmation"])
        with patch.object(jotasks, "verify_password", return_value=True):
            for changes in (
                {"csrf_origin_verified": False},
                {"session_authenticated": False},
                {"trusted_session": object()},
                {"confirmation": "FREIGABE something"},
                {"password": "bad"},
            ):
                with self.subTest(changes=list(changes.keys())):
                    override = kwargs | changes
                    if "password" in changes:
                        with patch.object(jotasks,"verify_password",return_value=False):
                            with self.assertRaises(b1b.IssuerRejected):
                                jotasks.owner_confirm_scoped_approval(REQ, **override)
                    else:
                        with self.assertRaises(b1b.IssuerRejected):
                            jotasks.owner_confirm_scoped_approval(REQ, **override)
                    self.assertNotIn("approval", self.row()["record"])
            self.current = pull(head="c"*40)
            with self.assertRaises(b1c.IntakeBlocked):
                jotasks.owner_confirm_scoped_approval(REQ, **kwargs)
            self.assertNotIn("approval", self.row()["record"])

    def test_no_web_grant_endpoint_or_second_provider_queue(self):
        src = (Path(jotasks.__file__)).read_text()
        self.assertNotIn('"/development/approval/consume"', src)
        self.assertNotIn("'/api/development/approve'", src)
        self.assertNotIn("CREATE TABLE scoped_approval", src)
        self.assertNotIn("code_execution': 'ALLOWED", src)
        self.assertNotIn("CODEX_RUNTIME =", Path(b1c.__file__).read_text())
        self.assertFalse(jotasks.run_next())


    def pilot_fixture(self, request_id="f"*32, *, path="tests/test_codex_appserver.py"):
        import jocontrol_work_pilot as pilot
        self.current = pull(ref=pilot.TARGET)
        self.current["head"]["ref"] = "pilot/work-task-fixture"
        fields = {"request_id": request_id, "title": "Offline pilot fixture",
                  "pr": str(PR), "parent": BASE, "intent": "test_only",
                  "paths": path, "scope_ack": "on", "monitor": "on"}
        with jotasks.db() as conn:
            jocontrol_handoff.start(conn, fields, "2026-11-11T23:20:00+00:00")
        self.accept(request_id=request_id)
        return fields

    def test_registered_issue_requires_existing_b1c_then_work_preparation(self):
        from test_work_issue_preview import issue, fields, pull as issue_pull
        import jocontrol_work_pilot as pilot
        item = issue()
        snapshot = issue_pull()
        with jotasks.db() as conn:
            req = pilot.register_issue(conn, fields(item), item, snapshot,
                current_base="a"*40, checked_base="a"*40, at="now")
        with self.assertRaises(pilot.PreparationBlocked), jotasks.db() as conn:
            pilot.prepare_once(conn, request_id=req, current_pull=snapshot)
        receipt = self.issue(req)
        with jotasks.db() as conn:
            b1c.consume_once(conn, request_id=req, private_receipt=receipt,
                trusted_key=KEY, trusted_now=NOW, trusted_operator_id=b1b.OPERATOR_ID,
                current_pull=snapshot)
        stale_branch = snapshot | {"head":snapshot["head"] | {"ref":"pilot/work-task-other"}}
        with self.assertRaises(pilot.PreparationBlocked), jotasks.db() as conn:
            pilot.prepare_once(conn, request_id=req, current_pull=stale_branch)
        with jotasks.db() as conn:
            prepared = pilot.prepare_once(conn, request_id=req, current_pull=snapshot)
        row = self.row(req)
        self.assertEqual(prepared, pilot.export_preparation(row, req))
        self.assertIs(prepared["execution_authorized"], False)
        self.assertEqual(prepared["provider_dispatch"], "NONE")
        self.assertEqual(row["record"]["issue_binding"]["issue"],10)
        self.assertEqual(row["status"],"paused")
        self.assertFalse(jotasks.run_next())

    def test_owner_event_observation_reuses_prepared_row_and_fixed_gets(self):
        from test_work_issue_preview import issue, fields, pull as issue_pull
        import jocontrol_work_pilot as pilot
        item = issue()
        work = issue_pull()
        with jotasks.db() as conn:
            req = pilot.register_issue(conn, fields(item), item, work,
                current_base="a"*40, checked_base="a"*40, at="now")
        receipt = self.issue(req)
        with jotasks.db() as conn:
            b1c.consume_once(conn, request_id=req, private_receipt=receipt,
                trusted_key=KEY, trusted_now=NOW, trusted_operator_id=b1b.OPERATOR_ID,
                current_pull=work)
        with jotasks.db() as conn:
            prepared=pilot.prepare_once(conn,request_id=req,current_pull=work)
        old=self.row(req)
        trigger=issue_pull(162,"pilot/work-development-trigger-"+str(prepared["job_id"])+"-20261225")
        trigger["title"]="JoTasks – Entwicklungspilot"
        with patch.object(jocontrol_handoff,"_read",side_effect=[work,[trigger],[],work]) as read, \
             patch.object(jotasks,"db",side_effect=AssertionError("no writable DB")):
            result=jotasks.owner_observe_work_event(req)
        self.assertEqual([c.args[1] for c in read.call_args_list],
                         ["/pulls/99",pilot.PULLS_ENDPOINT,
                          "/git/matching-refs/heads/"+prepared["claim_branch"],"/pulls/99"])
        self.assertEqual(result["decision"],"EVENT_RECEIPT_UNCONFIRMED")
        self.assertEqual(self.row(req),old)
        moved=issue_pull()
        moved["head"]["sha"]="d"*40
        with patch.object(jocontrol_handoff,"_read",side_effect=[work,[],[],moved]), \
             self.assertRaises(pilot.PreparationBlocked):
            jotasks.owner_observe_work_event(req)
        self.assertEqual(self.row(req),old)

    def monitor_fixture(self):
        from test_work_issue_preview import issue, fields, pull as issue_pull
        import jocontrol_work_pilot as pilot
        item = issue()
        work = issue_pull()
        with jotasks.db() as conn:
            req = pilot.register_issue(conn, fields(item), item, work,
                current_base="a"*40, checked_base="a"*40, at="now")
        receipt = self.issue(req)
        with jotasks.db() as conn:
            b1c.consume_once(conn, request_id=req, private_receipt=receipt,
                trusted_key=KEY, trusted_now=NOW, trusted_operator_id=b1b.OPERATOR_ID,
                current_pull=work)
        with jotasks.db() as conn:
            prepared=pilot.prepare_once(conn,request_id=req,current_pull=work)
        trigger=issue_pull(162,"pilot/work-development-trigger-"+str(prepared["job_id"])+"-20261225")
        trigger["title"]="JoTasks – Entwicklungspilot"
        trigger["created_at"]="2026-12-25T20:20:00Z"
        return req,work,prepared,trigger

    def test_existing_monitor_records_observation_and_exposes_only_bound_status(self):
        import jocontrol_work_pilot as pilot
        import jocontrol_tasks, jocontrol_view
        req,work,prepared,trigger=self.monitor_fixture()
        original=self.row(req)
        at="2026-12-25T20:30:00+00:00"
        def tick(refs, stamp, triggers=None):
            observed_triggers = [trigger] if triggers is None else triggers
            comment_read = bool(observed_triggers) and not any(
                ref["object"]["sha"] != prepared["expected_head_sha"] for ref in refs)
            with patch.object(jocontrol_handoff,"_read",
                  side_effect=[work,work,observed_triggers,refs,work] + ([[]] if comment_read else [])) as read:
                cursor=jocontrol_handoff.monitor_once(jotasks.db,None,stamp)
            self.assertEqual(cursor,original["id"])
            self.assertEqual([x.args[1] for x in read.call_args_list],
                ["/pulls/99","/pulls/99",pilot.PULLS_ENDPOINT,
                 "/git/matching-refs/heads/"+prepared["claim_branch"],"/pulls/99"]
                 + (["/issues/162/comments?per_page=51&page=1"] if comment_read else []))
            return pilot.verified_observation(self.row(req),req)
        observed=tick([],at)
        self.assertEqual(observed["decision"],"EVENT_RECEIPT_UNCONFIRMED")
        self.assertEqual(observed["trigger_prs"],[162])
        self.assertEqual(observed["checked"],at)
        snapshot=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        job=next(j for j in snapshot["jobs"] if j["id"]==original["id"])
        self.assertEqual(job["work_event_observation"],observed)
        html=jocontrol_view.manual_work_detail(self.row(req),req,"csrf")
        self.assertIn("Empfang durch Work unbestätigt",html)
        self.assertIn("keine Start- oder Wiederholungsfreigabe",html)
        self.assertIn("/pull/162",html)
        claim={"ref":"refs/heads/"+prepared["claim_branch"],
               "object":{"type":"commit","sha":prepared["expected_head_sha"]}}
        observed=tick([claim],"2026-12-25T20:33:00+00:00")
        self.assertEqual(observed["decision"],"CLAIM_OBSERVED")
        conflict=claim|{"object":{"type":"commit","sha":"d"*40}}
        observed=tick([conflict],"2026-12-25T20:36:00+00:00")
        self.assertEqual(observed["decision"],"CLAIM_CONFLICT")
        observed=tick([],"2026-12-25T20:39:00+00:00",triggers=[])
        self.assertEqual(observed["decision"],"NO_OPEN_TRIGGER_OBSERVED")
        after=self.row(req)
        self.assertEqual(after["record"]|{pilot.OBSERVATION_FIELD:None},
                         original["record"]|{pilot.OBSERVATION_FIELD:None})
        self.assertEqual(after["status"],"paused")
        self.assertEqual(pilot.export_preparation(after,req),prepared)
        with jotasks.db() as conn:
            self.assertEqual(conn.execute("SELECT attempts FROM jobs WHERE id=?",
                (after["id"],)).fetchone()[0],0)
        self.assertFalse(jotasks.run_next())

    def test_monitor_transport_failure_replaces_stale_claim_and_no_replay(self):
        import jocontrol_work_pilot as pilot
        req,work,prepared,trigger=self.monitor_fixture()
        claim={"ref":"refs/heads/"+prepared["claim_branch"],
               "object":{"type":"commit","sha":prepared["expected_head_sha"]}}
        with patch.object(jocontrol_handoff,"_read",side_effect=[work,work,[trigger],[claim],work,[]]):
            jocontrol_handoff.monitor_once(jotasks.db,None,"2026-12-25T20:30:00+00:00")
        self.assertEqual(pilot.verified_observation(self.row(req),req)["decision"],"CLAIM_OBSERVED")
        with patch.object(jocontrol_handoff,"_read",side_effect=OSError("offline")) as read:
            jocontrol_handoff.monitor_once(jotasks.db,None,"2026-12-25T20:33:00+00:00")
        self.assertEqual(read.call_count,2)
        value=pilot.verified_observation(self.row(req),req)
        self.assertEqual((value["decision"],value["claim"],value["work_head"],value["trigger_prs"]),
                         ("OBSERVATION_UNAVAILABLE","UNKNOWN",None,[]))
        self.assertEqual(self.row(req)["status"],"paused")
        self.assertFalse(jotasks.run_next())

    def test_monitor_observation_cas_preserves_concurrent_update(self):
        import jocontrol_work_pilot as pilot
        req,work,prepared,trigger=self.monitor_fixture()
        old=self.row(req)
        changed=old["record"]|{"concurrent_marker":"retained"}
        def changed_read(*args):
            with jotasks.db() as conn:
                conn.execute("UPDATE jobs SET result=? WHERE id=?",
                             (json.dumps(changed),old["id"]))
            return pilot.event_observation(prepared,work,[trigger],[])
        with patch.object(pilot,"read_event_observation",side_effect=changed_read), \
             patch.object(pilot,"read_abort_report",return_value=None):
            self.assertFalse(pilot.monitor_observe(jotasks.db,old,req,None,
                "2026-12-25T20:30:00+00:00"))
        self.assertEqual(self.row(req)["record"],changed)

    def test_exact_delivery_supersedes_observation_and_finished_job_not_polled(self):
        import jocontrol_work_pilot as pilot
        req,work,prepared,trigger=self.monitor_fixture()
        with patch.object(jocontrol_handoff,"_read",side_effect=[work,work,[trigger],[],work,[]]):
            jocontrol_handoff.monitor_once(jotasks.db,None,"2026-12-25T20:30:00+00:00")
        self.assertIsNotNone(pilot.verified_observation(self.row(req),req))
        proof={"head":"d"*40,"run":123,"ci":"passed","checked":"2026-12-25T20:33:00+00:00"}
        with patch.object(jocontrol_handoff,"auto_evidence",return_value=proof), \
             patch.object(pilot,"read_event_observation",side_effect=AssertionError("not needed")):
            jocontrol_handoff.monitor_once(jotasks.db,None,proof["checked"])
        row=self.row(req)
        self.assertEqual(row["status"],"done")
        self.assertEqual(row["record"]["proof"],proof)
        self.assertNotIn(pilot.OBSERVATION_FIELD,row["record"])
        with patch.object(jocontrol_handoff,"_read",side_effect=AssertionError("no finished reads")):
            jocontrol_handoff.monitor_once(jotasks.db,None,"2026-12-25T20:36:00+00:00")

    def test_invalid_cached_observation_is_never_projected(self):
        import copy
        import jocontrol_work_pilot as pilot
        req,work,prepared,trigger=self.monitor_fixture()
        with patch.object(jocontrol_handoff,"_read",side_effect=[work,work,[trigger],[],work,[]]):
            jocontrol_handoff.monitor_once(jotasks.db,None,"2026-12-25T20:30:00+00:00")
        row=self.row(req)
        for key,value in (("preparation_sha256","x"*64),("decision","CLAIM_OBSERVED"),
                          ("checked","fake"),("trigger_prs",[162,162]),
                          ("trigger_prs",[prepared["work_pr"]]),("claim","UNKNOWN")):
            altered=copy.deepcopy(row)
            altered["record"][pilot.OBSERVATION_FIELD][key]=value
            with self.subTest(key=key):
                self.assertIsNone(pilot.verified_observation(altered,req))
        altered=copy.deepcopy(row)
        altered["record"][pilot.OBSERVATION_FIELD]["execution_authorized"]=True
        self.assertIsNone(pilot.verified_observation(altered,req))

    def abort_comment(self, prepared, trigger, code="TEST_SETUP_FAILED"):
        import jocontrol_work_pilot as pilot
        payload={"schema":pilot.ABORT_SCHEMA,"source":"NATIVE_RUN_READBACK",
                 "request_id":prepared["request_id"],"scope_sha256":prepared["scope_sha256"],
                 "work_pr":prepared["work_pr"],"expected_head_sha":prepared["expected_head_sha"],
                 "trigger_pr":trigger["number"],"trigger_head":trigger["head"]["sha"],
                 "run_id":"81436975-af80-8329-9675-bb468a6852b7","code":code}
        comment={"id":1234,"user":{"id":pilot.ISSUE_OWNER_ID,"login":"jo-reference-owner"},
                 "author_association":"OWNER",
                 "issue_url":pilot.ISSUE_REPO_URL+"/issues/"+str(trigger["number"]),
                 "created_at":"2026-12-25T20:25:00Z","updated_at":"2026-12-25T20:25:00Z",
                 "body":pilot.ABORT_MARKER+json.dumps(payload)}
        return payload,comment

    def test_monitor_cursor_keeps_abort_and_ci_separate_across_two_jobs(self):
        import jocontrol_work_pilot as pilot
        from test_work_issue_preview import issue, fields, pull

        first, stalled, one, trigger = self.monitor_fixture()
        item = issue(11)
        work = pull(100, "pilot/work-task-issue-11")
        with jotasks.db() as conn:
            req = pilot.register_issue(conn, fields(item, 100), item, work,
                                       current_base="a"*40, checked_base="a"*40, at="now")
        receipt = self.issue(req)
        with jotasks.db() as conn:
            b1c.consume_once(conn, request_id=req, private_receipt=receipt,
                             trusted_key=KEY, trusted_now=NOW, trusted_operator_id=b1b.OPERATOR_ID,
                             current_pull=work)
        with jotasks.db() as conn:
            prepared = pilot.prepare_once(conn, request_id=req, current_pull=work)
        for key in ("job_id", "request_id", "work_pr", "scope_sha256", "claim_branch"):
            self.assertNotEqual(one[key], prepared[key])
        payload, comment = self.abort_comment(one, trigger)
        payload["source"] = "WORK_SELF_REPORT"
        claim = {"ref": "refs/heads/" + one["claim_branch"],
                 "object": {"type": "commit", "sha": one["expected_head_sha"]}}
        abort_reads = {
            "/pulls/99": stalled,
            pilot.PULLS_ENDPOINT: [trigger],
            "/git/matching-refs/heads/" + one["claim_branch"]: [claim],
            "/issues/162/comments?per_page=51&page=1": [
                comment | {"body": pilot.ABORT_MARKER + json.dumps(payload)}],
        }
        original = self.row(req)
        parent = prepared["expected_head_sha"]
        responses = {"/pulls/100": work}
        head = "d" * 40
        work["head"]["sha"] = head
        responses["/commits/" + head] = {
            "sha": head, "parents": [{"sha": parent}],
            "commit": {"message": "Delivery\n\nJoTasks-Request: " + req
                       + "\nJoTasks-Scope: " + prepared["scope_sha256"]},
            "files": [{"filename": original["record"]["scope"]["paths"][0],
                       "status": "modified", "patch": "@@ -1 +1 @@\n-before\n+after"}],
        }
        listing = f"/actions/runs?head_sha={head}&event=pull_request&per_page=50"
        run = {"id": 123, "workflow_id": 990000000002, "event": "pull_request",
               "path": ".github/workflows/regression.yml", "head_sha": head,
               "pull_requests": [{"number": 100, "head": {"sha": head}}],
               "run_attempt": 1, "status": "in_progress", "conclusion": None}
        detail = "/actions/runs/123"
        responses[listing] = {"total_count": 1, "workflow_runs": [run]}
        responses[detail] = run

        cursor = 0

        def tick(minute, selected, endpoints, *, offline=False, done=False):
            nonlocal cursor
            calls = []
            other = req if selected == first else first
            before = self.row(other)

            def gh(*args):
                self.assertEqual(len(args), 4)
                self.assertEqual(args[:3], ("api", "--hostname", "github.com"))
                prefix = "repos/jo-reference-owner/JoTasks"
                self.assertTrue(args[3].startswith(prefix + "/"))
                path = args[3][len(prefix):]
                calls.append(path)
                self.assertIn(path, endpoints)
                if offline:
                    raise OSError("synthetic read failure")
                return SimpleNamespace(returncode=0, stdout=json.dumps(endpoints[path]))

            stamp = f"2026-12-25T20:{minute:02d}:00+00:00"
            cursor = jocontrol_handoff.monitor_once(jotasks.db, gh, stamp, after_id=cursor)
            self.assertEqual(cursor, self.row(selected)["id"])
            self.assertEqual(set(calls), set(endpoints))
            self.assertEqual(self.row(other), before)
            self.assertFalse(jotasks.run_next())
            for key, binding in ((first, one), (req, prepared)):
                row = self.row(key)
                self.assertEqual(row["status"], "done" if done and key == req else "paused")
                self.assertEqual(row["record"][pilot.FIELD], binding)
                self.assertEqual(row["record"]["scope"]["proposal_sha256"], binding["scope_sha256"])
                with jotasks.db() as conn:
                    self.assertEqual(conn.execute("SELECT attempts FROM jobs WHERE id=?",
                                                  (row["id"],)).fetchone()[0], 0)
            return self.row(selected)

        def check_abort(row):
            observed = pilot.verified_observation(row, first)
            self.assertEqual(observed["decision"], "CLAIM_OBSERVED")
            self.assertEqual(observed["abort_report"]["payload"], payload)
            self.assertNotIn("proof", row["record"])
            self.assertNotIn("source_receipt", row["record"])

        tick(30, first, {"/pulls/99": stalled}, offline=True)
        pending = tick(33, req, responses)["record"]
        self.assertNotIn(pilot.OBSERVATION_FIELD, pending)
        self.assertEqual(pending["proof"], {
            "head": head, "run": 123, "ci": "pending", "checked": "2026-12-25T20:33:00+00:00"})
        check_abort(tick(36, first, abort_reads))
        run.update(status="completed", conclusion="success")
        responses[detail] = run | {"pull_requests": [{"number": 99, "head": {"sha": head}}]}
        self.assertEqual(tick(39, req, responses)["record"]["proof"], pending["proof"])
        check_abort(tick(42, first, abort_reads))
        responses[detail] = run
        finished = tick(45, req, responses, done=True)["record"]
        self.assertNotIn(pilot.OBSERVATION_FIELD, finished)
        self.assertEqual(finished["proof"], {
            "head": head, "run": 123, "ci": "passed", "checked": "2026-12-25T20:45:00+00:00"})
        for minute in (48, 51):
            check_abort(tick(minute, first, abort_reads, done=True))

    def test_monitor_replaces_advisory_abort_only_finishes_on_bound_green_ci(self):
        import jocontrol_work_pilot as pilot

        req, work, prepared, trigger = self.monitor_fixture()
        original = self.row(req)
        parent = prepared["expected_head_sha"]
        refs, comments, calls = [], [], []
        responses = {
            "/pulls/99": work,
            pilot.PULLS_ENDPOINT: [trigger],
            "/git/matching-refs/heads/" + prepared["claim_branch"]: refs,
            "/issues/162/comments?per_page=51&page=1": comments,
        }

        def gh(*args):
            self.assertEqual(len(args), 4)
            self.assertEqual(args[:3], ("api", "--hostname", "github.com"))
            prefix = "repos/jo-reference-owner/JoTasks"
            self.assertTrue(args[3].startswith(prefix + "/"))
            endpoint = args[3][len(prefix):]
            calls.append(endpoint)
            self.assertIn(endpoint, responses)
            return SimpleNamespace(returncode=0, stdout=json.dumps(responses[endpoint]))

        def tick(minute, status="paused"):
            calls.clear()
            stamp = f"2026-12-25T20:{minute:02d}:00+00:00"
            jocontrol_handoff.monitor_once(jotasks.db, gh, stamp)
            row = self.row(req)
            self.assertEqual(row["id"], original["id"])
            self.assertEqual(row["status"], status)
            with jotasks.db() as conn:
                self.assertEqual(conn.execute("SELECT attempts FROM jobs WHERE id=?",
                                              (row["id"],)).fetchone()[0], 0)
            self.assertFalse(jotasks.run_next())
            return row

        observed = pilot.verified_observation(tick(30), req)
        self.assertEqual(observed["decision"], "EVENT_RECEIPT_UNCONFIRMED")
        refs.append({"ref": "refs/heads/" + prepared["claim_branch"],
                     "object": {"type": "commit", "sha": parent}})
        claimed = pilot.verified_observation(tick(33), req)
        self.assertEqual(claimed["decision"], "CLAIM_OBSERVED")
        self.assertNotIn("abort_report", claimed)
        payload, comment = self.abort_comment(prepared, trigger)
        payload["source"] = "WORK_SELF_REPORT"
        comments.append(comment | {"body": pilot.ABORT_MARKER + json.dumps(payload)})
        advisory = tick(36)
        self.assertEqual(pilot.verified_observation(advisory, req)["abort_report"]["payload"],
                         payload)
        self.assertNotIn("proof", advisory["record"])
        self.assertNotIn("source_receipt", advisory["record"])

        # A separate synthetic delivery replaces the advisory without resuming the job.
        head = "d" * 40
        work["head"]["sha"] = head
        responses["/commits/" + head] = {
            "sha": head, "parents": [{"sha": parent}],
            "commit": {"message": "Delivery\n\nJoTasks-Request: " + req
                       + "\nJoTasks-Scope: " + prepared["scope_sha256"]},
            "files": [{"filename": original["record"]["scope"]["paths"][0],
                       "status": "modified", "patch": "@@ -1 +1 @@\n-before\n+after"}],
        }
        listing = f"/actions/runs?head_sha={head}&event=pull_request&per_page=50"
        responses[listing] = {"total_count": 0, "workflow_runs": []}
        source = tick(39)["record"]
        self.assertIn("/commits/" + head, calls)
        self.assertNotIn(pilot.OBSERVATION_FIELD, source)
        self.assertNotIn("proof", source)
        self.assertEqual(source["source_receipt"], {
            "head": head, "run": None, "ci": "pending", "checked": "2026-12-25T20:39:00+00:00"})

        run = {"id": 123, "workflow_id": 990000000002, "event": "pull_request",
               "path": ".github/workflows/regression.yml", "head_sha": head,
               "pull_requests": [{"number": 99, "head": {"sha": head}}],
               "run_attempt": 1, "status": "in_progress", "conclusion": None}
        detail = "/actions/runs/123"
        responses[listing] = {"total_count": 1, "workflow_runs": [run]}
        responses[detail] = run
        pending = tick(42)["record"]
        self.assertNotIn("source_receipt", pending)
        self.assertNotIn(pilot.OBSERVATION_FIELD, pending)
        self.assertEqual(pending["proof"], {
            "head": head, "run": 123, "ci": "pending", "checked": "2026-12-25T20:42:00+00:00"})

        # Discovery looks green but the detail identifies a different PR.
        run.update(status="completed", conclusion="success")
        responses[detail] = run | {"pull_requests": [{"number": 100, "head": {"sha": head}}]}
        self.assertEqual(tick(45)["record"]["proof"], pending["proof"])
        self.assertIn(detail, calls)
        responses[detail] = run
        done = tick(48, "done")["record"]
        self.assertIn(detail, calls)
        self.assertNotIn(pilot.OBSERVATION_FIELD, done)
        self.assertNotIn("source_receipt", done)
        self.assertEqual(done["proof"], {
            "head": head, "run": 123, "ci": "passed", "checked": "2026-12-25T20:48:00+00:00"})
        self.assertEqual(tick(51, "done")["record"], done)
        self.assertEqual(calls, [])

    def test_monitor_reports_bound_abort_without_changing_lifecycle_or_grant(self):
        import jocontrol_work_pilot as pilot
        import jocontrol_tasks, jocontrol_view
        req,work,prepared,trigger=self.monitor_fixture()
        original=self.row(req)
        payload,comment=self.abort_comment(prepared,trigger)
        claim={"ref":"refs/heads/"+prepared["claim_branch"],
               "object":{"type":"commit","sha":prepared["expected_head_sha"]}}
        at="2026-12-25T20:30:00+00:00"
        with patch.object(jocontrol_handoff,"_read",
                          side_effect=[work,work,[trigger],[claim],work,[comment]]) as reads:
            jocontrol_handoff.monitor_once(jotasks.db,None,at)
        self.assertEqual(reads.call_args_list[-1].args[1],"/issues/162/comments?per_page=51&page=1")
        row=self.row(req)
        value=pilot.verified_observation(row,req)
        self.assertEqual(value["decision"],"CLAIM_OBSERVED")
        self.assertEqual(value["abort_report"]["payload"],payload)
        self.assertEqual(row["status"],"paused")
        self.assertEqual(pilot.export_preparation(row,req),prepared)
        self.assertEqual(row["record"]|{pilot.OBSERVATION_FIELD:None},
                         original["record"]|{pilot.OBSERVATION_FIELD:None})
        self.assertFalse(jotasks.run_next())
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        job=next(j for j in snap["jobs"] if j["id"]==row["id"])
        self.assertEqual(job["work_event_observation"],value)
        html=jocontrol_view.manual_work_detail(row,req,"csrf")
        self.assertIn("Gemeldeter Work-Abbruch",html)
        self.assertIn("Testumgebung konnte nicht eingerichtet werden.",html)
        self.assertIn("#issuecomment-1234",html)
        self.assertIn("Kein unabhängig bestätigter Work-Laufstatus",html)
        with jotasks.db() as c:
            self.assertEqual(c.execute("select attempts from jobs where id=?",(row["id"],)).fetchone()[0],0)
        # Disappearing/edited/unreadable reports do not remain current.
        with patch.object(jocontrol_handoff,"_read",
                          side_effect=[work,work,[trigger],[claim],work,OSError("offline")]):
            jocontrol_handoff.monitor_once(jotasks.db,None,"2026-12-25T20:33:00+00:00")
        self.assertNotIn("abort_report",pilot.verified_observation(self.row(req),req))
        self.assertEqual(self.row(req)["status"],"paused")

    def test_abort_report_rejects_foreign_edit_replay_and_conflicting_claim(self):
        import copy
        import jocontrol_work_pilot as pilot
        req,work,prepared,trigger=self.monitor_fixture()
        payload,comment=self.abort_comment(prepared,trigger)
        claim={"ref":"refs/heads/"+prepared["claim_branch"],
               "object":{"type":"commit","sha":prepared["expected_head_sha"]}}
        observed=pilot.event_observation(prepared,work,[trigger],[claim])
        at="2026-12-25T20:30:00+00:00"
        self.assertIsNotNone(pilot.parse_abort_report(prepared,observed,[comment],at))
        for key,value in (("request_id","a"*32),("scope_sha256","1"*64),
                          ("expected_head_sha","d"*40),("trigger_head","c"*40),
                          ("work_pr",True),("trigger_pr",163),("run_id","fake"),
                          ("code","EXECUTE_NOW"),("source","OTHER")):
            bad=comment|{"body":pilot.ABORT_MARKER+json.dumps(payload|{key:value})}
            with self.subTest(key=key):
                self.assertIsNone(pilot.parse_abort_report(prepared,observed,[bad],at))
        for bad in (comment|{"user":{"id":1,"login":"other"}},
                    comment|{"author_association":"MEMBER"},
                    comment|{"updated_at":"2026-12-25T20:26:00Z"},
                    comment|{"issue_url":pilot.ISSUE_REPO_URL+"/issues/163"},
                    comment|{"created_at":"2026-12-25T20:19:00Z","updated_at":"2026-12-25T20:19:00Z"},
                    comment|{"body":pilot.ABORT_MARKER+json.dumps(payload|{"execution_authorized":True})},
                    comment|{"body":comment["body"][:-1]+',"code":"TEST_SETUP_FAILED"}'}):
            self.assertIsNone(pilot.parse_abort_report(prepared,observed,[bad],at))
        self.assertIsNone(pilot.parse_abort_report(prepared,observed,[comment,comment],at))
        self.assertIsNone(pilot.parse_abort_report(prepared,observed,[{}]*50+[comment],at))
        self.assertIsNone(pilot.parse_abort_report(prepared,observed|{"claim":"CONFLICT"},[comment],at))
        self.assertIsNone(pilot.parse_abort_report(prepared,observed|{"work_head":"d"*40},[comment],at))
        self.assertIsNone(pilot.parse_abort_report(prepared,observed|{"trigger_candidates":observed["trigger_candidates"]*2},[comment],at))
        # A pre-reservation failure may be displayed only with no observed claim.
        pre,pre_comment=self.abort_comment(prepared,trigger,"BASELINE_TEST_FAILED")
        before=pilot.event_observation(prepared,work,[trigger],[])
        self.assertIsNotNone(pilot.parse_abort_report(prepared,before,[pre_comment],at))
        self.assertIsNone(pilot.parse_abort_report(prepared,observed,[pre_comment],at))
        self.assertIsNone(pilot.parse_abort_report(prepared,before,[comment],at))

    def test_pilot_preparation_is_nonexecuting_and_keeps_scope(self):
        import jocontrol_work_pilot as pilot
        fields = self.pilot_fixture()
        req = fields["request_id"]
        old = self.row(req)
        result = jotasks.owner_prepare_work_pilot(req)
        self.assertEqual(result["decision"], pilot.DECISION)
        self.assertIs(result["execution_authorized"], False)
        self.assertEqual(result["provider_dispatch"], "NONE")
        self.assertEqual(result["claim_branch"], "pilot/work-claim-" + req)
        self.assertEqual(result["scope_sha256"], old["record"]["scope"]["proposal_sha256"])
        self.assertEqual(result["base_sha"], old["record"]["pr_base_sha"])
        self.assertEqual(result["expected_head_sha"], BASE)
        self.assertEqual(result["allowed_test_file"], fields["paths"])
        new = self.row(req)
        self.assertEqual(new["status"], "paused")
        self.assertEqual(new["record"], old["record"] | {pilot.FIELD: result})
        self.assertFalse(jotasks.run_next())
        with self.assertRaises(pilot.PreparationBlocked), jotasks.db() as conn:
            pilot.prepare_once(conn, request_id=req, current_pull=self.current)
        with jotasks.db() as conn:
            self.assertEqual(jocontrol_handoff.start(conn, fields, "later"), req)
        self.assertEqual(self.row(req), new)

    def test_pilot_preparation_rejects_missing_approval_bad_branch_and_stale_parent(self):
        import copy
        import jocontrol_work_pilot as pilot
        fields = self.pilot_fixture()
        req = fields["request_id"]
        original = self.row(req)
        for change in ("head", "base", "branch", "draft", "repo"):
            snap = copy.deepcopy(self.current)
            if change == "head": snap["head"]["sha"] = "c"*40
            elif change == "base": snap["base"]["sha"] = "c"*40
            elif change == "branch": snap["head"]["ref"] = pilot.TARGET
            elif change == "draft": snap["draft"] = False
            else: snap["head"]["repo"]["full_name"] = "other/repo"
            with self.subTest(change=change):
                with self.assertRaises(pilot.PreparationBlocked), jotasks.db() as conn:
                    pilot.prepare_once(conn, request_id=req, current_pull=snap)
                self.assertEqual(self.row(req), original)
        for change in ("no_audit", "wrong_request", "proof", "monitor"):
            altered = copy.deepcopy(original["record"])
            if change == "no_audit": altered.pop("approval")
            elif change == "wrong_request": altered["approval"]["request_id_digest"] = "0"*64
            elif change == "proof": altered["proof"] = {}
            else: altered["monitor"] = False
            with self.subTest(change=change):
                with jotasks.db() as conn:
                    conn.execute("UPDATE jobs SET result=? WHERE id=?",
                                 (json.dumps(altered), original["id"]))
                before = self.row(req)
                with self.assertRaises(pilot.PreparationBlocked), jotasks.db() as conn:
                    pilot.prepare_once(conn, request_id=req, current_pull=self.current)
                self.assertEqual(self.row(req), before)

    def test_pilot_preparation_parallel_attempts_have_one_winner(self):
        import jocontrol_work_pilot as pilot
        fields = self.pilot_fixture()
        req = fields["request_id"]
        barrier = threading.Barrier(2)
        wins, errors = [], []
        def attempt():
            try:
                barrier.wait(timeout=8)
                with jotasks.db() as conn:
                    result = pilot.prepare_once(conn, request_id=req, current_pull=self.current)
                wins.append(result)
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for t in threads: t.start()
        for t in threads: t.join(12)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(len(wins), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], pilot.PreparationBlocked)
        self.assertEqual(self.row(req)["record"][pilot.FIELD], wins[0])
        self.assertEqual(self.row(req)["status"], "paused")

    def test_pilot_preparation_does_not_reassign_same_pr_or_work_branch(self):
        import jocontrol_work_pilot as pilot
        first = self.pilot_fixture()
        with jotasks.db() as conn:
            pilot.prepare_once(conn, request_id=first["request_id"], current_pull=self.current)
        second = self.pilot_fixture("e"*32, path="tests/test_planning_batch.py")
        before = self.row(second["request_id"])
        with self.assertRaises(pilot.PreparationBlocked), jotasks.db() as conn:
            pilot.prepare_once(conn, request_id=second["request_id"], current_pull=self.current)
        self.assertEqual(self.row(second["request_id"]), before)

    def test_pilot_preparation_rejects_documentation_scope(self):
        import jocontrol_work_pilot as pilot
        self.accept()
        before = self.row()
        with self.assertRaises(pilot.PreparationBlocked), jotasks.db() as conn:
            pilot.prepare_once(conn, request_id=REQ, current_pull=self.current)
        self.assertEqual(self.row(), before)

    def test_pilot_owner_read_failure_and_ci_observation_preserve_state(self):
        import jocontrol_work_pilot as pilot
        fields = self.pilot_fixture()
        req = fields["request_id"]
        old = self.row(req)
        with patch.object(jocontrol_handoff, "limited_gh", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                jotasks.owner_prepare_work_pilot(req)
        self.assertEqual(self.row(req), old)
        prepared = jotasks.owner_prepare_work_pilot(req)
        # Synthetic already-verified observation: test persistence only, not
        # a claim about a real GitHub CI or a new execution route.
        with jotasks.db() as conn:
            row = jocontrol_handoff.load(conn, req)
            jocontrol_handoff.save(conn, row,
                {"head":"c"*40, "run":None, "ci":"pending", "checked":"fixture"}, "fixture")
        new = self.row(req)
        self.assertEqual(new["record"][pilot.FIELD], prepared)
        self.assertEqual(new["record"]["approval"], old["record"]["approval"])
        self.assertEqual(new["record"]["scope"], old["record"]["scope"])
        self.assertEqual(new["status"], "paused")


if __name__ == "__main__":
    unittest.main()
