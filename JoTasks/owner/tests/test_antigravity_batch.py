"""One real SQLite owner; synthetic provider and GitHub only."""
import copy
import http.cookies
import io
import re
import time
from urllib.parse import urlencode
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import antigravity_batch as b
import jocontrol_handoff as handoff
import jocontrol_work_pilot as pilot
import jotasks
from test_work_issue_preview import BASE, issue, pull

KEY = b"synthetic test key only, never a real credential"
PASSWORD = "synthetic-password-for-local-test"
AT = "2026-12-28T04:30:00+00:00"

class BatchTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg=root/"cfg"; data=root/"data"
        for k,v in dict(CFG=cfg,DATA=data,DB=data/"jobs.sqlite3",CONF=cfg/"config.json",
                        BOOT=cfg/"pairing-code.txt").items():
            self.enterContext(patch.object(jotasks,k,v))
        jotasks.init()
        self.cfg=cfg
        self.config={"synthetic_config":True}
        self.items=[issue(205,86,test_file="tests/test_work_source_capsule.py"),
                    issue(206,85,test_file="tests/test_handoff_ci_observation.py",depends_on=[205])]
        self.pulls=[pull(207,"pilot/work-task-issue-205"),pull(208,"pilot/work-task-issue-206")]
        self.pulls[1]["head"]["sha"]="e"*40
        self.plan={"schema":"native-development-batch-v1","base":BASE,
                   "config_sha256":b.digest(self.config),"model":b.provider.MODEL,
                   "cost_policy":"NATIVE_SUBSCRIPTION_NO_EXTRA_CREDITS","tasks":[]}
        for item,pr in zip(self.items,self.pulls):
            candidate=pilot._issue_candidate(item,BASE)
            form,record=pilot.describe_registration({"issue":str(item["number"]),
               "pr":str(pr["number"]),"scope_ack":"on",
               "selection_sha256":candidate["selection_sha256"]},item,pr,
               current_base=BASE,checked_base=BASE)
            self.plan["tasks"].append({"form":form,"record":record,"tree":"d"*40,
                "archive_sha256":"a"*64,"task_sha256":"b"*64,"launcher_sha256":"c"*64,
                "baseline_tests":75,"task":"Synthetic test task."})
        self.described=self.enterContext(patch.object(b,"describe",side_effect=lambda *a,**k:
                                                        (copy.deepcopy(self.plan),copy.deepcopy(self.pulls))))
        self.enterContext(patch.object(b,"read_config",return_value=self.config))
        self.enterContext(patch("jocontrol_approval_http.read_key",return_value=KEY))
        self.enterContext(patch.object(b.project_resource_gate,"reasons",return_value=()))
        self.enterContext(patch.dict(b._PREVIEWS,{},clear=True))
        self.now=1000
        self.calls=[]
        self.remote=copy.deepcopy(self.pulls)
        self.commits={}
        self.runs={}
        def gh(*args):
            endpoint=args[3].removeprefix("repos/jo-reference-owner/JoTasks")
            if endpoint=="/branches/"+pilot.TARGET:
                v={"name":pilot.TARGET,"commit":{"sha":BASE}}
            elif endpoint.startswith("/issues/"):
                v=next(x for x in self.items if x["number"]==int(endpoint.split("/")[-1]))
            elif endpoint.startswith("/pulls/"):
                v=next(x for x in self.remote if x["number"]==int(endpoint.split("/")[-1]))
            elif endpoint.startswith("/commits/"):
                v=self.commits[endpoint.split("/")[-1]]
            elif endpoint.startswith("/actions/runs?"):
                head=endpoint.split("head_sha=")[1].split("&")[0]
                v={"total_count":1,"workflow_runs":[self.runs[head]]}
            elif endpoint.startswith("/actions/runs/"):
                v=next(r for r in self.runs.values() if r["id"]==int(endpoint.split("/")[-1]))
            else:raise AssertionError(endpoint)
            return SimpleNamespace(returncode=0,stdout=json.dumps(v))
        self.gh=gh
        def execute(db_path,cfg,task,p,**kw):
            kw["owner_check"]()
            i=len(self.calls); self.calls.append(p["work_pr"])
            head="f"*40 if i==0 else "1"*40 if i==1 else format(i,"x").zfill(40)
            tree=("c"*40 if i==0 else "2"*40 if i==1 else format(i+2,"x").zfill(40))
            self.remote[i]["head"]["sha"]=head
            self.commits[head]={"sha":head,"parents":[{"sha":p["expected_head_sha"]}],
                "commit":{"tree":{"sha":tree},"message":"JoTasks-Request: "+p["request_id"]+
                          "\nJoTasks-Scope: "+p["scope_sha256"]},
                "files":[{"filename":p["allowed_test_file"],"status":"modified","patch":"+test"}]}
            self.runs[head]={"id":123+i,"event":"pull_request","workflow_id":990000000002,
                "path":".github/workflows/regression.yml","head_sha":head,
                "pull_requests":[{"number":p["work_pr"],"head":{"sha":head}}],
                "run_attempt":1,"status":"in_progress","conclusion":None}
            return {"head":head,"tree":tree,"request_sha256":"a"*64,"source_sha256":"b"*64,
                    "task_sha256":task["task_sha256"],"output_sha256":"c"*64,
                    "baseline":{"tests":75},"functional":{"tests":78}}
        self.execute=self.enterContext(patch.object(b,"execute",side_effect=execute))

    def rows(self):
        with jotasks.db() as conn:return [dict(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id")]
    def approve(self,**changes):
        plan,phrase=b.preview(self.cfg,"test-session")
        return b.admit(jotasks.db,self.cfg,"test-session",**({
            "supplied_digest":b.digest(plan),"supplied_confirmation":phrase,
            "password":PASSWORD,"password_verifier":lambda p:p==PASSWORD,
            "session_check":lambda:True,"origin_verified":True,"key":KEY,"at":AT}|changes))
    def tick(self):
        answer=b.tick(jotasks.db,jotasks.DB,self.cfg,lambda:AT,gh=self.gh,clock=lambda:self.now)
        self.now+=31
        return answer
    def state(self):
        return json.loads(self.rows()[0]["result"])
    def green(self):
        self.runs[next(reversed(self.runs))].update(status="completed",conclusion="success")

    def test_one_real_admission_then_two_ordered_turns_and_exact_ci(self):
        plan,phrase=b.preview(self.cfg,"preview-only")
        self.assertIn("AUSFUEHREN",phrase)
        self.assertEqual(self.rows(),[])
        parent=self.approve()
        rows=self.rows()
        self.assertEqual([x["status"] for x in rows],["queued","paused","paused"])
        self.assertEqual(self.calls,[])
        self.assertEqual(parent,rows[0]["id"])
        for row in rows[1:]:
            record=json.loads(row["result"])
            self.assertEqual(record[b.FIELD],parent)
            self.assertIs(record["monitor"],False)
            self.assertIn("approval",record)
            self.assertIn(pilot.FIELD,record)
        self.assertTrue(self.tick())
        self.assertEqual(self.calls,[207])
        self.assertEqual(self.state()["phase"],"await_ci")
        self.assertTrue(self.tick()) # pending must not reissue provider
        self.assertEqual(self.calls,[207])
        self.green()
        self.assertTrue(self.tick())
        self.assertEqual([x["status"] for x in self.rows()],["queued","done","paused"])
        self.assertEqual(self.state()["index"],1)
        self.assertTrue(self.tick())
        self.assertEqual(self.calls,[207,208])
        self.green()
        self.assertTrue(self.tick())
        self.assertEqual([x["status"] for x in self.rows()],["done","done","done"])
        self.assertEqual(len(self.state()["receipts"]),2)
        self.assertEqual(self.rows()[0]["attempts"],1)
        self.assertFalse(self.tick())

    def add_third_task(self):
        item=issue(209,99,test_file="tests/test_work_source_capsule.py",depends_on=[206])
        pr=pull(210,"pilot/work-task-issue-209");pr["head"]["sha"]="9"*40
        candidate=pilot._issue_candidate(item,BASE)
        form,record=pilot.describe_registration({"issue":str(item["number"]),
            "pr":str(pr["number"]),"scope_ack":"on",
            "selection_sha256":candidate["selection_sha256"]},item,pr,
            current_base=BASE,checked_base=BASE)
        self.items.append(item);self.pulls.append(pr);self.remote.append(copy.deepcopy(pr))
        self.plan["tasks"].append({"form":form,"record":record,"tree":"d"*40,
            "archive_sha256":"a"*64,"task_sha256":"b"*64,"launcher_sha256":"c"*64,
            "baseline_tests":75,"task":"Synthetic third task."})

    def test_one_task_is_a_complete_batch(self):
        self.plan["tasks"]=self.plan["tasks"][:1];self.pulls=self.pulls[:1]
        self.approve();self.tick();self.green();self.tick()
        self.assertEqual(self.calls,[207])
        self.assertEqual([x["status"] for x in self.rows()],["done","done"])
        self.assertEqual(len(self.state()["receipts"]),1)
        self.assertFalse(self.tick())

    def test_three_tasks_one_approval_and_exact_sequential_ci(self):
        self.add_third_task()
        self.assertEqual(b.ordered_tasks(self.plan["tasks"][::-1],self.pulls[::-1]),
                         (self.plan["tasks"],self.pulls))
        verified=[]
        self.approve(password_verifier=lambda p:verified.append(p) or p==PASSWORD)
        self.assertEqual(verified,[PASSWORD])
        self.assertEqual(len(self.rows()),4)
        for index in range(3):
            self.tick();self.tick()
            self.assertEqual(len(self.calls),index+1)
            self.green();self.tick()
            self.assertEqual(len(self.state()["receipts"]),index+1)
        self.assertEqual(self.calls,[207,208,210])
        self.assertEqual([x["status"] for x in self.rows()],["done"]*4)
        self.assertEqual(self.rows()[0]["attempts"],1)
        self.assertFalse(self.tick())

    def test_order_prefers_priority_among_ready_tasks_and_rejects_bad_graph(self):
        self.add_third_task();tasks=copy.deepcopy(self.plan["tasks"])
        third=tasks[2]["record"]["issue_binding"];third.pop("depends_on")
        ordered,pulls=b.ordered_tasks(tasks,self.pulls)
        self.assertEqual([x["record"]["issue_binding"]["issue"] for x in ordered],[209,205,206])
        self.assertEqual([x["number"] for x in pulls],[210,207,208])
        third["depends_on"]=[999]
        with self.assertRaisesRegex(ValueError,"NATIVE_DEPENDENCY_NOT_IN_PLAN"):
            b.ordered_tasks(tasks,self.pulls)
        third["depends_on"]=[206];tasks[0]["record"]["issue_binding"]["depends_on"]=[209]
        with self.assertRaisesRegex(ValueError,"NATIVE_DEPENDENCY_CYCLE"):
            b.ordered_tasks(tasks,self.pulls)
        with self.assertRaisesRegex(ValueError,"NATIVE_DUPLICATE_TASK"):
            b.ordered_tasks([tasks[0],tasks[0]],self.pulls[:2])
        self.assertEqual(self.rows(),[]);self.assertEqual(self.calls,[])

    def test_failed_or_wrong_tree_never_unlocks_second(self):
        self.approve();self.tick();self.green()
        self.commits["f"*40]["commit"]["tree"]["sha"]="9"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.calls,[207])
        self.assertEqual([x["status"] for x in self.rows()],["failed","paused","paused"])
        self.assertFalse(self.tick())

    def test_predecessor_ci_rerun_failure_blocks_successor(self):
        self.approve();self.tick();self.green();self.tick()
        self.runs["f"*40].update(run_attempt=2,conclusion="failure")
        self.assertTrue(self.tick())
        self.assertEqual(self.calls,[207])
        self.assertEqual([x["status"] for x in self.rows()],["failed","done","paused"])

    def test_real_scope_and_password_rejected_before_registration(self):
        for bad in ({"password":"wrong"},{"origin_verified":False},{"session_check":lambda:False},
                    {"supplied_confirmation":"bad"},{"supplied_digest":"0"*64}):
            with self.subTest(bad=list(bad)),self.assertRaises(ValueError):
                self.approve(**bad)
            self.assertEqual(self.rows(),[])
        self.assertEqual(self.calls,[])

    def test_one_password_check_for_both_receipts(self):
        calls=[]
        def verify(password):
            calls.append(password)
            return password==PASSWORD
        self.approve(password_verifier=verify)
        self.assertEqual(calls,[PASSWORD])
        self.assertEqual([x["status"] for x in self.rows()],["queued","paused","paused"])

    def test_missing_password_requires_trusted_recent_login(self):
        for callback in (None,lambda:False,lambda:1):
            with self.subTest(callback=callback),self.assertRaises(ValueError):
                self.approve(password=None,recent_login_check=callback)
            self.assertEqual(self.rows(),[])
        with self.assertRaises(ValueError):
            self.approve(password="bad",recent_login_check=lambda:True)
        self.assertEqual(self.rows(),[])

    def browser_request(self,path,fields,*,token="",json_body=False,origin=None):
        host="localhost:8782"
        h=object.__new__(jotasks.Handler)
        h.path=path
        raw=(json.dumps(fields) if json_body else urlencode(fields)).encode()
        h.headers={"Host":host,"Origin":origin or "https://"+host,
                   "Content-Type":"application/json" if json_body else "application/x-www-form-urlencoded",
                   "X-JoTasks":"1","Content-Length":str(len(raw))}
        if token:h.headers["Cookie"]="jt_session="+token
        h.rfile,h.wfile=io.BytesIO(raw),io.BytesIO()
        statuses,headers=[],{}
        h.send_response=statuses.append;h.send_header=headers.__setitem__
        h.end_headers=lambda:None
        h.do_POST()
        return statuses[0],headers,h.wfile.getvalue().decode()

    def browser_login(self):
        status,headers,_=self.browser_request("/api/login",{"password":PASSWORD},json_body=True)
        self.assertEqual(status,200)
        return http.cookies.SimpleCookie(headers["Set-Cookie"])["jt_session"].value

    def browser_scope(self,token):
        import jocontrol_forms
        csrf=jocontrol_forms.csrf_token(token)
        status,_,page=self.browser_request("/development/native/preview",{"csrf":csrf},token=token)
        self.assertEqual(status,200)
        return page,{"csrf":csrf,"plan_sha256":b.digest(self.plan),
                     "confirmation":b.confirmation(self.plan)}

    def browser_context(self):
        self.enterContext(patch.object(jotasks,"SESSIONS",{}))
        self.enterContext(patch.object(jotasks,"RECENT_LOGIN",{}))
        self.enterContext(patch.object(jotasks,"ATTEMPTS",[]))
        self.enterContext(patch.object(jotasks,"_development_write_allowed",return_value=True))
        jotasks.set_password(PASSWORD)

    def test_browser_three_task_plan_needs_only_one_login(self):
        self.add_third_task();self.browser_context()
        with patch.object(jotasks,"verify_password",wraps=jotasks.verify_password) as verifier:
            token=self.browser_login()
            page,fields=self.browser_scope(token)
            self.assertIn("3 exakt gebundene Testaufträge",page)
            self.assertNotIn("type='password'",page)
            self.assertEqual(self.rows(),[])
            self.assertEqual(self.browser_request("/development/native/confirm",fields,token=token)[0],303)
            self.assertEqual(verifier.call_count,1)
        for _ in range(3):self.tick();self.green();self.tick()
        self.assertEqual(self.calls,[207,208,210])
        self.assertEqual([x["status"] for x in self.rows()],["done"]*4)

    def test_browser_actual_login_reused_without_password_and_no_preview_execution(self):
        self.browser_context()
        with patch.object(jotasks,"verify_password",wraps=jotasks.verify_password) as verifier:
            token=self.browser_login()
            self.assertTrue(jotasks.fresh_session_login(token))
            page,fields=self.browser_scope(token)
            self.assertNotIn("type='password'",page)
            self.assertNotIn("Bestätigung eingeben",page)
            self.assertEqual(self.rows(),[])
            path="/development/native/confirm"
            self.assertEqual(self.browser_request(path,fields,token=token,origin="https://foreign")[0],403)
            self.assertEqual(self.browser_request(path,fields|{"csrf":"bad"},token=token)[0],403)
            self.assertEqual(self.browser_request(path,fields|{"recent_login":True},token=token)[0],409)
            self.assertEqual(self.rows(),[])
            self.assertEqual(self.browser_request(path,fields,token=token)[0],303)
            self.assertEqual(verifier.call_count,1) # login only
            self.assertEqual([x["status"] for x in self.rows()],["queued","paused","paused"])
            self.assertEqual(self.calls,[])
            self.assertEqual(self.browser_request(path,fields,token=token)[0],409)
        self.tick();self.green();self.tick();self.tick();self.green();self.tick()
        self.assertEqual(self.calls,[207,208])
        self.assertEqual([x["status"] for x in self.rows()],["done","done","done"])

    def test_browser_stale_or_revoked_login_cannot_substitute_reauth(self):
        self.browser_context()
        token=self.browser_login()
        page,fields=self.browser_scope(token)
        path="/development/native/confirm"
        jotasks.RECENT_LOGIN[token]=time.monotonic()-jotasks.RECENT_LOGIN_SECONDS-1
        self.assertFalse(jotasks.fresh_session_login(token))
        self.assertEqual(self.browser_request(path,fields,token=token)[0],409)
        self.assertEqual(self.rows(),[])
        page,fields=self.browser_scope(token)
        self.assertIn("type='password'",page)
        with patch.object(jotasks,"verify_password",wraps=jotasks.verify_password) as verifier:
            self.assertEqual(self.browser_request(path,fields|{"password":PASSWORD},token=token)[0],303)
            self.assertEqual(verifier.call_count,1)
        self.assertEqual(self.calls,[])

    def test_browser_logout_and_wrong_login_no_fresh_authentication(self):
        self.browser_context()
        status,_,_=self.browser_request("/api/login",{"password":"wrong"},json_body=True)
        self.assertEqual(status,401);self.assertEqual(jotasks.RECENT_LOGIN,{})
        token=self.browser_login()
        _,fields=self.browser_scope(token)
        self.assertEqual(self.browser_request("/api/logout",{},token=token,json_body=True)[0],200)
        self.assertFalse(jotasks.fresh_session_login(token))
        self.assertNotIn(token,jotasks.RECENT_LOGIN)
        self.assertEqual(self.browser_request("/development/native/confirm",fields,token=token)[0],401)
        self.assertEqual(self.rows(),[])

    def activate_permission(self, **changes):
        plan,phrase=b.preview(self.cfg,"permission-session")
        return b.change_permission(jotasks.db,self.cfg,"permission-session",**({
            "operation":"activate","generation":0,"session_check":lambda:True,
            "origin_verified":True,"at":AT,"password":PASSWORD,
            "password_verifier":lambda p:p==PASSWORD,
            "supplied_digest":b.digest(plan),"supplied_confirmation":phrase}|changes))

    def revoke_permission(self,generation=1):
        return b.change_permission(jotasks.db,self.cfg,"permission-session",
            operation="revoke",generation=generation,session_check=lambda:True,
            origin_verified=True,at=AT)

    def test_standing_permission_uses_existing_table_and_no_new_password(self):
        self.assertEqual(self.activate_permission(),1)
        self.assertEqual(self.rows(),[])
        self.assertEqual(b.permission_status(jotasks.db,self.plan),
                         {"generation":1,"active":True,"matches":True})
        self.assertEqual(self.calls,[])
        with patch.object(b.issuer,"_check_password",side_effect=AssertionError("no second password")):
            parent=self.approve(password=None,permission_generation=1)
        grant=self.state()["grant"]
        self.assertEqual(grant["permission"],{"generation":1,"policy":b.permission_policy(self.plan)})
        with jotasks.db() as conn:
            events=conn.execute("SELECT event,outcome,job_id FROM project_development_audit WHERE project=? ORDER BY id",
                (b.permissions.NATIVE_PERMISSION_PROJECT,)).fetchall()
            self.assertEqual([tuple(r) for r in events],[("activate","native_plan_approved",None),
                                                       ("admit","native_plan_reserved",parent)])
        self.tick();self.green();self.tick();self.tick();self.green();self.tick()
        self.assertEqual(self.calls,[207,208])
        self.assertEqual([x["status"] for x in self.rows()],["done","done","done"])
        with self.assertRaises(ValueError):
            self.approve(password=None,permission_generation=1)

    def test_permission_cannot_be_forged_or_inherited_from_legacy_profile(self):
        with jotasks.db() as conn:
            conn.execute("INSERT INTO project_development_permissions VALUES(?,?,1,?,0)",
                ("jotasks",1,b.permission_policy(self.plan)))
        with self.assertRaises(ValueError):
            self.approve(password=None,permission_generation=1)
        for changes in ({"password":"wrong"},{"origin_verified":False},
                        {"session_check":lambda:False},{"supplied_digest":"0"*64},
                        {"password":None,"recent_login_check":lambda:False}):
            with self.subTest(changes=list(changes)),self.assertRaises(ValueError):
                self.activate_permission(**changes)
        self.assertEqual(b.permission_status(jotasks.db,self.plan),
                         {"generation":0,"active":False,"matches":False})
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.activate_permission(),1)
        for bad in (0,2,True):
            with self.assertRaises(ValueError):
                self.approve(password=None,permission_generation=bad)
        with self.assertRaises(ValueError):
            self.approve(password=PASSWORD,permission_generation=1)
        self.assertEqual(self.rows(),[])

    def test_permission_fails_if_plan_changes_and_stale_generation_cannot_revoke(self):
        self.activate_permission()
        self.plan["tasks"][0]["task"]="Changed task, new scope approval required."
        self.assertFalse(b.permission_status(jotasks.db,self.plan)["matches"])
        with self.assertRaises(ValueError):
            self.approve(password=None,permission_generation=1)
        with self.assertRaises(ValueError):self.revoke_permission(0)
        self.assertEqual(self.revoke_permission(),2)
        self.assertEqual(self.rows(),[])
        self.assertFalse(b.permission_status(jotasks.db)["active"])

    def test_revoke_before_start_blocks_both_tasks(self):
        self.activate_permission()
        self.approve(password=None,permission_generation=1)
        self.revoke_permission()
        self.assertTrue(self.tick())
        self.assertEqual(self.calls,[])
        self.assertEqual(self.state()["reason"],"NATIVE_PERMISSION_REVOKED")
        self.assertEqual([x["status"] for x in self.rows()],["failed","paused","paused"])

    def test_revoke_between_tasks_blocks_successor_and_no_replay(self):
        self.activate_permission()
        self.approve(password=None,permission_generation=1)
        self.tick();self.green();self.tick()
        self.assertEqual(self.calls,[207])
        self.revoke_permission()
        self.assertTrue(self.tick())
        self.assertEqual(self.calls,[207])
        self.assertEqual(self.state()["reason"],"NATIVE_PERMISSION_REVOKED")
        self.assertEqual([x["status"] for x in self.rows()],["failed","done","paused"])
        with self.assertRaises(ValueError):
            self.activate_permission(generation=2)

    def test_browser_permission_survives_logout_and_expired_fresh_login(self):
        self.browser_context()
        token=self.browser_login()
        page,fields=self.browser_scope(token)
        self.assertIn("Begrenzte Dauerfreigabe erteilen",page)
        activate=fields|{"operation":"activate","generation":"0"}
        path="/development/native/permission"
        self.assertEqual(self.browser_request(path,activate,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.browser_request(path,activate|{"csrf":"bad"},token=token)[0],403)
        self.assertEqual(self.browser_request(path,activate,token=token)[0],303)
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.browser_request("/api/logout",{},token=token,json_body=True)[0],200)
        token=self.browser_login()
        jotasks.RECENT_LOGIN.clear()
        page,fields=self.browser_scope(token)
        self.assertIn("Vorhandene Dauerfreigabe",page)
        self.assertNotIn("type='password'",page)
        fields["permission_generation"]="1"
        with patch.object(jotasks,"verify_password",side_effect=AssertionError("no duplicate password")):
            self.assertEqual(self.browser_request("/development/native/confirm",fields)[0],401)
            self.assertEqual(self.browser_request("/development/native/confirm",fields,token=token)[0],303)
            revoke={"csrf":fields["csrf"],"operation":"revoke","generation":"1"}
            self.assertEqual(self.browser_request(path,revoke,token=token)[0],303)
        self.assertTrue(self.tick())
        self.assertEqual(self.calls,[])

    def test_second_scope_failure_rolls_back_parent_and_both_children(self):
        original=pilot.prepare_in_transaction
        def fail(conn,**kwargs):
            if kwargs["request_id"]==pilot.issue_request_id(206):raise ValueError("SYNTHETIC_FAILURE")
            return original(conn,**kwargs)
        with patch.object(pilot,"prepare_in_transaction",side_effect=fail),self.assertRaises(ValueError):
            self.approve()
        self.assertEqual(self.rows(),[])

    def test_native_rows_not_completable_by_old_manual_or_monitor_path(self):
        self.approve()
        with jotasks.db() as conn:
            row=handoff.load(conn,pilot.issue_request_id(205))
            with self.assertRaises(handoff.Conflict):
                handoff.save(conn,row,{"head":"f"*40,"run":123,"ci":"passed","checked":AT},AT)
        with patch.object(handoff,"auto_evidence",side_effect=AssertionError("must not read native row")):
            handoff.monitor_once(jotasks.db,self.gh,AT)
        self.assertEqual([x["status"] for x in self.rows()],["queued","paused","paused"])

    def test_interrupted_turn_never_replayed(self):
        parent=self.approve()
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='running',attempts=1 WHERE id=?",(parent,))
            b.recover(conn,AT)
        self.assertEqual(self.rows()[0]["status"],"failed")
        self.assertFalse(self.tick())
        self.assertEqual(self.calls,[])

    def test_tampered_signed_plan_denied(self):
        parent=self.approve()
        state=self.state();state["grant"]["plan"]["tasks"][1]["baseline_tests"]=2
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET result=? WHERE id=?",(json.dumps(state),parent))
        self.assertTrue(self.tick())
        self.assertEqual(self.rows()[0]["status"],"failed")
        self.assertEqual(self.calls,[])

class ConfigTests(unittest.TestCase):
    def test_variable_length_and_duplicates_in_private_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);archive=root/"capsule.zip";archive.write_bytes(b"synthetic archive");archive.chmod(0o600)
            cfg=root/b.CONFIG
            config={"binary":"/synthetic/agy","binary_sha256":"a"*64,
                    "state":"/synthetic/state","tasks":[]}
            def write(tasks):
                config["tasks"]=tasks
                cfg.write_bytes(b.wire(config));cfg.chmod(0o600)
            items=[{"issue":i+1,"pr":i+101,"archive":str(archive)} for i in range(3)]
            with patch.object(b.native,"verify_binary"),patch.object(b.native,"private_directory"):
                for count in (1,2,3):
                    write(items[:count]);self.assertEqual(b.read_config(root),config)
                write([]);self.assertRaisesRegex(ValueError,"NATIVE_BATCH_TASK_COUNT",b.read_config,root)
                write(items+[items[0]]);self.assertRaisesRegex(ValueError,"NATIVE_DUPLICATE_TASK",b.read_config,root)
                write([items[0]]*(b.MAX_BATCH_TASKS+1))
                self.assertRaisesRegex(ValueError,"NATIVE_BATCH_TASK_COUNT",b.read_config,root)

if __name__=="__main__":unittest.main()
