"""Private free-text planning: real temporary owner and HTTP; fake Gemini only."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import antigravity_planning as planning
import antigravity_batch as batch
import jocontrol_forms
import jocontrol_tasks
import jocontrol_view
import jotasks
from ops.runner import native_owner_helper as helper
from ops.runner import native_runner as runner
from ops.runner import native_systemd as profile
import test_antigravity_batch as batch_tests
import test_development_readonly_page as pages

GOAL="Ergänze die JoTasks-Tests für ungültige Archive und falsche CI-Zuordnungen."
NONCE="a"*32
KEY=batch_tests.KEY
AT=batch_tests.AT

def plan():
    return {"status":"ready","reason":"","tasks":[
        {"id":"t2","title":"CI-Zuordnung","objective":"Falsche Zuordnung ablehnen.",
         "test_file":"tests/test_handoff_ci_observation.py","priority":99,"depends_on":["t1"]},
        {"id":"t1","title":"Archivprüfung","objective":"Doppelte Einträge ablehnen.",
         "test_file":"tests/test_work_source_capsule.py","priority":50,"depends_on":[]}]}

def reply(binding,value):
    raw=json.dumps({"status":"SUCCESS","conversation_id":"12345678-1234-1234-1234-123456789abc",
                    "response":json.dumps(value,ensure_ascii=False)},ensure_ascii=False).encode()
    return {"binding":binding,"stdout":base64.b64encode(raw).decode(),
            "returncode":0,"output_sha256":hashlib.sha256(raw).hexdigest()}

class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.fixture=batch_tests.BatchTests("test_one_real_admission_then_two_ordered_turns_and_exact_ci")
        self.addCleanup(self.fixture.doCleanups);self.fixture.setUp()
        self.calls=[]
    def admit(self,goal=GOAL,nonce=NONCE,**options):
        return planning.admit(jotasks.db,self.fixture.cfg,goal,nonce,**(
            {"session_check":lambda:True,"origin_verified":True,"key":KEY,"at":AT}|options))
    def tick(self,call=None):
        def generate(binding):
            self.calls.append(binding)
            return reply(binding,plan())
        return planning.tick(jotasks.db,self.fixture.cfg,lambda:AT,call=generate if call is None else call)
    def row(self):
        return self.fixture.rows()[0]
    def test_browser_admission_owner_dispatch_and_dashboard(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        fields={"goal":GOAL,"request_id":NONCE,"csrf":jocontrol_forms.csrf_token(token)}
        path="/development/native/plan"
        self.assertEqual(self.fixture.browser_request(path,fields)[0],401)
        self.assertEqual(self.fixture.browser_request(path,fields,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.fixture.browser_request(path,fields|{"csrf":"wrong"},token=token)[0],403)
        self.assertEqual(self.fixture.browser_request(path,fields|{"provider":"other"},token=token)[0],409)
        self.assertEqual(self.fixture.rows(),[])
        code,headers,_=self.fixture.browser_request(path,fields,token=token)
        self.assertEqual((code,headers["Location"]),(303,"/development"))
        code,headers,_=self.fixture.browser_request(path,fields,token=token)
        self.assertEqual((code,headers["Location"]),(303,"/development"))
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertEqual(self.row()["status"],"queued");self.assertEqual(self.calls,[])
        with patch("runner_owner.call_native",side_effect=lambda b:self.calls.append(b) or reply(b,plan())):
            self.assertTrue(jotasks.run_next())
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(self.row()["attempts"],1)
        state=json.loads(self.row()["result"])
        self.assertFalse(state["evidence"]["execution_authorized"])
        self.assertFalse(state["evidence"]["delivery_authorized"])
        self.assertEqual([t["id"] for t in state["evidence"]["plan"]["tasks"]],["t1","t2"])
        self.assertFalse(self.tick())
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        job=snap["jobs"][0]
        self.assertEqual(job["result_excerpt"],"");self.assertEqual(job["native_plan"]["goal"],GOAL)
        page=jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        self.assertIn("Plan erstellt",page);self.assertIn("Archivprüfung",page)
        self.assertIn("noch keine Entwicklungsfreigabe",page)
        self.assertNotIn(state["mac"],page);self.assertNotIn("conversation_id",page)

    def test_current_plan_remains_visible_above_history_on_every_filter(self):
        parent=self.admit()
        self.assertTrue(self.tick())
        with jotasks.db() as conn:
            conn.executemany(
                "INSERT INTO jobs(kind,title,priority,status,origin,created) VALUES('system',?,99,'done','fixture',?)",
                [(f"Historical {i}", AT) for i in range(35)])
        for filter_name, page_number in (("all",1),("done",2),("failed",1)):
            with self.subTest(filter=filter_name,page=page_number):
                snap=jocontrol_tasks.tasks_snapshot(jotasks.DB,job_filter=filter_name,page=page_number)
                self.assertEqual(snap["current_development"]["id"],parent)
                self.assertEqual(snap["current_development"]["native_plan"]["goal"],GOAL)
                html=jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,
                                          job_filter=filter_name,csrf="synthetic").decode()
                primary,history=html.split("Auftragshistorie und technische Details",1)
                self.assertIn(GOAL,primary)
                self.assertIn('action="/development/native/prepare-drafts"',primary)
                self.assertIn('<button type="submit" name="public_ack" value="on">Teilaufgaben öffentlich vorbereiten</button>', primary)
                self.assertNotIn('type="checkbox" name="public_ack"', primary)
                self.assertEqual(html.count('action="/development/native/prepare-drafts"'),1)
                self.assertLess(primary.index("Was soll erledigt werden?"),
                                primary.index("Aktueller Entwicklungsauftrag"))
                self.assertLess(primary.index("Aktueller Entwicklungsauftrag"),
                                primary.index("Weitere Werkzeuge und Freigaben"))
                self.assertNotIn(json.loads(self.row()["result"])["mac"],html)
        self.assertNotIn(parent,[j["id"] for j in jocontrol_tasks.tasks_snapshot(jotasks.DB)["jobs"]])
        # An older plan may legitimately be prepared after a newer completed
        # plan. The actually active parent takes precedence.
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='running' WHERE id=?",(parent,))
            conn.execute("INSERT INTO jobs(kind,title,priority,status,origin,created) VALUES(?, 'Newer historical plan',99,'done','fixture',?)",(planning.KIND,AT))
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        self.assertEqual(snap["current_development"]["id"],parent)
        page=jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        self.assertNotIn('<meta http-equiv="refresh" content="10">',page)
        self.assertIn('Zur Arbeitsliste hinzufügen',page)
        self.assertIn('Status aktualisieren',page)
        self.assertNotIn('action="/development/native/plan"',page)
        self.assertNotIn('<meta http-equiv="refresh"',jocontrol_view.render(
            snap,pages.PLANNER,pages.PROVIDERS,job_filter="failed",csrf="synthetic").decode())


    def test_batch_summary_keeps_private_grants_out_of_the_dashboard(self):
        state={"grant":{"prepared":[{"work_pr":123},{}],"secret":"private-batch-sentinel"},
               "receipts":[{"head":"a"*40,"proof":{"ci":"passed","run":456,"head":"a"*40}}],"index":1,"phase":"await_ci","mac":"private-mac-sentinel"}
        with jotasks.db() as conn:
            parent=conn.execute(
                "INSERT INTO jobs(kind,title,priority,status,origin,created,result) VALUES(?, ?, 50, 'queued', 'jocontrol', ?, ?)",
                (batch.KIND,"Synthetic batch",AT,json.dumps(state))).lastrowid
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        self.assertEqual(snap["current_development"]["id"],parent)
        self.assertEqual(snap["current_development"]["native_batch"],{"completed":1,"total":2,"phase":"await_ci","deliveries":[{"pr":123,"run":456}]})
        page=jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        self.assertIn("1 von 2 Teilaufträgen abgeschlossen",page)
        self.assertIn('href="https://github.com/jo-reference-owner/JoTasks/pull/123"',page)
        self.assertIn('href="https://github.com/jo-reference-owner/JoTasks/actions/runs/456"',page)
        invalid=json.loads(json.dumps(state))
        invalid["receipts"][0]["proof"]["head"]="b"*40
        self.assertEqual(jocontrol_tasks.native_batch_summary(json.dumps(invalid))["deliveries"],[])
        self.assertNotIn("private-batch-sentinel",json.dumps(snap))
        self.assertNotIn("private-mac-sentinel",page)
        self.assertIsNone(jocontrol_tasks.native_batch_summary(json.dumps(state|{"index":2})))
        self.assertIsNone(jocontrol_tasks.native_batch_summary(json.dumps(state|{"phase":"done"})))

    def test_no_authority_from_request_or_retry_and_resource_wait(self):
        with self.assertRaises(ValueError):self.admit(origin_verified=False)
        with self.assertRaises(ValueError):self.admit(session_check=lambda:False)
        job=self.admit();self.assertEqual(self.admit(),job)
        with self.assertRaises(ValueError):self.admit(goal=GOAL+" geändert")
        with self.assertRaises(ValueError):self.admit(nonce="b"*32)
        with patch.object(batch.project_resource_gate,"reasons",return_value=("IO_PRESSURE",)):
            self.assertTrue(self.tick())
        self.assertEqual(self.calls,[]);self.assertEqual(self.row()["attempts"],0)
        with jotasks.db() as c:c.execute("UPDATE jobs SET due=0 WHERE id=?",(job,))
        self.assertTrue(self.tick());self.assertEqual(len(self.calls),1)
        self.assertFalse(self.tick())
        self.assertEqual(len(self.fixture.rows()),1)

    def test_tampered_grant_and_interruption_never_dispatch(self):
        job=self.admit();state=json.loads(self.row()["result"]);state["grant"]["request"]["goal"]="changed"
        with jotasks.db() as c:c.execute("UPDATE jobs SET result=? WHERE id=?",(json.dumps(state),job))
        self.assertTrue(self.tick());self.assertEqual(self.calls,[]);self.assertEqual(self.row()["status"],"failed")
        self.admit(nonce="b"*32)
        with jotasks.db() as c:
            c.execute("UPDATE jobs SET status='running',attempts=1 WHERE kind=? AND status='queued'",(planning.KIND,))
            planning.recover(c,AT)
        self.assertFalse(self.tick());self.assertEqual(self.calls,[])
        self.assertTrue(all(x["status"]=="failed" for x in self.fixture.rows()))

    def test_signed_running_journal_is_required_by_same_root_helper(self):
        parent=self.admit()
        config={"binary_sha256":helper.PIN,"state":str(helper.STATE)}
        with patch.object(helper,"CFG",self.fixture.cfg),patch.object(helper,"DB",jotasks.DB), \
             patch.object(helper.os,"getuid",return_value=1000),patch.object(helper.os,"geteuid",return_value=1000), \
             patch.object(batch,"read_config",return_value=config):
            grant=json.loads(self.row()["result"])["grant"];req=grant["request"]
            bind=runner.plan_binding(parent,grant["approval_id"],req["request_id"],req["request_sha256"])
            with self.assertRaises(ValueError):helper.planning_journal(bind)
            def generate(binding):
                self.assertEqual(helper.planning_journal(binding),(config,req))
                with self.assertRaises(ValueError):helper.planning_journal(binding|{"request_sha256":"b"*64})
                return reply(binding,plan())
            self.assertTrue(self.tick(generate))
            with self.assertRaises(ValueError):helper.planning_journal(bind)

    def test_model_invalid_output_no_publication_or_development_admission(self):
        self.admit()
        value=plan();value["tasks"][0]["test_file"]="/etc/passwd"
        self.assertTrue(self.tick(lambda b:reply(b,value)))
        self.assertEqual(self.row()["status"],"failed");self.assertFalse(self.tick())
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertIsNone(planning.summary(self.row()["result"])["plan"])

class SchemaTests(unittest.TestCase):
    def test_strict_graph_catalog_and_unsupported(self):
        self.assertEqual([x["id"] for x in planning.validate_plan(plan())["tasks"]],["t1","t2"])
        unsupported={"status":"unsupported","reason":"Außerhalb der geprüften Profile.","tasks":[]}
        self.assertEqual(planning.validate_plan(unsupported),unsupported)
        for changes in ({"test_file":"jotasks.py"},{"priority":True},{"depends_on":["t99"]},
                        {"depends_on":["t2"]},{"id":"t1"},{"argv":["sh"]},{"objective":""}):
            value=plan();value["tasks"][0].update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):planning.validate_plan(value)
        value=plan();value["tasks"][1]["depends_on"]=["t2"]
        with self.assertRaisesRegex(ValueError,"NATIVE_PLAN_CYCLE"):planning.validate_plan(value)
        with self.assertRaises(ValueError):planning.validate_plan(unsupported|{"tasks":plan()["tasks"]})
        with self.assertRaises(ValueError):planning.validate_plan(plan()|{"execute":True})
    def test_response_binding_and_json_duplicates(self):
        request=profile.planning_request(GOAL,NONCE)
        b=runner.plan_binding(1,"b"*32,NONCE,request["request_sha256"])
        result=reply(b,plan())
        self.assertEqual(planning.decode_result(request,result,b)["plan"]["status"],"ready")
        for changed in ({"binding":{}},{"output_sha256":"a"*64},{"returncode":True}):
            with self.assertRaises(ValueError):planning.decode_result(request,result|changed,b)
        raw=b'{"status":"SUCCESS","status":"SUCCESS"}'
        with self.assertRaises(ValueError):planning.decode_result(request,result|{
            "stdout":base64.b64encode(raw).decode(),"output_sha256":hashlib.sha256(raw).hexdigest()},b)
    def test_goal_is_data_and_exact_request(self):
        a=profile.planning_request(GOAL,NONCE);b=profile.planning_request(GOAL+" Neu.",NONCE)
        self.assertNotEqual(a["request_sha256"],b["request_sha256"])
        self.assertFalse(a["execution_authorized"])
        self.assertTrue(a["prompt"].endswith(json.dumps(GOAL,ensure_ascii=True)))
        for goal in ("","x"*2049,"x\0y","\t", " x"):
            with self.assertRaises(ValueError):profile.planning_request(goal,NONCE)

if __name__=="__main__":unittest.main()
