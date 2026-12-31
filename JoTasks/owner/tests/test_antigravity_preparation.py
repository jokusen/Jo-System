"""Existing owner, exact public drafts and real source capsules; no live writes."""
import base64
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import antigravity_batch as batch
import antigravity_planning as planning
import antigravity_preparation as prep
import jocontrol_forms
import jocontrol_tasks
import jotasks
from ops.runner import native_runner as runner
from ops.runner import native_systemd as profile
from ops.work_pilot import prepare_handoff as capsule
import test_antigravity_batch as batches
import test_antigravity_planning as plans
from test_work_issue_preview import pull

REAL_CONFIG=batch.read_config
REAL_DESCRIBE=batch.describe
KEY=batches.KEY
AT=batches.AT

class FakeGitHub:
    def __init__(self,base):
        self.base=base;self.base_head=runner.BASE
        self.issues={};self.pulls={};self.refs={};self.commits={};self.blobs={};self.trees={}
        self.writes=[];self.fail_after_issue=False;self.drift_on_final=False
        self.on_write=lambda path:None

    def _api(self,runtime,path,payload=None,*,absent=False):
        assert runtime.repository==runner.REPO
        if payload is None:
            if path=="":return {"id":990000000006,"full_name":runner.REPO,"archived":False,"permissions":{"push":True}}
            if path=="branches/"+runner.TARGET:return {"name":runner.TARGET,"commit":{"sha":self.base_head}}
            if path=="git/ref/heads/"+runner.TARGET:return {"object":{"sha":self.base_head}}
            if path.startswith("git/ref/heads/"):
                branch=path.removeprefix("git/ref/heads/")
                if branch not in self.refs and absent:return None
                return copy.deepcopy(self.refs[branch])
            if path.startswith("issues/"):return copy.deepcopy(self.issues[int(path.split("/")[-1])])
            if path.startswith("pulls/"):return copy.deepcopy(self.pulls[int(path.split("/")[-1])])
            if path.startswith("commits/"):return copy.deepcopy(self.commits[path.split("/")[-1]])
            raise AssertionError(path)
        self.on_write(path);self.writes.append((path,copy.deepcopy(payload)))
        if path=="issues":
            number=91001+len(self.issues)*2
            result={"number":number,"title":payload["title"],"body":payload["body"],
                "state":"open","repository_url":batch.pilot.ISSUE_REPO_URL,
                "user":{"id":batch.pilot.ISSUE_OWNER_ID,"login":"jo-reference-owner"},
                "labels":[{"name":x} for x in payload["labels"]]}
            self.issues[number]=result
            if self.fail_after_issue:raise RuntimeError("synthetic transport loss after successful write")
        elif path=="git/blobs":
            raw=base64.b64decode(payload["content"],validate=True)
            blob=runner.git_hash("blob",raw);self.blobs[blob]=raw;result={"sha":blob}
        elif path=="git/trees":
            assert payload["base_tree"]==runner.BASE_TREE and len(payload["tree"])==1
            entry=payload["tree"][0];raw=self.blobs[entry["sha"]]
            item={"path":entry["path"],"mode":entry["mode"],"blob":entry["sha"],"size":len(raw),"sha256":runner.sha(raw)}
            tree=runner.source_tree([*self.base[0],item]);self.trees[tree]=item;result={"sha":tree}
        elif path=="git/commits":
            assert payload["parents"]==[runner.BASE]
            tree=payload["tree"];head=runner.sha(batch.wire(payload))[:40]
            result={"sha":head,"commit":{"tree":{"sha":tree}},"parents":[{"sha":runner.BASE}],
                    "files":[{"filename":self.trees[tree]["path"],"status":"added"}]}
            self.commits[head]=result
        elif path=="git/refs":
            branch=payload["ref"].removeprefix("refs/heads/")
            assert branch not in self.refs
            result={"ref":payload["ref"],"object":{"sha":payload["sha"]}};self.refs[branch]=result
        elif path=="pulls":
            branch=payload["head"];number=91002+len(self.pulls)*2
            assert payload["base"]==runner.TARGET and payload["draft"] is True
            result=pull(number,branch);result["base"]["sha"]=runner.BASE
            result["head"]["sha"]=self.refs[branch]["object"]["sha"];self.pulls[number]=result
        else:raise AssertionError(path)
        return copy.deepcopy(result)
    def gh(self,*args):
        path=args[3].removeprefix("repos/"+runner.REPO+"/")
        return SimpleNamespace(returncode=0,stdout=json.dumps(self._api(prep.REPO,path)))

class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=batches.BatchTests("test_one_real_admission_then_two_ordered_turns_and_exact_ci")
        self.addCleanup(self.fixture.doCleanups);self.fixture.setUp()
        self.cfg=self.fixture.cfg;self.cfg.chmod(0o700)
        state=self.cfg/"provider";state.mkdir(mode=0o700)
        def tests(name,count):
            return ("import unittest\nclass "+name+"(unittest.TestCase):\n"+
                "".join("    def test_"+str(i)+"(self): pass\n" for i in range(count))).encode()
        files={"jotasks.py":b"# synthetic source\n"}
        for path in profile.CORE:files[path]=tests("Core",1)
        for path,value in profile.TASKS.items():files[path]=tests(value["class"],value["baseline"]-2)
        entries=[{"path":path,"mode":"100644","size":len(raw),"sha256":runner.sha(raw),
                  "blob":runner.git_hash("blob",raw)} for path,raw in sorted(files.items())]
        self.base=(entries,files,Path(capsule.check.__file__).read_bytes())
        self.enterContext(patch.object(runner,"BASE_TREE",runner.source_tree(entries)))
        old_task=plans.plan()["tasks"][1]
        old_raw,_=prep.archive_bytes(self.base,old_task,90001,"f"*40)
        old=self.cfg/"old.zip";prep.write_private(old,old_raw)
        self.old={"binary":"/synthetic/agy","binary_sha256":"a"*64,"state":str(state),
                  "tasks":[{"issue":90001,"pr":90002,"archive":str(old)}]}
        prep.write_private(self.cfg/batch.CONFIG,batch.wire(self.old))
        self.enterContext(patch.object(batch.native,"verify_binary"))
        batch.read_config.side_effect=REAL_CONFIG
        self.client=FakeGitHub(self.base)
        self.fixture.described.side_effect=lambda cfg,**kw:REAL_DESCRIBE(cfg,gh=self.client.gh)
        self.actual_prepare=prep.prepare
        self.enterContext(patch.object(prep,"prepare",side_effect=lambda *a,**kw:self.actual_prepare(*a,client=self.client,gh=self.client.gh)))
        self.goal=plans.GOAL+" PRIVATESENTINEL"
        self.model_calls=[]
    def plan(self):
        self.parent=planning.admit(jotasks.db,self.cfg,self.goal,plans.NONCE,
            session_check=lambda:True,origin_verified=True,key=KEY,at=AT)
        def model(b):
            self.model_calls.append(b);return plans.reply(b,plans.plan())
        self.assertTrue(planning.tick(jotasks.db,self.cfg,lambda:AT,call=model))
        self.assertEqual(self.client.writes,[])
        self.state=json.loads(self.fixture.rows()[0]["result"])
        self.digest=batch.digest(self.state["evidence"]["plan"])
    def authorize(self,digest=None):
        return prep.admit(jotasks.db,self.cfg,self.parent,digest or self.digest,
                          key=KEY,session_check=lambda:True,origin_verified=True,at=AT)
    def tick(self):
        return planning.tick(jotasks.db,self.cfg,lambda:AT,
                             call=lambda b:self.fail("unexpected additional model call"))
    def row(self):
        return self.fixture.rows()[0]
    def test_real_owner_http_to_public_drafts_to_exact_batch_admission(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        csrf=jocontrol_forms.csrf_token(token)
        code,headers,_=self.fixture.browser_request("/development/native/plan",
            {"goal":self.goal,"request_id":plans.NONCE,"csrf":csrf},token=token)
        self.assertEqual((code,headers["Location"]),(303,"/development"))
        self.parent=self.row()["id"]
        with patch("runner_owner.call_native",side_effect=lambda b:self.model_calls.append(b) or plans.reply(b,plans.plan())):
            self.assertTrue(jotasks.run_next())
        self.state=json.loads(self.row()["result"])
        self.digest=batch.digest(self.state["evidence"]["plan"])
        fields={"job_id":str(self.parent),"plan_sha256":self.digest,"public_ack":"on",
                "csrf":csrf}
        route="/development/native/prepare-drafts"
        for changes in ({"public_ack":""},{"plan_sha256":"f"*64},{"csrf":"bad"}):
            self.assertIn(self.fixture.browser_request(route,fields|changes,token=token)[0],(403,409))
        self.assertEqual(self.client.writes,[])
        code,headers,_=self.fixture.browser_request(route,fields,token=token)
        self.assertEqual((code,headers["Location"]),(303,"/development"))
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],409)
        self.assertEqual(self.client.writes,[])
        def check_intent(path):
            state=json.loads(self.row()["result"])
            self.assertEqual(self.row()["status"],"running")
            self.assertTrue(state["preparation_log"][-1]["event"].endswith("_intent"))
        self.client.on_write=check_intent
        self.assertTrue(jotasks.run_next())
        row=self.row();self.assertEqual(row["status"],"done",row["last_outcome"])
        state=json.loads(row["result"]);self.assertEqual(state["phase"],"prepared",state)
        self.assertEqual(row["attempts"],1);self.assertEqual(len(self.model_calls),1)
        self.assertEqual(len(self.client.writes),12)
        self.assertNotIn("PRIVATESENTINEL",json.dumps(self.client.writes))
        config=batch.read_config(self.cfg)
        self.assertEqual([(t["issue"],t["pr"]) for t in config["tasks"]],[(91001,91002),(91003,91004)])
        self.assertEqual(json.loads(self.client.issues[91003]["body"].split("\n",1)[1])["depends_on"],[91001])
        self.assertEqual(len(self.fixture.rows()),1)
        saved=Path(config["tasks"][0]["archive"]).parent/"previous-config.json"
        self.assertEqual(json.loads(saved.read_bytes()),self.old)
        self.assertFalse(self.tick())
        expected=state["prepared_batch_sha256"]
        self.assertEqual(self.fixture.browser_request("/development/native/preview",
            {"csrf":fields["csrf"],"expected_batch_sha256":"f"*64},token=token)[0],409)
        # No explicit preview POST required: the authenticated GET presents
        # the same exact bound confirmation, but cannot create or run a job.
        import test_development_readonly_page as pages
        h,codes,headers,replies=pages.mock_handler(authenticated=True)
        del h.authorized
        h.headers["Cookie"]="jt_session="+token
        h.headers["Host"]="localhost:8782"
        before=self.fixture.rows()
        with patch("jocontrol_planner.planner_snapshot",return_value=pages.PLANNER):
            h.do_GET()
        self.assertEqual(codes,[200])
        page=h.wfile.getvalue().decode()
        self.assertIn("Teilaufträge einmalig freigeben",page)
        self.assertIn('name="plan_sha256" value="'+expected+'"',page)
        self.assertEqual(self.fixture.rows(),before)
        self.assertEqual(len(self.model_calls),1)
        self.assertEqual(len(self.client.writes),12)
        current,_=batch.describe(self.cfg,gh=self.client.gh)
        self.assertEqual(batch.digest(current),expected)
        self.assertEqual([x["baseline_tests"] for x in current["tasks"]],[75,86])
        code,headers,_=self.fixture.browser_request("/development/native/confirm",
            {"csrf":fields["csrf"],"plan_sha256":expected,"confirmation":batch.confirmation(current)},token=token)
        self.assertEqual((code,headers["Location"]),(303,"/development"))
        rows=self.fixture.rows()
        self.assertEqual(len(rows),4)
        self.assertEqual([r["status"] for r in rows],["done","queued","paused","paused"])
        grant=json.loads(rows[1]["result"])["grant"]
        self.assertEqual([p["work_pr"] for p in grant["prepared"]],[91002,91004])
        self.assertEqual([p["allowed_test_file"] for p in grant["prepared"]],
                         ["tests/test_work_source_capsule.py","tests/test_handoff_ci_observation.py"])
        self.assertEqual(len(self.client.writes),12)
        self.assertEqual(len(self.model_calls),1)
        self.fixture.items=list(self.client.issues.values())
        self.fixture.remote=list(copy.deepcopy(self.client.pulls).values())
        original_gh=self.fixture.gh
        def gh(*args):
            if args[3].endswith('/branches/'+runner.TARGET):
                return self.client.gh(*args)
            return original_gh(*args)
        self.fixture.gh=gh
        self.assertTrue(self.fixture.tick())
        self.assertEqual(self.fixture.calls,[91002],[(r["id"],r["status"],r["last_outcome"]) for r in self.fixture.rows()])
        self.assertTrue(self.fixture.tick())
        self.assertEqual(self.fixture.calls,[91002],[(r["id"],r["status"],r["last_outcome"]) for r in self.fixture.rows()])
        self.fixture.green()
        self.assertTrue(self.fixture.tick())
        self.assertTrue(self.fixture.tick())
        self.assertEqual(self.fixture.calls,[91002,91004])
        self.fixture.green()
        self.assertTrue(self.fixture.tick())
        self.assertEqual([r["status"] for r in self.fixture.rows()],["done"]*4)
        snapshot=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        current=snapshot["current_development"]
        self.assertEqual(current["native_batch"]["completed"],2)
        self.assertEqual(current["native_batch"]["deliveries"],[{"pr":91002,"run":123},{"pr":91004,"run":124}])
        import jocontrol_view
        html=jocontrol_view.render(snapshot,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        primary=html.split("Auftragshistorie und technische Details",1)[0]
        self.assertIn("2 von 2 Teilaufträgen abgeschlossen",primary)
        self.assertIn('https://github.com/jo-reference-owner/JoTasks/pull/91002',primary)
        self.assertIn('https://github.com/jo-reference-owner/JoTasks/pull/91004',primary)
        self.assertFalse(self.fixture.tick())

    def test_uncertain_public_write_never_repeated(self):
        self.plan();self.authorize();self.client.fail_after_issue=True
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        state=json.loads(self.row()["result"])
        self.assertEqual(state["phase"],"prepare_failed")
        self.assertEqual(state["preparation_log"],[{"task":"t1","event":"issue_intent"}])
        self.assertEqual(len(self.client.issues),1)
        self.assertEqual(batch.read_config(self.cfg),self.old)
        self.assertFalse(self.tick())
        with self.assertRaises(ValueError):self.authorize()
        self.assertEqual(len(self.client.writes),1)

    def test_drifted_public_plan_keeps_previous_config(self):
        self.plan();self.authorize()
        original=self.fixture.described.side_effect
        def drift(cfg,**kw):
            self.client.issues[91001]["title"]="changed by another actor"
            return original(cfg,**kw)
        self.fixture.described.side_effect=drift
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(batch.read_config(self.cfg),self.old)
        self.assertEqual(len(self.client.writes),12)
        self.assertFalse(self.tick())

    def test_changed_base_refuses_before_writes(self):
        self.plan();self.authorize();self.client.base_head="e"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(self.client.writes,[])
        self.assertEqual(batch.read_config(self.cfg),self.old)

    def interrupted_page(self, count):
        with jotasks.db() as c:
            planning.recover(c,AT)
            planning.recover(c,AT)
        self.assertEqual(self.row()["status"],"failed")
        self.assertFalse(self.tick())
        self.assertEqual(len(self.client.writes),count)
        self.assertEqual(len(self.model_calls),1)
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        page=plans.jocontrol_view.render(snap,plans.pages.PLANNER,plans.pages.PROVIDERS,csrf="synthetic").decode()
        self.assertNotIn("previous-config.json",page)
        self.assertNotIn("/development/native/prepare-drafts",page)
        self.assertNotIn(json.loads(self.row()["result"])["mac"],page)
        return page

    def test_interruption_after_second_pr_before_response(self):
        self.plan();self.authorize()
        original=self.client._api
        def lost(*args,**kwargs):
            result=original(*args,**kwargs)
            if len(self.client.writes)==12:
                raise SystemExit
            return result
        with patch.object(self.client,"_api",side_effect=lost),self.assertRaises(SystemExit):
            self.tick()
        self.assertEqual(len(self.client.pulls),2)
        self.assertEqual(batch.read_config(self.cfg),self.old)
        page=self.interrupted_page(12)
        self.assertIn("t2 · Draft-PR unbestätigt",page)
        self.assertIn("Issue #91003",page)
        self.assertIn("Draft-PR #91002",page)
        self.assertNotIn("Draft-PR #91004",page)

    def test_interruption_after_config_replace_before_receipt(self):
        self.plan();self.authorize()
        original=prep.os.replace
        def lost(src,dst):
            original(src,dst)
            if Path(dst)==self.cfg/batch.CONFIG:
                raise SystemExit
        with patch.object(prep.os,"replace",side_effect=lost),self.assertRaises(SystemExit):
            self.tick()
        config=batch.read_config(self.cfg)
        self.assertNotEqual(config,self.old)
        saved=Path(config["tasks"][0]["archive"]).parent/"previous-config.json"
        self.assertEqual(json.loads(saved.read_bytes()),self.old)
        self.assertIn("Konfigurationswechsel unbestätigt",self.interrupted_page(12))
        self.assertEqual(batch.read_config(self.cfg),config)

    def test_recovery_does_not_resume_public_intent(self):
        self.plan();self.authorize()
        with jotasks.db() as c:
            c.execute("UPDATE jobs SET status='running' WHERE id=?",(self.parent,))
            planning.recover(c,AT)
        self.assertFalse(self.tick());self.assertEqual(self.client.writes,[])
        self.assertEqual(self.row()["status"],"failed")

if __name__=="__main__":unittest.main()
