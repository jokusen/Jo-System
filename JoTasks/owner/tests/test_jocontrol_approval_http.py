"""Real HTTP form ingress + existing B1b/B1c owner, synthetic credentials only."""
import http.cookies
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import jocontrol_approval_http as webgate
import jocontrol_handoff
import jotasks

BASE = "b"*40
REQ = "a"*32
OTHER = "f"*32
SESSION = "s"*43
OTHER_SESSION = "t"*43
PASSWORD = "test-only-jotasks-password-123"
KEY = b"test-only-approval-hmac-key-123!"  # 32 bytes test-only; never production


def pull(head=BASE, base="a"*40, state="open", draft=True,
         repo="jo-reference-owner/JoTasks", ref="candidate"):
    return {
        "number":66,"state":state,"draft":draft,
        "head":{"sha":head,"repo":{"full_name":repo}},
        "base":{"sha":base,"repo":{"full_name":repo},"ref":ref},
    }


class HttpGateTests(unittest.TestCase):
    def setUp(self):
        # This test-only pseudo-host is NOT trusted by the deployed owner.
        self.enterContext(patch.object(
            jotasks, "TRUSTED_POST_HOSTS", jotasks.TRUSTED_POST_HOSTS | {"local"}))
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        root=Path(self.tmp)
        cfg=root/"cfg"
        data=root/"data"
        for name,value in dict(
            DATA=data,CFG=cfg,DB=data/"jobs.sqlite3",
            CONF=cfg/"config.json",BOOT=cfg/"pairing-code.txt",
            SESSIONS={SESSION:time.time()+3600,OTHER_SESSION:time.time()+3600},
            DEVELOPMENT_QUEUE_ATTEMPTS=[]
        ).items():
            self.enterContext(patch.object(jotasks,name,value))
        self.enterContext(patch.object(webgate,"_PREVIEWS",{}))
        self.enterContext(patch.object(webgate,"_CORRECTION_PREVIEWS",{}))
        jotasks.init()
        jotasks.set_password(PASSWORD)
        self.cookies=http.cookies.SimpleCookie("jt_session="+SESSION)
        self.current=pull()
        self.git_calls=[]
        def gh(*args):
            self.git_calls.append(args)
            self.assertEqual(args[:3],("api","--hostname","github.com"))
            self.assertEqual(args[3],"repos/jo-reference-owner/JoTasks/pulls/66")
            return SimpleNamespace(returncode=0,stdout=json.dumps(self.current))
        self.enterContext(patch.object(jocontrol_handoff,"limited_gh",side_effect=gh))
        with jotasks.db() as db:
            jocontrol_handoff.start(db,{
                "request_id":REQ,"pr":"66","parent":BASE,"title":"B1c UI test",
                "intent":"documentation_only","paths":"docs/safe_b1c.md",
                "scope_ack":"on",
            },"2026-11-12T00:00:00+00:00")
        # The new scoped form itself must first verify GitHub's real PR HEAD
        # and differing BASE; later tests count ONLY HTTP-preview calls.
        self.assertEqual(len(self.git_calls), 1)
        self.git_calls.clear()

    def keyfile(self, key=KEY):
        target=jotasks.CFG / webgate.KEY_BASENAME
        self.assertEqual(len(key),32)
        target.write_bytes(key)
        target.chmod(0o600)
        return target

    def request(self,path="/development?handoff="+REQ,form=None,
                *,origin="https://local",session=SESSION,csrf=None):
        handler=object.__new__(jotasks.Handler)
        handler.path=path
        body=urlencode(form or {}).encode()
        headers={
            "Host":"local","Origin":origin,
            "Content-Type":"application/x-www-form-urlencoded",
            "Content-Length":str(len(body)),
        }
        if session:
            headers["Cookie"]="jt_session="+session
        handler.headers=headers
        handler.rfile,handler.wfile=io.BytesIO(body),io.BytesIO()
        codes,hdr=[],{}
        handler.send_response=codes.append
        handler.send_header=hdr.__setitem__
        handler.end_headers=lambda:None
        (handler.do_GET if form is None else handler.do_POST)()
        return codes[0],hdr,handler.wfile.getvalue().decode("utf8")

    def csrf(self,session=SESSION):
        import jocontrol_forms
        return jocontrol_forms.csrf_token(session)

    def row(self):
        with jotasks.db() as db:
            return jocontrol_handoff.load(db,REQ)

    def preview(self,session=SESSION):
        result=self.request("/development/approval/preview",
                            {"csrf":self.csrf(session),"request_id":REQ},
                            session=session)
        return result

    def confirmation(self,session=SESSION):
        preview=webgate.view(session,REQ)
        self.assertIsNotNone(preview)
        return preview["confirmation"]

    def approve(self,*,session=SESSION,password=PASSWORD,confirmation=None):
        return self.request("/development/approval/confirm",{
            "csrf":self.csrf(session),"request_id":REQ,
            "password":password,
            "confirmation":(confirmation if confirmation is not None
                            else self.confirmation(session)),
        },session=session)

    def test_no_provisioned_key_is_closed_without_git_or_db_change(self):
        self.assertFalse(webgate.ready(jotasks.CFG))
        code,headers,page=self.request()
        self.assertEqual(code,200)
        self.assertIn("Hostschlüssel ist nicht bereitgestellt",page)
        self.assertNotIn("action=\"/development/approval/preview\"",page)
        self.assertEqual(self.preview()[0],503)
        self.assertEqual(self.git_calls,[])
        self.assertNotIn("approval",self.row()["record"])
        self.assertEqual(self.row()["status"],"paused")

    def test_provisioned_test_key_binds_html_preview_reauth_and_owner_receipt(self):
        self.keyfile()
        code,_,page=self.request()
        self.assertEqual(code,200)
        self.assertIn('action="/development/approval/preview"',page)
        self.assertEqual(self.preview()[0],303)
        detail=self.request()[2]
        self.assertIn('action="/development/approval/confirm"',detail)
        self.assertIn("docs/safe_b1c.md",detail)
        self.assertIn("b"*40,detail)
        self.assertIn(self.confirmation(),detail)
        self.assertNotIn(KEY.hex(),detail)
        self.assertNotIn(PASSWORD,detail)
        code,header,_=self.approve()
        self.assertEqual(code,303)
        self.assertEqual(header["Location"],"/development?handoff="+REQ)
        row=self.row()
        self.assertEqual(row["status"],"paused")
        self.assertEqual(row["attempts"] if "attempts" in row else 0,0)
        self.assertEqual(row["record"]["approval"]["code_execution"],"NONE")
        self.assertEqual(row["record"]["approval"]["provider_dispatch"],"NONE")
        self.assertNotIn(KEY.hex(),json.dumps(row))
        self.assertNotIn(PASSWORD,json.dumps(row))
        self.assertNotIn("mac_sha256",json.dumps(row))
        self.assertFalse(jotasks.run_next())
        code,_,detail=self.request()
        self.assertEqual(code,200)
        self.assertIn("Lokale B1c-Umfangsbestätigung erfasst",detail)
        self.assertNotIn('action="/development/approval/preview"',detail)
        self.assertNotIn('action="/development/approval/confirm"',detail)
        self.assertEqual(self.preview()[0],409)
        self.assertEqual(len(jotasks.list_jobs()),1)

    def test_csrf_origin_login_and_extra_fields_never_issue_receipt(self):
        self.keyfile()
        no_session=self.request("/development/approval/preview",
                                 {"csrf":self.csrf(),"request_id":REQ},session=None)
        self.assertEqual(no_session[0],401)
        for origin in ("https://another","", "null"):
            self.assertEqual(self.request("/development/approval/preview",{
                "csrf":self.csrf(),"request_id":REQ},origin=origin)[0],403)
        self.assertEqual(self.request("/development/approval/preview",{
            "csrf":"forged","request_id":REQ})[0],403)
        self.assertEqual(self.request("/development/approval/preview",{
            "csrf":self.csrf(),"request_id":REQ,"execute":"yes"})[0],409)
        self.assertEqual(self.git_calls,[])
        self.assertNotIn("approval",self.row()["record"])

    def test_other_session_cannot_view_or_consume_private_preview(self):
        self.keyfile()
        self.assertEqual(self.preview()[0],303)
        self.assertIsNone(webgate.view(OTHER_SESSION,REQ))
        otherpage=self.request(session=OTHER_SESSION)[2]
        self.assertNotIn('action="/development/approval/confirm"',otherpage)
        attack=self.request("/development/approval/confirm",{
            "csrf":self.csrf(OTHER_SESSION),"request_id":REQ,
            "password":PASSWORD,"confirmation":self.confirmation(SESSION),
        },session=OTHER_SESSION)
        self.assertEqual(attack[0],409)
        self.assertNotIn("approval",self.row()["record"])
        self.assertIsNotNone(webgate.view(SESSION,REQ))

    def test_password_failure_consumes_preview_no_resend_and_recovers(self):
        self.keyfile()
        self.assertEqual(self.preview()[0],303)
        self.assertEqual(self.approve(password="bad-password-123")[0],409)
        self.assertIsNone(webgate.view(SESSION,REQ))
        self.assertNotIn("approval",self.row()["record"])
        self.assertEqual(self.request("/development/approval/confirm",{
            "csrf":self.csrf(),"request_id":REQ,
            "password":PASSWORD,"confirmation":"dummy",
        })[0],409)
        jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
        self.assertEqual(self.preview()[0],303)
        self.assertEqual(self.approve()[0],303)
        self.assertEqual(self.row()["status"],"paused")

    def test_changed_github_head_denied_at_second_read(self):
        self.keyfile()
        self.assertEqual(self.preview()[0],303)
        self.current=pull(head="c"*40)
        self.assertEqual(self.approve()[0],409)
        self.assertNotIn("approval",self.row()["record"])
        self.assertEqual(len(jotasks.list_jobs()),1)

    def test_changed_github_target_ref_denied_at_second_read(self):
        self.keyfile()
        self.assertEqual(self.preview()[0],303)
        self.current=pull(ref="feature/retargeted")
        self.assertEqual(self.approve()[0],409)
        self.assertNotIn("approval",self.row()["record"])
        self.assertEqual(len(jotasks.list_jobs()),1)

    def test_expired_and_cross_request_preview_refused(self):
        state=object()
        from software_change_issuer_b1b import _TrustedPreviewState
        raw={
            "trusted_preview_state":_TrustedPreviewState(state,"a"*64),
            "decision":"PREVIEW_ONLY_NO_APPROVAL",
            "confirmation":"FREIGABE #66 aaaaaaaaaaaa",
            "issue_id":66,"repository":"jo-reference-owner/JoTasks",
            "base_sha":BASE,"proposal_sha256":"a"*64,
            "intent":"documentation_only","paths":["docs/safe_b1c.md"],
        }
        webgate.store(SESSION,REQ,state,raw,clock=100.0)
        self.assertIsNotNone(webgate.view(SESSION,REQ,clock=219.99))
        self.assertIsNone(webgate.view(SESSION,REQ,clock=220.0))
        with self.assertRaises(webgate.ApprovalUnavailable):
            webgate.take(SESSION,REQ,clock=220.01)
        webgate.store(SESSION,REQ,state,raw,clock=100.0)
        self.assertIsNone(webgate.view(SESSION,OTHER,clock=101.0))
        with self.assertRaises(webgate.ApprovalUnavailable):
            webgate.take(SESSION,OTHER,clock=101.0)
        self.assertIsNone(webgate.view(SESSION,REQ,clock=101.1))

    def test_key_requires_private_regular_owner_only_no_symlinks(self):
        key=self.keyfile()
        self.assertEqual(webgate.read_key(jotasks.CFG),KEY)
        for mode in (0o644,0o666,0o444,0o777):
            key.chmod(mode)
            with self.assertRaises(webgate.ApprovalUnavailable):
                webgate.read_key(jotasks.CFG)
        key.chmod(0o400)
        self.assertEqual(webgate.read_key(jotasks.CFG),KEY)
        key.unlink()
        key.symlink_to(jotasks.CONF)
        with self.assertRaises(webgate.ApprovalUnavailable):
            webgate.read_key(jotasks.CFG)
        key.unlink()
        key.write_bytes(b"bad")
        key.chmod(0o600)
        with self.assertRaises(webgate.ApprovalUnavailable):
            webgate.read_key(jotasks.CFG)
        key.unlink()
        key.write_bytes(KEY)
        key.chmod(0o600)
        jotasks.CFG.chmod(0o755)
        with self.assertRaises(webgate.ApprovalUnavailable):
            webgate.read_key(jotasks.CFG)

    def test_missing_key_on_confirmation_discards_prior_trusted_preview(self):
        key=self.keyfile()
        self.assertEqual(self.preview()[0],303)
        self.assertIsNotNone(webgate.view(SESSION,REQ))
        key.unlink()
        self.assertEqual(self.approve()[0],503)
        self.assertIsNone(webgate.view(SESSION,REQ))
        self.assertNotIn("approval",self.row()["record"])

    def test_public_approval_get_or_general_json_post_is_not_an_api(self):
        self.keyfile()
        self.assertEqual(self.request("/development/approval/confirm")[0],404)
        self.assertEqual(self.request("/development/approval/preview")[0],404)
        code,_,body=self.request("/development/approval/confirm",
                                 {"csrf":self.csrf(),"request_id":REQ,
                                  "password":PASSWORD,"confirmation":"anything"})
        self.assertEqual(code,409)
        self.assertNotIn("approval",self.row()["record"])

    def test_parent_symlink_and_hardlink_never_become_approval_keys(self):
        key=self.keyfile()
        mirror=jotasks.CFG/"other-link.key"
        os.link(key,mirror)
        with self.assertRaises(webgate.ApprovalUnavailable):
            webgate.read_key(jotasks.CFG)
        mirror.unlink()
        root=jotasks.CFG.parent
        fake=root/"config-link"
        fake.symlink_to(jotasks.CFG, target_is_directory=True)
        with self.assertRaises(webgate.ApprovalUnavailable):
            webgate.read_key(fake)

    def test_same_owner_approval_attempts_are_rate_limited(self):
        self.keyfile()
        for i in range(5):
            self.assertEqual(self.preview()[0],303)
        self.assertEqual(self.preview()[0],429)
        self.assertNotIn("approval",self.row()["record"])
        self.assertEqual(len(jotasks.list_jobs()),1)

    def test_logout_revokes_session_scoped_preview(self):
        self.keyfile()
        self.assertEqual(self.preview()[0],303)
        self.assertIsNotNone(webgate.view(SESSION,REQ))
        # This uses the real existing JSON logout path, not an invented
        # approval endpoint.
        handler=object.__new__(jotasks.Handler)
        handler.path="/api/logout"
        body=b"{}"
        handler.headers={
            "Host":"local","Origin":"https://local",
            "X-JoTasks":"1","Cookie":"jt_session="+SESSION,
            "Content-Type":"application/json",
            "Content-Length":str(len(body)),
        }
        handler.rfile,handler.wfile=io.BytesIO(body),io.BytesIO()
        codes,hdr=[],{}
        handler.send_response=codes.append
        handler.send_header=hdr.__setitem__
        handler.end_headers=lambda:None
        handler.do_POST()
        self.assertEqual(codes,[200])
        self.assertIsNone(webgate.view(SESSION,REQ))
        self.assertEqual(self.preview()[0],401)
        self.assertNotIn("approval",self.row()["record"])

    def test_key_reader_never_creates_or_logs_secret(self):
        before=set(jotasks.CFG.iterdir())
        self.assertFalse(webgate.ready(jotasks.CFG))
        self.assertEqual(set(jotasks.CFG.iterdir()),before)
        with self.assertRaises(webgate.ApprovalUnavailable) as ex:
            webgate.read_key(jotasks.CFG)
        self.assertNotIn(str(jotasks.CFG),str(ex.exception))
        self.assertNotIn(KEY.decode("ascii"),str(ex.exception))

    def correction_fixture(self):
        import ai_software as ai, codex_jobs as c, intervals_ci_contract as baseline
        import hashlib
        task=c.Task('1'*32,baseline.BASELINE_SHA,kind=ai.KIND)
        job=jotasks.queue_codex_task(task)
        bound=ai.request(task.request_id,task.parent_sha)
        source='def merge_intervals(intervals): return []'
        candidate=ai.candidate(json.dumps(dict(task_id=task.request_id,
            parent_sha=task.parent_sha,spec_sha256=bound['spec_sha256'],
            path=ai.PATH,content=source)),bound)
        evidence={k:v for k,v in candidate.items() if k not in ('schema','phase','hardware_action')}
        evidence.update(functional_tests='FAILED',functional_reason='FUNCTIONAL_TEST_REJECTED',
            functional_receipt=dict(schema='jotasks-functional-gate-v1',
                task_id=task.request_id,parent_sha=task.parent_sha,
                verifier_sha256=ai.VERIFIER_SHA256,source_sha256=hashlib.sha256(source.encode()).hexdigest(),
                functional_pass=False,error_class='AssertionError'))
        with jotasks.db() as conn:
            c._finish(conn,job,'VALIDATION_REQUIRED','APPSERVER_RESULT_REQUIRES_VALIDATION',
                jotasks.now(),**evidence)
            self.assertIsNotNone(c.register_correction_draft(conn,job,jotasks.now()))
        remote=dict(full_name=baseline.REPOSITORY,id=baseline.REPOSITORY_ID,
            visibility="private",archived=False)
        ref=dict(ref="refs/heads/main",object=dict(type="commit",sha=baseline.BASELINE_SHA))
        calls=[]
        def api(target,path):
            self.assertEqual(target.repository,baseline.REPOSITORY)
            calls.append(path)
            return {"":remote,"git/ref/heads/main":ref}[path]
        self.enterContext(patch.object(jotasks.github_delivery,"GitHubCLI",
            return_value=SimpleNamespace(_api=api)))
        return job,remote,ref,calls

    def correction_preview(self,job,**kw):
        session=kw.get("session",SESSION)
        return self.request("/development/correction/preview",
            {"csrf":self.csrf(session or SESSION),"job_id":str(job)},**kw)

    def correction_confirmation(self,job,session=SESSION):
        state=webgate._CORRECTION_PREVIEWS[session]
        self.assertEqual(state[1],job)
        return state[4]

    def correction_confirm(self,job,confirmation,*,session=SESSION,password=PASSWORD,**kw):
        return self.request("/development/correction/confirm",
            {"csrf":self.csrf(session or SESSION),"job_id":str(job),
             "password":password,"confirmation":confirmation},session=session,**kw)

    def correction_count(self):
        with jotasks.db() as conn:
            return conn.execute('SELECT count(*) FROM codex_correction_consents').fetchone()[0]

    def test_correction_dialog_complete_nonexecuting_path(self):
        job,remote,ref,calls=self.correction_fixture()
        self.assertNotIn('action="/development/correction/preview"',self.request("/development")[2])
        self.assertEqual(self.correction_preview(job)[0],503)
        self.assertEqual(calls,[])
        self.keyfile()
        self.assertIn('action="/development/correction/preview"',self.request("/development")[2])
        code,_,page=self.correction_preview(job)
        self.assertEqual(code,200)
        for label in ('intervals.py','Beantragt: maximal ein Korrekturversuch. Autorisiert: null.',
                      ref['object']['sha'],'157-Fälle-Prüfer','action="/development/correction/confirm"'):
            self.assertIn(label,page)
        self.assertNotIn(KEY.hex(),page)
        self.assertNotIn(PASSWORD,page)
        confirmation=self.correction_confirmation(job)
        self.assertIn(confirmation,page)
        self.assertEqual(self.correction_confirm(job,confirmation)[0],303)
        self.assertEqual(calls,["","git/ref/heads/main"]*2)
        self.assertEqual(self.correction_count(),1)
        self.assertIn("Zustimmung erfasst · Ausführung gesperrt",self.request("/development")[2])
        self.assertNotIn('action="/development/correction/preview"',self.request("/development")[2])
        with jotasks.db() as conn:
            audit=dict(conn.execute('SELECT * FROM codex_correction_consents').fetchone())
            self.assertNotIn('mac_sha256',json.dumps(audit))
            self.assertEqual(conn.execute('SELECT attempts FROM codex_correction_drafts').fetchone()[0],0)
        self.assertFalse(jotasks.run_next())
        self.assertEqual(len(jotasks.list_jobs()),2)
        jotasks.init(recover_running=True)
        self.assertEqual(self.correction_count(),1)
        self.assertFalse(jotasks.run_next())

    def test_correction_dialog_origin_csrf_session_and_replay(self):
        job,remote,ref,calls=self.correction_fixture()
        self.keyfile()
        self.assertEqual(self.correction_preview(job,session=None)[0],401)
        self.assertEqual(self.correction_preview(job,origin="https://another")[0],403)
        self.assertEqual(self.request("/development/correction/preview",
            {"csrf":"invalid","job_id":str(job)})[0],403)
        self.assertEqual(self.request("/development/correction/preview",
            {"csrf":self.csrf(),"job_id":str(job),"execute":"yes"})[0],409)
        self.assertEqual(calls,[])
        self.assertEqual(self.correction_preview(job)[0],200)
        confirmation=self.correction_confirmation(job)
        self.assertEqual(self.correction_confirm(job,confirmation,session=OTHER_SESSION)[0],409)
        self.assertEqual(self.correction_count(),0)
        self.assertEqual(self.correction_confirm(job,confirmation,password="wrong-password-123")[0],409)
        self.assertEqual(self.correction_confirm(job,confirmation)[0],409)
        self.assertEqual(self.correction_count(),0)

    def test_correction_dialog_stale_base_key_and_preview_denied(self):
        job,remote,ref,calls=self.correction_fixture()
        key=self.keyfile()
        self.assertEqual(self.correction_preview(job)[0],200)
        confirmation=self.correction_confirmation(job)
        ref["object"]["sha"]="c"*40
        self.assertEqual(self.correction_confirm(job,confirmation)[0],409)
        ref["object"]["sha"]=__import__("intervals_ci_contract").BASELINE_SHA
        jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
        self.assertEqual(self.correction_preview(job)[0],200)
        confirmation=self.correction_confirmation(job)
        key.write_bytes(b"y"*32)
        self.assertEqual(self.correction_confirm(job,confirmation)[0],409)
        key.write_bytes(KEY)
        self.assertEqual(self.correction_preview(job)[0],200)
        confirmation=self.correction_confirmation(job)
        with jotasks.db() as conn:
            conn.execute('UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=?',(job,))
        self.assertEqual(self.correction_confirm(job,confirmation)[0],409)
        self.assertEqual(self.correction_count(),0)

    def test_correction_preview_expiry_and_logout(self):
        job,remote,ref,calls=self.correction_fixture()
        self.keyfile()
        with jotasks.db() as conn:
            draft=__import__("codex_jobs").registered_correction_draft(conn,job)
        confirmation=webgate.store_correction(SESSION,draft,KEY,clock=100)
        with self.assertRaises(webgate.ApprovalUnavailable):
            webgate.take_correction(SESSION,job,KEY,clock=220)
        self.assertEqual(self.correction_preview(job)[0],200)
        confirmation=self.correction_confirmation(job)
        webgate.discard(SESSION)
        self.assertEqual(self.correction_confirm(job,confirmation)[0],409)
        self.assertEqual(self.correction_count(),0)

    def test_correction_session_revoked_during_remote_read(self):
        job,remote,ref,calls=self.correction_fixture()
        self.keyfile()
        self.assertEqual(self.correction_preview(job)[0],200)
        confirmation=self.correction_confirmation(job)
        original=jotasks._correction_remote_parent
        def revoked():
            value=original()
            jotasks.SESSIONS.pop(SESSION,None)
            webgate.discard(SESSION)
            return value
        with patch.object(jotasks,"_correction_remote_parent",side_effect=revoked):
            self.assertEqual(self.correction_confirm(job,confirmation)[0],409)
        self.assertEqual(self.correction_count(),0)

    def work_pilot_fixture(self, approved=True):
        import jocontrol_work_pilot as pilot
        # The default documentation request remains untouched.
        self.current=pull(ref=pilot.TARGET)
        self.current["head"]["ref"]="pilot/work-task-http-fixture"
        with jotasks.db() as conn:
            jocontrol_handoff.start(conn, {
                "request_id":OTHER,"pr":"66","parent":BASE,
                "title":"Offline Work pilot fixture","intent":"test_only",
                "paths":"tests/test_handoff_ci_observation.py",
                "scope_ack":"on","monitor":"on",
            },"2026-11-12T00:00:00+00:00")
        self.keyfile()
        if approved:
            self.assertEqual(self.request("/development/approval/preview",{
                "csrf":self.csrf(),"request_id":OTHER})[0],303)
            preview=webgate.view(SESSION,OTHER)
            self.assertEqual(self.request("/development/approval/confirm",{
                "csrf":self.csrf(),"request_id":OTHER,"password":PASSWORD,
                "confirmation":preview["confirmation"]})[0],303)
        jotasks.DEVELOPMENT_QUEUE_ATTEMPTS.clear()
        self.git_calls.clear()

    def work_row(self):
        with jotasks.db() as conn:
            return jocontrol_handoff.load(conn,OTHER)

    def work_prepare(self, **kwargs):
        return self.request("/development/handoff/work-prepare",
                            {"csrf":self.csrf(),"request_id":OTHER},**kwargs)

    def test_work_pilot_authenticated_preparation_and_non_authorizing_export(self):
        import html
        import jocontrol_work_pilot as pilot
        self.work_pilot_fixture()
        before=self.work_row()
        page=self.request("/development?handoff="+OTHER)[2]
        self.assertIn('action="/development/handoff/work-prepare"',page)
        self.assertNotIn('id="work-preparation"',page)
        code,headers,_=self.work_prepare()
        self.assertEqual(code,303)
        self.assertEqual(headers["Location"],"/development?handoff="+OTHER)
        self.assertEqual(len(self.git_calls),1)
        row=self.work_row()
        self.assertEqual(row["status"],"paused")
        prepared=row["record"][pilot.FIELD]
        self.assertEqual(row["record"],before["record"]|{pilot.FIELD:prepared})
        self.assertFalse(prepared["execution_authorized"])
        self.assertEqual(prepared["provider_dispatch"],"NONE")
        self.assertEqual(prepared["decision"],pilot.DECISION)
        page=self.request("/development?handoff="+OTHER)[2]
        self.assertNotIn('id="work-prompt"',page)
        self.assertNotIn('action="/development/handoff/work-prepare"',page)
        raw=re.search(r'<textarea id="work-preparation" readonly rows="12">(.*?)</textarea>',page,re.S)
        self.assertIsNotNone(raw)
        self.assertEqual(json.loads(html.unescape(raw.group(1))),prepared)
        for forbidden in (KEY.hex(),PASSWORD,"approval_id_fingerprint","mac_sha256"):
            self.assertNotIn(forbidden,html.unescape(raw.group(1)))
        self.assertFalse(jotasks.run_next())
        self.assertEqual(len(jotasks.list_jobs()),2)
        self.assertEqual(self.work_prepare()[0],400)
        self.assertEqual(self.work_row(),row)

    def test_work_pilot_no_approval_no_preparation(self):
        self.work_pilot_fixture(approved=False)
        before=self.work_row()
        self.assertNotIn('action="/development/handoff/work-prepare"',
                         self.request("/development?handoff="+OTHER)[2])
        self.assertEqual(self.work_prepare()[0],400)
        self.assertEqual(self.work_row(),before)

    def test_work_pilot_form_rejects_unauthorized_requests_without_remote_read(self):
        self.work_pilot_fixture()
        before=self.work_row()
        self.assertEqual(self.work_prepare(session=None)[0],401)
        self.assertEqual(self.work_prepare(origin="https://another")[0],403)
        self.assertEqual(self.request("/development/handoff/work-prepare",{
            "csrf":"forged","request_id":OTHER})[0],403)
        self.assertEqual(self.request("/development/handoff/work-prepare",{
            "csrf":self.csrf(),"request_id":OTHER,"execution_authorized":"true"})[0],400)
        self.assertEqual(self.git_calls,[])
        self.assertEqual(self.work_row(),before)

    def test_work_pilot_stale_remote_and_revoked_session_denied(self):
        self.work_pilot_fixture()
        before=self.work_row()
        self.current["head"]["sha"]="c"*40
        self.assertEqual(self.work_prepare()[0],400)
        self.assertEqual(self.work_row(),before)
        self.current["head"]["sha"]=BASE
        original=jocontrol_handoff.limited_gh
        def revoked(*args):
            value=original(*args)
            jotasks.SESSIONS.pop(SESSION,None)
            return value
        with patch.object(jocontrol_handoff,"limited_gh",side_effect=revoked):
            self.assertEqual(self.work_prepare()[0],400)
        self.assertEqual(self.work_row(),before)

    def test_work_pilot_tampered_export_never_offers_manual_replay(self):
        import copy
        import jocontrol_work_pilot as pilot
        import jocontrol_view
        self.work_pilot_fixture()
        self.assertEqual(self.work_prepare()[0],303)
        row=self.work_row()
        for field,value in (("execution_authorized",True),("job_id",True),
                            ("allowed_test_file","tests/other.py"),
                            ("claim_branch","pilot/other"),
                            ("unexpected","private")):
            with self.subTest(field=field):
                altered=copy.deepcopy(row)
                altered["record"][pilot.FIELD][field]=value
                self.assertIsNone(pilot.export_preparation(altered,OTHER))
                page=jocontrol_view.manual_work_detail(altered,OTHER,self.csrf())
                self.assertNotIn('id="work-preparation"',page)
                self.assertNotIn('id="work-prompt"',page)
                self.assertIn("Nicht übergeben",page)
        completed=copy.deepcopy(row)
        completed["status"]="done"
        self.assertIsNone(pilot.export_preparation(completed,OTHER))

if __name__=="__main__":
    unittest.main()
