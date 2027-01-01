"""One real owner journal and HTTP ingress; no live provider or GitHub writes."""
import base64
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

import antigravity_project as p
import antigravity_batch as batch
import jocontrol_forms
import jocontrol_tasks
import jocontrol_view
import jotasks
from ops.runner import native_runner as runner
from ops.runner import native_systemd as profile
import test_antigravity_batch as fixtures
import test_antigravity_planning as plans
import test_development_readonly_page as pages

REAL_PROVIDER_READY=p.provider_ready

BASE="a"*40
HEAD="b"*40
REVISED="e"*40
GOAL="JoData: verbessere die Ausgabe für leere Eingaben."
NONCE="d"*32
SOURCE="def count(items):\n    return len(items)\n"
TEST="import unittest\nclass TestCount(unittest.TestCase):\n    def test_existing(self):\n        self.assertTrue(True)\n"
EDIT={"status":"ready","reason":"","edits":[
    {"path":"jodata/count.py","old":"    return len(items)","new":"    return len(items or [])"},
    {"path":"tests/test_count.py","old":"        self.assertTrue(True)","new":"        self.assertTrue(True)\n    def test_empty(self):\n        self.assertEqual(len([]), 0)"}]}
PLAN={"status":"ready","reason":"","paths":["jodata/count.py","tests/test_count.py"]}


class FakeTransport:
    def __init__(self):
        self.policy=profile.PROJECTS["jodata"]
        self.files={"AGENTS.md":"Public synthetic source only.\n","jodata/count.py":SOURCE,"tests/test_count.py":TEST,
                    ".github/workflows/ci.yml":"synthetic workflow"}
        self.blobs={runner.git_hash("blob",v.encode()):v.encode() for v in self.files.values()}
        self.entries=[{"path":path,"mode":"100644","blob":runner.git_hash("blob",value.encode())}
                      for path,value in self.files.items()]
        self.root=runner.source_tree(self.entries)
        self.writes=[];self.ref=None;self.pull=None;self.commit=None;self.candidate_tree=None
        self.private=False;self.drift=False;self.ci_status=None;self.ci_foreign=False;self.ci_failed=False
        self.lost_ref=False;self.lost_revision=False;self.failed_job=False;self.foreign_job=False
        self.commits={};self.trees={}
        self.ci_run=123
        # The real workflow-blob policy is fixed. Patch its fixture copy only.
        self.policy["workflow_blob"]=runner.git_hash("blob",b"synthetic workflow")

    def _api(self,repo,path,payload=None,absent=False,method=None):
        assert repo.repository=="jo-reference-owner/JoData"
        if payload is None:
            if path=="":return {"id":990000000010,"full_name":repo.repository,"private":self.private,"archived":False,
                               "default_branch":"main","permissions":{"push":True}}
            if path=="git/ref/heads/main":return {"object":{"sha":"c"*40 if self.drift else BASE}}
            if path=="actions/workflows?per_page=100":return {"total_count":1,"workflows":[
                {"id":990000000005,"path":".github/workflows/ci.yml","state":"active"}]}
            if path.startswith("contents/.github/workflows/ci.yml?"):
                return {"sha":self.policy["workflow_blob"],"content":base64.b64encode(b"synthetic workflow").decode()}
            if path=="git/commits/"+BASE:return {"sha":BASE,"tree":{"sha":self.root}}
            if path.startswith("git/trees/") and path.endswith("?recursive=1"):
                tree=path.split("/")[-1].split("?")[0]
                entries=self.entries if tree==self.root else self.trees[tree]
                return {"sha":tree,"truncated":False,"tree":[{"path":x["path"],"mode":x["mode"],"type":"blob","sha":x["blob"]} for x in entries]}
            if path.startswith("git/blobs/"):
                sha=path.rsplit("/",1)[1]
                return {"sha":sha,"encoding":"base64","content":base64.b64encode(self.blobs[sha]).decode()}
            if path.startswith("git/ref/heads/jotasks/development-"):return self.ref
            if path=="pulls/7":return copy.deepcopy(self.pull)
            if path.startswith("git/commits/"):return copy.deepcopy(self.commits[path.rsplit("/",1)[1]])
            if path.startswith("actions/workflows/990000000005/runs?"):
                if self.ci_status is None:return {"total_count":0,"workflow_runs":[]}
                head=self.ref["object"]["sha"]
                assert "head_sha="+head in path
                return {"total_count":1,"workflow_runs":[{"event":"pull_request","workflow_id":990000000005,
                    "head_sha":head,"id":self.ci_run,"run_attempt":1,"status":self.ci_status,
                    "conclusion":("failure" if self.ci_failed else "success") if self.ci_status=="completed" else None,
                    "pull_requests":[{"number":99 if self.ci_foreign else 7,"head":{"sha":head}}]}]}
            if path=="actions/runs/"+str(self.ci_run)+"/attempts/1/jobs?per_page=100":
                return {"total_count":2,"jobs":[{"name":n,"status":"completed","id":200+i,
                    "run_id":self.ci_run,"run_attempt":1,"head_sha":("f"*40 if self.foreign_job else self.ref["object"]["sha"]),
                    "conclusion":"failure" if self.ci_failed and self.failed_job and n=="portable-application" else "success"}
                    for i,n in enumerate(self.policy["ci_jobs"])]}
            raise AssertionError(path)
        self.writes.append((path,copy.deepcopy(payload)))
        if path=="git/blobs":
            content=base64.b64decode(payload["content"]);sha=runner.git_hash("blob",content);self.blobs[sha]=content
            return {"sha":sha}
        if path=="git/trees":
            parent_entries=self.entries if payload["base_tree"]==self.root else self.trees[payload["base_tree"]]
            updates={x["path"]:x["sha"] for x in payload["tree"]}
            entries=[x|{"blob":updates.get(x["path"],x["blob"])} for x in parent_entries]
            entries.extend({"path":x["path"],"mode":x["mode"],"blob":x["sha"]}
                           for x in payload["tree"] if x["path"] not in {e["path"] for e in parent_entries})
            self.candidate_tree=runner.source_tree(entries)
            self.trees[self.candidate_tree]=entries
            return {"sha":self.candidate_tree}
        if path=="git/commits":
            parent=BASE if self.ref is None else self.ref["object"]["sha"]
            assert payload["parents"]==[parent] and payload["tree"]==self.candidate_tree
            sha=HEAD if parent==BASE else REVISED if parent==HEAD else hashlib.sha1(payload["tree"].encode()).hexdigest()
            self.commit={"sha":sha,"tree":{"sha":self.candidate_tree},"parents":[{"sha":parent}]}
            self.commits[sha]=self.commit
            return self.commit
        if path=="git/refs/heads/jotasks/development-"+NONCE:
            assert method=="PATCH" and payload["force"] is False
            assert self.commits[payload["sha"]]["parents"]==[{"sha":self.ref["object"]["sha"]}]
            self.ref={"object":{"sha":payload["sha"]}}
            self.pull["head"]["sha"]=payload["sha"]
            self.ci_status=None;self.ci_run+=1
            if self.lost_revision:raise RuntimeError("transport lost after revision")
            return self.ref
        if path=="git/refs":
            assert payload["ref"]=="refs/heads/jotasks/development-"+NONCE
            self.ref={"object":{"sha":payload["sha"]}}
            if self.lost_ref:raise RuntimeError("transport lost after successful ref write")
            return self.ref
        if path=="pulls":
            assert payload["draft"] is True and payload["base"]=="main"
            self.pull={"number":7,"state":"open","draft":True,
                "head":{"sha":HEAD,"ref":payload["head"],"repo":{"full_name":repo.repository}},
                "base":{"sha":BASE,"ref":"main","repo":{"full_name":repo.repository}}}
            return self.pull
        raise AssertionError(path)


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.BatchTests("test_one_real_admission_then_two_ordered_turns_and_exact_ci")
        self.addCleanup(self.fixture.doCleanups);self.fixture.setUp()
        self.enterContext(patch.dict(profile.PROJECTS,{"jodata":copy.deepcopy(profile.PROJECTS["jodata"])}))
        self.readiness=self.enterContext(patch.object(p,"provider_ready",return_value=True))
        self.transport=FakeTransport()
        self.remote=p.GitHub("jodata",self.transport)
        self.calls=[]
        self.clock=1000

    def model(self,binding):
        self.calls.append(binding)
        return plans.reply(binding,PLAN if len(self.calls)==1 else EDIT)

    def admit(self,goal=GOAL,nonce=NONCE):
        return p.admit(jotasks.db,self.fixture.cfg,goal,nonce,session_check=lambda:True,
                       origin_verified=True,key=fixtures.KEY,at=fixtures.AT)

    def row(self):return self.fixture.rows()[0]

    def tick(self):
        result=p.tick(jotasks.db,self.fixture.cfg,lambda:fixtures.AT,
                      clock=lambda:self.clock,call=self.model,github=self.remote)
        self.clock+=31
        return result

    def test_one_browser_goal_to_exact_draft_and_ci_without_further_input(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        fields={"goal":GOAL,"request_id":NONCE,"csrf":jocontrol_forms.csrf_token(token)}
        route="/development/native/plan"
        self.assertEqual(self.fixture.browser_request(route,fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token,origin="https://foreign")[0],403)
        code,headers,_=self.fixture.browser_request(route,fields,token=token)
        self.assertEqual((code,headers["Location"]),(303,"/development"))
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertEqual(self.transport.writes,[])
        with patch.object(p,"GitHub",return_value=self.remote),patch("runner_owner.call_native",side_effect=self.model):
            self.assertTrue(jotasks.run_next())
        self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick(),self.row()["last_outcome"])
        self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.assertEqual(len(self.calls),2)
        self.assertNotEqual(self.calls[0]["request_id"],self.calls[1]["request_id"])
        self.assertEqual([x[0] for x in self.transport.writes],["git/blobs","git/blobs","git/trees","git/commits","git/refs","pulls"])
        self.assertNotIn(GOAL,json.dumps(self.transport.writes))
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"queued")
        self.transport.ci_status="completed";self.transport.ci_foreign=True
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"queued")
        self.transport.ci_foreign=False
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done",self.row()["last_outcome"])
        self.assertFalse(self.tick());self.assertEqual(len(self.calls),2)
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        self.assertEqual(snap["current_development"]["native_project"]["pr"],7)
        html=jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        self.assertIn('https://github.com/jo-reference-owner/JoData/pull/7',html)
        self.assertIn('https://github.com/jo-reference-owner/JoData/actions/runs/123',html)
        self.assertNotIn("mac",json.dumps(snap["current_development"]))

    def test_work_uses_same_owner_and_ci_without_native_provider(self):
        class FakeWork:
            def __init__(self):self.requests=[];self.pending=True
            def dispatch(self,cfg,request,job_id,nonce,now,checkpoint):
                self.requests.append(copy.deepcopy(request))
                meta={"pr":100+len(self.requests),"step":"branch_intent"}
                checkpoint(meta);checkpoint(meta|{"step":"pr_intent"})
                meta=meta|{"step":"waiting"};checkpoint(meta)
                return meta
            def poll(self,meta,request,now):
                if self.pending:self.pending=False;return None
                self.assert_request(request)
                index=request["index"]
                return {"proposal":PLAN if index==0 else EDIT,"comment":200+index,
                        "reported_run":"12345678-0000-0000-0000-00000000000"+str(index)}
            def assert_request(self,request):
                assert request==self.requests[-1]
        transport=FakeWork()
        with patch.object(p.work,"ready",return_value=True),patch.object(p.work,"Transport",return_value=transport):
            self.admit("Work: "+GOAL)
            self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_work_wait")
            state=p.load(self.row(),fixtures.KEY)
            self.assertEqual(state["grant"]["provider"],"work")
            with self.assertRaisesRegex(ValueError,"PROJECT_WORK_NATIVE_FORBIDDEN"):
                p.turn_request(self.row(),state|{"phase":"planning"})
            self.assertTrue(self.tick());self.assertEqual(len(transport.requests),1)
            self.assertEqual(self.row()["last_outcome"],"project_work_wait")
            self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
            self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_work_wait")
            self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
            self.assertEqual(len(transport.requests),2)
            self.assertEqual(self.calls,[])
            self.assertEqual(len(p.load(self.row(),fixtures.KEY)["work_receipts"]),2)
            self.transport.ci_status="completed"
            self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done")
            self.assertEqual(p.summary(self.row()["result"])["work_proposals"],2)

    def test_work_wait_outage_and_restart_do_not_redispatch(self):
        class FakeWork:
            def __init__(self):self.dispatches=0;self.receives=0
            def dispatch(self,cfg,request,job_id,nonce,now,checkpoint):
                self.dispatches+=1
                meta={"pr":100+self.dispatches,"step":"branch_intent",
                      "expires_at":now+1800}
                checkpoint(meta);checkpoint(meta|{"step":"pr_intent"})
                meta=meta|{"step":"waiting"};checkpoint(meta)
                return meta
            def poll(self,meta,request,now):
                self.receives+=1
                if self.receives==1:
                    raise RuntimeError("GITHUB_REQUEST_FAILED")
                return {"proposal":PLAN,"comment":200,
                        "reported_run":"12345678-0000-0000-0000-000000000001"}
        transport=FakeWork()
        with patch.object(p.work,"ready",return_value=True),patch.object(p.work,"Transport",return_value=transport):
            self.admit("Work: "+GOAL)
            self.assertTrue(self.tick())
            original=p.load(self.row(),fixtures.KEY)
            self.assertEqual(original["phase"],"work_wait")
            self.assertTrue(self.tick())
            self.assertEqual(self.row()["last_outcome"],"project_read_retry")
            with jotasks.db() as c:p.recover(c,fixtures.AT)
            self.clock+=31
            self.assertTrue(self.tick())
            state=p.load(self.row(),fixtures.KEY)
            self.assertEqual(state["phase"],"edit_ready")
            self.assertEqual(state["grant"],original["grant"])
            self.assertEqual(len(state["work_receipts"]),1)
            self.assertEqual(transport.dispatches,1)
            self.assertEqual(self.calls,[])
            self.assertEqual(self.transport.writes,[])

    def test_work_disabled_does_not_create_job_or_fall_back(self):
        with patch.object(p,"provider_ready",side_effect=lambda cfg,provider:provider!="work"):
            with self.assertRaisesRegex(ValueError,"PROJECT_WORK_DISABLED"):
                self.admit("Work: "+GOAL)
        self.assertEqual(self.fixture.rows(),[])
        self.assertEqual(self.calls,[])
        self.assertEqual(self.transport.writes,[])

    def test_work_revocation_and_uncertain_dispatch_never_replay(self):
        class Lost:
            calls=0
            def dispatch(self,cfg,request,job_id,nonce,now,checkpoint):
                self.calls+=1
                checkpoint({"step":"pr_intent"})
                raise OSError("uncertain write")
        transport=Lost()
        with patch.object(p.work,"ready",return_value=True),patch.object(p.work,"Transport",return_value=transport):
            self.admit("Work: "+GOAL)
            self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"failed")
            self.assertEqual(p.load(self.row(),fixtures.KEY)["work_transport"]["step"],"pr_intent")
            self.assertFalse(self.tick());self.assertEqual(transport.calls,1)
        self.assertEqual(self.transport.writes,[])
        self.assertEqual(self.calls,[])

    def test_automatic_routing_preferences(self):
        for goal,want in [
            ("JoData: Ergänze automatisierte Tests der Dublettenerkennung",("codex","implementation")),
            ("JoDiag: implementiere einen Parser",("codex","implementation")),
            ("JoData: ändere runtime/tests/test_jodata.py",("codex","implementation")),
            ("JoData: Dokumentiere die Tests im README",("gemini","documentation")),
            ("Jo-System: erstelle ein Architekturkonzept",("gemini","documentation")),
            (GOAL,("gemini","general")),
            ("Gemini: JoData: ergänze Regressionstests",("gemini","manual")),
            ("CODEX : JoData: README aktualisieren",("codex","manual")),
        ]:
            with self.subTest(goal=goal):
                self.assertEqual(p.preference_v1(goal),want)

    def test_three_provider_routing_and_historical_grants(self):
        for goal,preferred in [
            ("JoData: ergänze Regressionstests","codex"),
            ("JoDiag: Dokumentiere die Messwerte","gemini"),
            ("Jo-System: analysiere die Architektur","gemini"),
            ("Work: JoDiag: ergänze Regressionstests","work"),
        ]:
            with self.subTest(goal=goal):
                provider,route=p.choose_provider(self.fixture.cfg,goal)
                self.assertEqual(provider,preferred)
                self.assertEqual(route["version"],4)
                self.assertTrue(p.valid_provider_grant({"goal":goal,"provider":provider,"routing":route}))
        self.readiness.side_effect=lambda cfg,provider:provider=="work"
        # No implicit Work fallback in v4; retain the exact historical v3 interpretation.
        with self.assertRaisesRegex(ValueError,"PROJECT_PROVIDERS_UNAVAILABLE"):
            p.choose_provider(self.fixture.cfg,"JoData: ergänze Tests")
        route={"version":3,"preferred":"codex","reason":"local-unavailable"}
        self.assertTrue(p.valid_provider_grant({"goal":"JoData: ergänze Tests","provider":"work","routing":route}))
        self.assertFalse(p.valid_provider_grant({"goal":"JoData: ergänze Tests","provider":"work","routing":route|{"version":4}}))
        self.assertFalse(p.valid_provider_grant({"goal":"Codex: JoData: ergänze Tests","provider":"work","routing":route}))
        self.assertTrue(p.valid_provider_grant({"goal":"Work: JoDiag: ergänze Tests","provider":"work",
            "routing":{"version":2,"preferred":"work","reason":"manual"}}))
        self.assertTrue(p.valid_provider_grant({"goal":"JoData: ergänze Tests","provider":"gemini",
            "routing":{"version":1,"preferred":"codex","reason":"local-unavailable"}}))
        self.assertFalse(p.valid_provider_grant({"goal":"JoData: ergänze Tests","provider":"work",
            "routing":{"version":1,"preferred":"codex","reason":"local-unavailable"}}))

    def test_read_only_outage_resumes_same_job_without_replay(self):
        self.admit()
        with patch.object(self.remote,"verify",side_effect=RuntimeError("GITHUB_REQUEST_FAILED")):
            self.assertTrue(self.tick())
        row=self.row();self.assertEqual(row["status"],"queued")
        self.assertEqual(row["last_outcome"],"project_read_retry")
        state=p.load(row,fixtures.KEY)
        self.assertEqual(state["phase"],"catalog")
        self.assertEqual(self.transport.writes,[])
        self.assertEqual(self.calls,[])
        self.clock+=31
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        self.assertEqual(len(self.calls),1)
        self.assertNotIn("read_retry_since",p.load(self.row(),fixtures.KEY))

    def test_ci_read_only_outage_and_restart_preserve_signed_job(self):
        self.admit()
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        state=p.load(self.row(),fixtures.KEY)
        self.assertEqual(state["phase"],"await_ci")
        writes=copy.deepcopy(self.transport.writes)
        with patch.object(self.remote,"ci",side_effect=RuntimeError("GITHUB_REQUEST_FAILED")):
            self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_read_retry")
        with jotasks.db() as c:p.recover(c,fixtures.AT)
        self.assertEqual(self.row()["status"],"queued")
        self.clock+=31
        self.transport.ci_status="completed"
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done")
        self.assertEqual(self.transport.writes,writes)
        self.assertEqual(len(self.calls),2)

    def test_read_retry_deadline_and_integrity_failure_stop(self):
        self.admit()
        row=self.row()
        self.assertIsNone(p.retry_read_only(row,fixtures.KEY,ValueError("PROJECT_TREE_CHANGED"),self.clock))
        with patch.object(self.remote,"verify",side_effect=RuntimeError("GITHUB_REQUEST_FAILED")):
            self.assertTrue(self.tick())
            self.clock+=p.READ_RETRY_WINDOW
            self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(self.transport.writes,[])
        self.assertEqual(self.calls,[])

    def test_local_readiness_reuses_owner_preflight_and_fails_closed(self):
        with patch.object(p,"provider_ready",wraps=REAL_PROVIDER_READY), \
             patch.object(p,"owner_codex_ready") as codex, \
             patch.object(batch,"read_provider_config",return_value={"binary_sha256":runner.PIN,"state":str(runner.PROVIDER)}) as gemini, \
             patch.object(runner,"state_identity",side_effect=AssertionError("root-only check")) as state, \
             patch.object(runner,"codex_identity",side_effect=AssertionError("root-only check")) as root_codex:
            self.assertTrue(p.provider_ready(self.fixture.cfg,"codex"))
            self.assertTrue(p.provider_ready(self.fixture.cfg,"gemini"))
            codex.assert_called_once();gemini.assert_called_once()
            state.assert_not_called();root_codex.assert_not_called()
            codex.side_effect=OSError("missing")
            gemini.return_value={"binary_sha256":"0"*64,"state":str(runner.PROVIDER)}
            self.assertFalse(p.provider_ready(self.fixture.cfg,"codex"))
            self.assertFalse(p.provider_ready(self.fixture.cfg,"gemini"))
            self.assertFalse(p.provider_ready(self.fixture.cfg,"work"))

    def test_project_gemini_release_isolated_from_updating_launcher(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            cfg=Path(d);cfg.chmod(0o700)
            launcher=cfg/"agy";launcher.write_bytes(b"approved synthetic release");launcher.chmod(0o700)
            pin=hashlib.sha256(launcher.read_bytes()).hexdigest()
            state=cfg/"state";state.mkdir(mode=0o700)
            config={"binary":str(launcher),"binary_sha256":pin,"state":str(state),"tasks":[]}
            spec=cfg/batch.CONFIG;spec.write_text(json.dumps(config));spec.chmod(0o600)
            original=spec.read_bytes()
            with patch.object(runner,"PIN",pin):
                self.assertEqual(batch.read_provider_config(cfg,project=True),config)
                releases=cfg/"provider-releases";releases.mkdir(mode=0o700)
                release=releases/pin;release.mkdir(mode=0o700)
                snapshot=release/"agy";snapshot.write_bytes(launcher.read_bytes());snapshot.chmod(0o500)
                launcher.write_bytes(b"unexpected upstream auto update")
                self.assertEqual(batch.read_provider_config(cfg,project=True)["binary"],str(snapshot))
                with self.assertRaisesRegex(ValueError,"BINARY_CHANGED"):batch.read_provider_config(cfg)
                self.assertEqual(spec.read_bytes(),original)
                snapshot.chmod(0o700)
                with self.assertRaisesRegex(ValueError,"NATIVE_PROJECT_RELEASE_MODE"):batch.read_provider_config(cfg,project=True)
                snapshot.write_bytes(b"changed approved cache");snapshot.chmod(0o500)
                with self.assertRaisesRegex(ValueError,"BINARY_CHANGED"):batch.read_provider_config(cfg,project=True)

    def test_codex_owner_preflight_checks_bytes_and_private_auth_without_reading_auth(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);binary=root/"codex";binary.write_bytes(b"synthetic binary");binary.chmod(0o555)
            parent=root/"private";parent.mkdir(mode=0o700)
            auth=parent/"auth.json";auth.write_bytes(b"not real credentials");auth.chmod(0o600)
            pin=hashlib.sha256(binary.read_bytes()).hexdigest()
            with patch.object(profile,"CODEX",binary),patch.object(profile,"CODEX_AUTH",auth),patch.object(profile,"CODEX_SHA256",pin):
                original=Path.open
                def guarded(path,*args,**kwargs):
                    if path==auth:raise AssertionError("auth content must not be read")
                    return original(path,*args,**kwargs)
                with patch.object(Path,"open",guarded):
                    p.owner_codex_ready()
                    auth.chmod(0o644)
                    with self.assertRaisesRegex(ValueError,"PROJECT_CODEX_LOCAL_AUTH"):p.owner_codex_ready()
                    auth.chmod(0o600);parent.chmod(0o755)
                    with self.assertRaisesRegex(ValueError,"PROJECT_CODEX_LOCAL_AUTH"):p.owner_codex_ready()
                    parent.chmod(0o700);binary.chmod(0o777)
                    with self.assertRaisesRegex(ValueError,"PROJECT_CODEX_LOCAL_BINARY"):p.owner_codex_ready()
                binary.chmod(0o755);binary.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError,"PROJECT_CODEX_LOCAL_BINARY"):p.owner_codex_ready()

    def test_automatic_route_fallback_only_before_admission(self):
        goal="JoData: ergänze Regressionstests"
        self.readiness.side_effect=lambda cfg,provider:provider=="gemini"
        parent=self.admit(goal)
        state=p.load(self.row(),fixtures.KEY)
        self.assertEqual(state["grant"]["provider"],"gemini")
        self.assertEqual(state["grant"]["routing"],{"version":4,"preferred":"codex","reason":"local-unavailable"})
        self.assertEqual(self.readiness.call_count,2)
        self.readiness.side_effect=lambda cfg,provider:provider=="codex"
        self.assertEqual(self.admit(goal),parent)
        self.assertEqual(self.readiness.call_count,2)
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending")
        self.assertEqual(self.readiness.call_count,2)
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        self.assertEqual(snap["current_development"]["native_project"]["routing"],"local-unavailable")
        self.assertIn("bevorzugte KI lokal nicht einsatzbereit",jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode())

    def test_unavailable_explicit_provider_or_both_never_admits(self):
        self.readiness.side_effect=lambda cfg,provider:provider=="gemini"
        with self.assertRaisesRegex(ValueError,"PROJECT_SELECTED_PROVIDER_UNAVAILABLE"):
            self.admit("Codex: "+GOAL)
        self.assertEqual(self.readiness.call_count,1)
        self.assertEqual(self.fixture.rows(),[])
        self.readiness.side_effect=lambda cfg,provider:False
        with self.assertRaisesRegex(ValueError,"PROJECT_PROVIDERS_UNAVAILABLE"):
            self.admit()
        self.assertEqual(self.fixture.rows(),[])
        self.assertEqual(self.calls,[])
        self.assertEqual(self.transport.writes,[])

    def test_existing_grant_keeps_old_provider_and_new_route_cannot_be_forged(self):
        goal="JoData: ergänze Regressionstests"
        self.admit(goal)
        row=dict(self.row());state=p.load(row,fixtures.KEY)
        self.assertEqual(state["grant"]["provider"],"codex")
        # A plain DB modification cannot change the signed choice.
        tampered=copy.deepcopy(state);tampered["grant"]["provider"]="gemini"
        with self.assertRaisesRegex(ValueError,"PROJECT_GRANT"):
            p.load(row|{"result":json.dumps(tampered)},fixtures.KEY)
        # Even a contradictory synthetic signature is rejected.
        with self.assertRaisesRegex(ValueError,"PROJECT_GRANT"):
            p.load(row|{"result":json.dumps(p.signed(tampered,fixtures.KEY))},fixtures.KEY)
        # Historically this unprefixed goal would have used Gemini.
        legacy=copy.deepcopy(state);legacy["grant"].pop("routing");legacy["grant"]["provider"]="gemini"
        self.assertEqual(p.load(row|{"result":json.dumps(p.signed(legacy,fixtures.KEY))},fixtures.KEY)["grant"]["provider"],"gemini")
        self.assertFalse(p.valid_provider_grant(legacy["grant"]|{"provider":"codex"}))

    def test_automatic_documentation_uses_gemini(self):
        self.admit("JoData: Dokumentiere die Tests im README")
        state=p.load(self.row(),fixtures.KEY)
        self.assertEqual(state["grant"]["provider"],"gemini")
        self.assertEqual(state["grant"]["routing"]["reason"],"documentation")
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_edit_ready")

    def test_codex_uses_same_authenticated_owner_delivery_and_ci(self):
        from ops.runner import native_owner_helper as helper
        self.fixture.browser_context();token=self.fixture.browser_login()
        goal="JoData: ergänze Regressionstests für leere Eingaben"
        fields={"goal":goal,"request_id":NONCE,"csrf":jocontrol_forms.csrf_token(token)}
        route="/development/native/plan"
        self.assertEqual(self.fixture.browser_request(route,fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        def model(binding):
            row=self.row();state=p.load(row,fixtures.KEY)
            self.assertEqual(state["grant"]["provider"],"codex")
            self.assertEqual(state["grant"]["routing"]["reason"],"implementation")
            request,expected=p.turn_request(row,state)
            self.assertEqual(expected,binding)
            self.assertEqual(request["provider"],"codex")
            self.assertEqual(request,profile.project_request("jodata",goal+p.GENERIC_TEST_CONTRACT,BASE,request["index"],
                binding["request_id"],request["context"],provider="codex"))
            with patch.object(helper,"CFG",self.fixture.cfg),patch.object(helper,"DB",jotasks.DB), \
                 patch.object(helper.os,"getuid",return_value=1000),patch.object(helper.os,"geteuid",return_value=1000), \
                 patch.object(batch,"read_provider_config",side_effect=AssertionError("Gemini must not be used")):
                self.assertEqual(helper.planning_journal(binding),(None,request))
            self.calls.append(binding)
            raw=json.dumps(PLAN if len(self.calls)==1 else EDIT).encode()
            return {"binding":binding,"stdout":base64.b64encode(raw).decode(),"returncode":0,
                "output_sha256":hashlib.sha256(raw).hexdigest(),"provider":"codex"}
        self.model=model
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.assertEqual(len(self.calls),2)
        self.transport.ci_status="completed"
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done")
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        self.assertEqual(snap["current_development"]["native_project"]["provider"],"codex")
        self.assertIn("KI: Codex",jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode())

    def test_codex_rejects_gemini_receipt_and_does_not_fallback(self):
        self.admit("Codex: "+GOAL)
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_MODEL_RESULT")
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.tick())
        self.assertEqual(self.transport.writes,[])

    def test_private_codex_goal_is_not_silently_dispatched_to_gemini(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        fields={"goal":"Codex: JoTasks internen Auftrag entwickeln","request_id":NONCE,
                "csrf":jocontrol_forms.csrf_token(token)}
        self.assertEqual(self.fixture.browser_request("/development/native/plan",fields,token=token)[0],409)
        self.assertEqual(self.fixture.rows(),[])

    def test_private_repository_refuses_before_model_or_write(self):
        self.transport.private=True;self.admit();self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_REPOSITORY_NOT_PUBLIC")
        self.assertEqual(self.calls,[]);self.assertEqual(self.transport.writes,[])

    def oversized_selection(self, *, extra_size=110*1024):
        path="jodata/extra.py"
        value="#"+("x"*extra_size)+"\n"
        blob=runner.git_hash("blob",value.encode())
        self.transport.files[path]=value
        self.transport.blobs[blob]=value.encode()
        self.transport.entries.append({"path":path,"mode":"100644","blob":blob})
        self.transport.root=runner.source_tree(self.transport.entries)
        return PLAN|{"paths":sorted(PLAN["paths"]+[path])}

    def replan_model(self, first, second):
        def model(binding):
            row=self.row();state=p.load(row,fixtures.KEY)
            request,expected=p.turn_request(row,state)
            self.assertEqual(binding,expected)
            self.calls.append(request)
            answer=first if len(self.calls)==1 else second if len(self.calls)==2 else EDIT
            if request.get("provider","gemini")=="gemini":return plans.reply(binding,answer)
            raw=json.dumps(answer).encode()
            return {"binding":binding,"stdout":base64.b64encode(raw).decode(),"returncode":0,
                    "output_sha256":hashlib.sha256(raw).hexdigest(),"provider":"codex"}
        self.model=model

    def test_oversized_context_replans_once_before_any_edit_or_write(self):
        first=self.oversized_selection();self.replan_model(first,PLAN)
        self.admit()
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        before=p.load(self.row(),fixtures.KEY)["grant"]
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_context_replan_ready")
        self.assertEqual(len(self.calls),1);self.assertEqual(self.transport.writes,[])
        state=p.load(self.row(),fixtures.KEY)
        self.assertEqual(state["grant"],before)
        self.assertEqual(state["context_replan"]["paths"],first["paths"])
        self.assertEqual(state["base"],BASE)
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        self.assertTrue(snap["current_development"]["native_project"]["context_replan"])
        self.assertIn("einmalige kleinere Dateiauswahl",jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode())
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        self.assertEqual(self.calls[1]["context"],first["paths"])
        self.assertIn(GOAL,self.calls[1]["goal"])
        self.assertIn("complete original goal",self.calls[1]["goal"])
        self.assertNotEqual(self.calls[0]["request_id"],self.calls[1]["request_id"])
        self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.assertEqual(self.calls[2]["index"],1)
        self.assertIn(GOAL,self.calls[2]["goal"])
        self.assertNotIn("jodata/extra.py",self.calls[2]["context"])
        self.assertEqual(len(self.calls),3)
        self.transport.ci_status="completed"
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done")
        self.assertEqual(p.load(self.row(),fixtures.KEY)["grant"],before)

    def test_replanned_edit_retains_existing_test_correction_guard(self):
        first=self.oversized_selection();self.replan_model(first,PLAN)
        original=self.model
        def model(binding):
            if len(self.calls)==2:
                row=self.row();request,expected=p.turn_request(row,p.load(row,fixtures.KEY))
                self.assertEqual(binding,expected);self.calls.append(request)
                weakened={"status":"ready","reason":"","edits":[
                    {"path":"tests/test_count.py","old":"self.assertTrue(True)","new":"self.assertFalse(False)"}]}
                if request.get("provider","gemini")=="gemini":return plans.reply(binding,weakened)
                raw=json.dumps(weakened).encode()
                return {"binding":binding,"stdout":base64.b64encode(raw).decode(),"returncode":0,
                        "output_sha256":hashlib.sha256(raw).hexdigest(),"provider":"codex"}
            return original(binding)
        self.model=model
        self.admit()
        for _ in range(3):self.assertTrue(self.tick())
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_test_correction_ready")
        self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.assertEqual(len(self.calls),4)

    def test_oversized_replan_rejects_same_or_expanded_selection(self):
        first=self.oversized_selection();self.replan_model(first,first)
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_CONTEXT_REPLAN_SCOPE")
        self.assertEqual(len(self.calls),2);self.assertEqual(self.transport.writes,[])

    def test_oversized_replan_cannot_expand_paths(self):
        first=self.oversized_selection()
        self.replan_model(first,PLAN|{"paths":["jodata/count.py","tests/test_other.py"]})
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_CONTEXT_REPLAN_SCOPE")
        self.assertEqual(len(self.calls),2);self.assertEqual(self.transport.writes,[])

    def test_oversized_replan_can_report_whole_goal_unsupported(self):
        first=self.oversized_selection()
        self.replan_model(first,{"status":"unsupported","reason":"needs all source files","paths":[]})
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_GOAL_UNSUPPORTED")
        self.assertEqual(len(self.calls),2);self.assertEqual(self.transport.writes,[])

    def test_oversized_replan_uses_existing_planning_provider_fallback(self):
        first=self.oversized_selection()
        def model(binding):
            row=self.row();request,expected=p.turn_request(row,p.load(row,fixtures.KEY))
            self.assertEqual(binding,expected);self.calls.append(request)
            if len(self.calls)==2:raise ValueError("NATIVE_MODEL_EXIT_NONZERO")
            answer=first if len(self.calls)==1 else PLAN if request["index"]==0 else EDIT
            if request.get("provider","gemini")=="gemini":return plans.reply(binding,answer)
            raw=json.dumps(answer).encode()
            return {"binding":binding,"stdout":base64.b64encode(raw).decode(),"returncode":0,
                    "output_sha256":hashlib.sha256(raw).hexdigest(),"provider":"codex"}
        self.model=model
        goal="JoData: ergänze Regressionstests für leere Eingaben"
        p.admit(jotasks.db,self.fixture.cfg,goal,NONCE,session_check=lambda:True,
                origin_verified=True,key=fixtures.KEY,at=fixtures.AT,automatic_fallback=True)
        for _ in range(2):self.assertTrue(self.tick())
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_provider_switched")
        self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        self.assertEqual(self.calls[2]["context"],first["paths"])
        self.assertEqual(self.calls[1]["provider"],"codex")
        self.assertEqual(self.calls[2].get("provider","gemini"),"gemini")
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.assertEqual(len(self.calls),4)

    def test_oversized_replan_retains_base_and_stops_on_drift(self):
        first=self.oversized_selection();self.replan_model(first,PLAN)
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick());self.transport.drift=True
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(len(self.calls),1);self.assertEqual(self.transport.writes,[])

    def test_oversized_replan_second_oversize_stops_without_edit(self):
        first=self.oversized_selection()
        self.replan_model(first,PLAN|{"paths":["jodata/extra.py","tests/test_count.py"]})
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"NATIVE_PROJECT_CONTEXT_TOO_LARGE")
        self.assertEqual(len(self.calls),2);self.assertEqual(self.transport.writes,[])
        self.assertFalse(self.tick())

    def test_oversized_replan_existing_branch_is_not_replayed(self):
        first=self.oversized_selection();self.replan_model(first,PLAN)
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.transport.ref={"object":{"sha":HEAD}}
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"PROJECT_CONTEXT_REPLAN")
        self.assertEqual(len(self.calls),1);self.assertEqual(self.transport.writes,[])

    def compound_fixture(self):
        # Four files, two source/test pairs. Each pair fits the original
        # transport bound; combined source does not. No actual provider call.
        files={"jodata/count.py":SOURCE+"#"+("x"*56*1024)+"\n",
               "jodata/second.py":SOURCE+"#"+("y"*56*1024)+"\n",
               "tests/test_count.py":TEST,"tests/test_second.py":TEST}
        self.transport.files.update(files)
        self.transport.blobs={runner.git_hash("blob",v.encode()):v.encode()
                              for v in self.transport.files.values()}
        self.transport.entries=[{"path":path,"mode":"100644","blob":runner.git_hash("blob",value.encode())}
                                for path,value in self.transport.files.items()]
        self.transport.root=runner.source_tree(self.transport.entries)
        first={"status":"ready","reason":"","paths":sorted(files)}
        plan={"status":"ready","reason":"","tasks":[
            {"paths":["jodata/count.py","tests/test_count.py"],"objective":"Handle empty first inputs with a regression test"},
            {"paths":["jodata/second.py","tests/test_second.py"],"objective":"Handle empty second inputs with a regression test"}]}
        second=copy.deepcopy(EDIT)
        second["edits"][0]["path"]="jodata/second.py"
        second["edits"][1]["path"]="tests/test_second.py"
        return first,plan,second

    def compound_model(self,first,plan,second):
        def model(binding):
            row=self.row();request,expected=p.turn_request(row,p.load(row,fixtures.KEY))
            self.assertEqual(binding,expected);self.calls.append(request)
            answer=first if request["index"]==0 else plan if request["index"]==3 else EDIT if request["context"]["part"]==0 else second
            if request.get("provider","gemini")=="gemini":return plans.reply(binding,answer)
            raw=json.dumps(answer).encode()
            return {"binding":binding,"stdout":base64.b64encode(raw).decode(),"returncode":0,
                    "output_sha256":hashlib.sha256(raw).hexdigest(),"provider":"codex"}
        self.model=model

    def test_compound_draft_all_parts_one_publication_and_ci(self):
        first,plan,second=self.compound_fixture()
        self.compound_model(first,plan,second)
        self.admit();self.assertTrue(self.tick())
        grant=p.load(self.row(),fixtures.KEY)["grant"]
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_compound_plan_ready")
        self.assertEqual(len(self.calls),1);self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_compound_part_ready")
        self.assertEqual(self.calls[1]["context"]["paths"],first["paths"])
        self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_compound_part_ready")
        self.assertEqual(self.transport.writes,[])
        state=p.load(self.row(),fixtures.KEY)
        self.assertEqual(state["compound"]["completed"],1)
        self.assertEqual(set(state["compound_files"]),set(plan["tasks"][0]["paths"]))
        self.assertEqual(state["grant"],grant)
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        self.assertEqual(snap["current_development"]["native_project"]["compound"],{"completed":1,"total":2})
        self.assertIn("1 von 2 Arbeitspaketen",jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode())
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.assertEqual([x["index"] for x in self.calls],[0,3,4,4])
        self.assertEqual(len({x["request_id"] for x in self.calls}),4)
        self.assertEqual({x["base"] for x in self.calls},{BASE})
        self.assertTrue(all(GOAL in x["goal"] for x in self.calls))
        self.assertEqual(set(self.calls[2]["context"]["sources"]),{"AGENTS.md",*plan["tasks"][0]["paths"]})
        self.assertEqual(set(self.calls[3]["context"]["sources"]),{"AGENTS.md",*plan["tasks"][1]["paths"]})
        self.assertEqual(len([x for x in self.transport.writes if x[0]=="pulls"]),1)
        self.assertTrue(self.transport.pull["draft"])
        self.assertEqual(len([x for x in self.transport.writes if x[0]=="git/blobs"]),4)
        self.transport.ci_status="completed"
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done")
        state=p.load(self.row(),fixtures.KEY)
        self.assertEqual(state["grant"],grant)
        self.assertTrue(state["proof"]["passed"]);self.assertEqual(state["compound"]["completed"],2)
        self.assertNotIn("compound_files",state);self.assertFalse(self.tick())

    def test_compound_plan_must_cover_all_paths_without_overlap(self):
        first,plan,second=self.compound_fixture()
        plan["tasks"][1]["paths"]=["jodata/count.py","tests/test_second.py"]
        self.compound_model(first,plan,second);self.admit()
        for _ in range(3):self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_COMPOUND_PLAN")
        self.assertEqual(len(self.calls),2);self.assertEqual(self.transport.writes,[])

    def test_compound_plan_rejects_foreign_path(self):
        first,plan,second=self.compound_fixture()
        plan["tasks"][1]["paths"]=["jodata/foreign.py","tests/test_second.py"]
        self.compound_model(first,plan,second);self.admit()
        for _ in range(3):self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_COMPOUND_PLAN")
        self.assertEqual(self.transport.writes,[])

    def test_compound_plan_unsupported_can_use_existing_smaller_replan(self):
        first,plan,second=self.compound_fixture()
        self.compound_model(first,{"status":"unsupported","reason":"dependent changes","tasks":[]},second)
        original=self.model
        def model(binding):
            if len(self.calls)==2:
                row=self.row();request,expected=p.turn_request(row,p.load(row,fixtures.KEY))
                self.assertEqual(binding,expected);self.calls.append(request)
                return plans.reply(binding,PLAN)
            if len(self.calls)==3:
                row=self.row();request,expected=p.turn_request(row,p.load(row,fixtures.KEY))
                self.assertEqual(binding,expected);self.calls.append(request)
                return plans.reply(binding,EDIT)
            return original(binding)
        self.model=model;self.admit()
        for _ in range(3):self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_context_replan_ready")
        self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending")
        self.assertEqual([x["index"] for x in self.calls],[0,3,0,1])
        self.assertEqual(len([x for x in self.transport.writes if x[0]=="pulls"]),1)

    def test_compound_second_part_failure_never_publishes_first(self):
        first,plan,second=self.compound_fixture()
        self.compound_model(first,plan,{"status":"unsupported","reason":"cannot implement entire part","edits":[]})
        self.admit()
        for _ in range(5):self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_GOAL_UNSUPPORTED")
        self.assertEqual(self.transport.writes,[])
        state=p.load(self.row(),fixtures.KEY);self.assertEqual(state["compound"]["completed"],1)
        self.assertFalse(self.tick())

    def test_compound_cannot_edit_other_group(self):
        first,plan,second=self.compound_fixture()
        self.compound_model(first,plan,EDIT);self.admit()
        for _ in range(5):self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_PATH_SCOPE")
        self.assertEqual(self.transport.writes,[])

    def test_compound_base_change_after_first_part_stops_before_model(self):
        first,plan,second=self.compound_fixture();self.compound_model(first,plan,second);self.admit()
        for _ in range(4):self.assertTrue(self.tick())
        self.transport.drift=True
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(len(self.calls),3);self.assertEqual(self.transport.writes,[])

    def test_compound_existing_branch_stops_before_second_part(self):
        first,plan,second=self.compound_fixture();self.compound_model(first,plan,second);self.admit()
        for _ in range(4):self.assertTrue(self.tick())
        self.transport.ref={"object":{"sha":HEAD}}
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"PROJECT_COMPOUND_STATE")
        self.assertEqual(len(self.calls),3);self.assertEqual(self.transport.writes,[])

    def test_compound_plan_validates_actual_part_size_before_any_edit(self):
        first,plan,second=self.compound_fixture()
        for path,value in {"jodata/third.py":SOURCE,"tests/test_third.py":TEST}.items():
            blob=runner.git_hash("blob",value.encode());self.transport.files[path]=value
            self.transport.blobs[blob]=value.encode()
            self.transport.entries.append({"path":path,"mode":"100644","blob":blob})
            first["paths"].append(path)
        first["paths"].sort();self.transport.root=runner.source_tree(self.transport.entries)
        plan["tasks"]=[{"paths":["jodata/count.py","jodata/second.py","tests/test_count.py","tests/test_second.py"],"objective":"Both large source files"},
                       {"paths":["jodata/third.py","tests/test_third.py"],"objective":"Third source"}]
        self.compound_model(first,plan,second);self.admit()
        for _ in range(3):self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"NATIVE_PROJECT_CONTEXT_TOO_LARGE")
        self.assertEqual(len(self.calls),2);self.assertEqual(self.transport.writes,[])

    def test_compound_final_base_change_during_edit_never_publishes(self):
        first,plan,second=self.compound_fixture();self.compound_model(first,plan,second)
        original=self.model
        def model(binding):
            answer=original(binding)
            if len(self.calls)==4:self.transport.drift=True
            return answer
        self.model=model;self.admit()
        for _ in range(5):self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(self.transport.writes,[])
        state=p.load(self.row(),fixtures.KEY);self.assertEqual(state["compound"]["completed"],1)

    def test_compound_rejects_skipped_added_regression(self):
        first,plan,second=self.compound_fixture()
        second["edits"][1]["new"]="        self.assertTrue(True)\n    def test_empty(self):\n        self.skipTest('not implemented')"
        self.compound_model(first,plan,second);self.admit()
        for _ in range(5):self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_REPAIR_TEST_WEAKENED")
        self.assertEqual(self.transport.writes,[])

    def test_base_change_stops_before_candidate_call(self):
        self.admit();self.assertTrue(self.tick());self.transport.drift=True
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(len(self.calls),1);self.assertEqual(self.transport.writes,[])

    def test_cross_kind_exclusion_and_replay(self):
        parent=self.admit();self.assertEqual(parent,self.admit())
        with self.assertRaisesRegex(ValueError,"NATIVE_PLAN_BUSY"):self.admit(nonce="e"*32)
        with self.assertRaisesRegex(ValueError,"PROJECT_DUPLICATE"):self.admit(goal=GOAL+" anders")
        with self.assertRaisesRegex(ValueError,"NATIVE_PLAN_BUSY"):
            import antigravity_planning
            antigravity_planning.admit(jotasks.db,self.fixture.cfg,plans.GOAL,"a"*32,
                                       session_check=lambda:True,origin_verified=True,key=fixtures.KEY,at=fixtures.AT)
        self.assertTrue(self.tick())
        with jotasks.db() as c:
            c.execute("UPDATE jobs SET status='running' WHERE id=?",(parent,))
            p.recover(c,fixtures.AT)
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTERRUPTED")
        self.assertFalse(self.tick())

    def test_uncertain_public_ref_never_repeated(self):
        self.admit();self.assertTrue(self.tick());self.transport.lost_ref=True
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"failed")
        self.assertTrue(p.summary(self.row()["result"])["delivery_uncertain"])
        self.assertFalse(self.tick())
        self.assertEqual(len([w for w in self.transport.writes if w[0]=="git/refs"]),1)
        self.assertIsNone(self.transport.pull)

    def test_exact_edits_and_tests(self):
        context={"AGENTS.md":"rules","jodata/count.py":SOURCE,"tests/test_count.py":TEST}
        self.assertEqual(p.apply_edits("jodata",EDIT,context)["jodata/count.py"],
                         SOURCE.replace("len(items)","len(items or [])"))
        for e,reason in [
            (EDIT|{"edits":[EDIT["edits"][0]]},"PROJECT_NEW_TEST_REQUIRED"),
            (EDIT|{"edits":[{"path":"AGENTS.md","old":"rules","new":"evil"}]},"PROJECT_PATH_SCOPE"),
            (EDIT|{"edits":[{"path":"jodata/count.py","old":"not present","new":"x"}]},"PROJECT_EDIT_CONTEXT"),
            (EDIT|{"edits":[{"path":"tests/test_count.py","old":"self.assertTrue(True)","new":"self.assertTrue(False)"}]},"PROJECT_EXISTING_TEST_CHANGED")]:
            with self.subTest(reason=reason),self.assertRaisesRegex(ValueError,reason):
                p.apply_edits("jodata",e,context)
        for path in (".github/workflows/ci.yml","../private.py","runtime/../secret.py","ci/run_runtime_tests.py"):
            self.assertFalse(profile.project_path("jodata",path))
        with self.assertRaisesRegex(ValueError,"PROJECT_PATH_SCOPE"):p.select_paths(PLAN|{"paths":[".github/workflows/ci.yml"]},PLAN["paths"])

    def test_generic_guidance_is_versioned_and_legacy_requests_stay_exact(self):
        self.admit()
        state=p.load(self.row(),fixtures.KEY)
        self.assertEqual(state["generic_test_contract"],1)
        for index,phase,context in ((0,"planning",["tests/test_count.py"]),
                                    (1,"editing",{"AGENTS.md":"rules","tests/test_count.py":TEST})):
            current=state|{"base":BASE,"phase":phase}
            request=p.prepare_turn(current,index,context)
            self.assertEqual(request["goal"],GOAL+p.GENERIC_TEST_CONTRACT)
            self.assertIn("exactly unchanged",request["prompt"])
            legacy={k:v for k,v in current.items() if k!="generic_test_contract"}
            legacy_request=p.prepare_turn(legacy,index,context)
            self.assertEqual(legacy_request["goal"],GOAL)
            self.assertNotEqual(request["request_id"],legacy_request["request_id"])
            self.assertEqual(p.checked_request(legacy|{"request":legacy_request}),legacy_request)

    def test_generic_rejected_existing_test_retries_once_without_publication(self):
        bad=EDIT|{"edits":[EDIT["edits"][0],{"path":"tests/test_count.py",
            "old":"self.assertTrue(True)","new":"self.assertTrue(False)"}]}
        def model(binding):
            self.calls.append(binding)
            if len(self.calls)==3:
                request,expected=p.turn_request(self.row(),p.load(self.row(),fixtures.KEY))
                self.assertEqual(binding,expected)
                self.assertIn("Previous proposal was rejected",request["goal"])
                self.assertIn("exactly unchanged",request["prompt"])
                self.assertEqual(request["base"],BASE)
                self.assertEqual(request["context"]["tests/test_count.py"],TEST)
            return plans.reply(binding,[PLAN,bad,EDIT][len(self.calls)-1])
        self.model=model;self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_test_correction_ready")
        self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending")
        self.assertEqual(len({b["request_id"] for b in self.calls}),3)
        self.transport.ci_status="completed"
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done")

    def test_codex_generic_rejection_keeps_provider_and_original_grant(self):
        bad=EDIT|{"edits":[{"path":"tests/test_count.py","old":"self.assertTrue(True)",
            "new":"self.assertTrue(False)"}]}
        self.admit("Codex: "+GOAL)
        grant=p.load(self.row(),fixtures.KEY)["grant"]
        def model(binding):
            self.calls.append(binding)
            row=self.row();state=p.load(row,fixtures.KEY)
            self.assertEqual(state["grant"],grant)
            request,expected=p.turn_request(row,state)
            self.assertEqual(binding,expected)
            self.assertEqual(request["provider"],"codex")
            raw=json.dumps([PLAN,bad,EDIT][len(self.calls)-1]).encode()
            return {"binding":binding,"stdout":base64.b64encode(raw).decode(),"returncode":0,
                "output_sha256":hashlib.sha256(raw).hexdigest(),"provider":"codex"}
        self.model=model
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_test_correction_ready")
        self.assertTrue(p.summary(self.row()["result"])["test_correction"])
        self.assertEqual(self.transport.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending")
        self.assertEqual(len({b["request_id"] for b in self.calls}),3)

    def test_generic_rejected_existing_test_second_rejection_stops(self):
        bad=EDIT|{"edits":[{"path":"tests/test_count.py","old":"self.assertTrue(True)",
            "new":"self.assertTrue(False)"}]}
        self.model=lambda b:(self.calls.append(b),plans.reply(b,PLAN if len(self.calls)==1 else bad))[1]
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(self.row()["last_outcome"],"PROJECT_EXISTING_TEST_CHANGED")
        self.assertFalse(self.tick());self.assertEqual(len(self.calls),3);self.assertEqual(self.transport.writes,[])

    def test_generic_rejected_existing_test_changed_base_stops_correction(self):
        bad=EDIT|{"edits":[{"path":"tests/test_count.py","old":"self.assertTrue(True)",
            "new":"self.assertTrue(False)"}]}
        self.model=lambda b:(self.calls.append(b),plans.reply(b,PLAN if len(self.calls)==1 else bad))[1]
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick());self.transport.drift=True
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(len(self.calls),2);self.assertEqual(self.transport.writes,[])

    def test_new_source_file_and_test_deliver_on_same_branch(self):
        plan=PLAN|{"paths":["jodata/new_module.py","tests/test_new_module.py"]}
        edit=EDIT|{"edits":[
            {"path":"jodata/new_module.py","old":"","new":"def answer():\n    return 42\n"},
            {"path":"tests/test_new_module.py","old":"","new":"import unittest\nfrom jodata.new_module import answer\nclass TestAnswer(unittest.TestCase):\n    def test_answer(self): self.assertEqual(answer(),42)\n"}]}
        self.model=lambda b: (self.calls.append(b),plans.reply(b,plan if len(self.calls)==1 else edit))[1]
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        tree_write=next(v for k,v in self.transport.writes if k=="git/trees")
        self.assertEqual({x["path"] for x in tree_write["tree"]},{"jodata/new_module.py","tests/test_new_module.py"})
        with self.assertRaisesRegex(ValueError,"PROJECT_PATH_SCOPE"):
            p.select_paths(PLAN|{"paths":["jodata/newdir/evil.py"]},PLAN["paths"])

    def test_failed_ci_is_not_success(self):
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.transport.ci_status="completed";self.transport.ci_failed=True
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_CI_FAILED")
        self.assertEqual(self.row()["status"],"failed")
        self.assertFalse(self.tick())
        self.assertFalse(p.summary(self.row()["result"])["ci_passed"])

    def start_failed_draft(self):
        self.admit();self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.transport.ci_status="completed";self.transport.ci_failed=True;self.transport.failed_job=True

    def repair_model(self,binding):
        self.calls.append(binding)
        if len(self.calls)==1:return plans.reply(binding,PLAN)
        if len(self.calls)==2:return plans.reply(binding,EDIT)
        state=p.load(self.row(),fixtures.KEY)
        req,expected=p.turn_request(self.row(),state)
        self.assertEqual(binding,expected);self.assertEqual(req["base"],HEAD)
        self.assertIn("FAIL:test_count.TestCount.test_empty",req["goal"])
        self.assertEqual(len({b["request_id"] for b in self.calls}),len(self.calls))
        return plans.reply(binding,EDIT|{"edits":[{"path":"tests/test_count.py",
            "old":"self.assertEqual(len([]), 0)","new":"self.assertEqual(len([1]), 1)"}]})

    def test_confirmed_failed_ci_repairs_same_draft_then_observes_new_ci(self):
        self.model=self.repair_model;self.start_failed_draft()
        with patch.object(p,"failed_log",return_value=["FAIL:test_count.TestCount.test_empty"]) as log:
            self.assertTrue(self.tick())
            self.assertEqual(self.row()["last_outcome"],"project_repair_ready")
            log.assert_called_once()
            self.assertTrue(self.tick(),self.row()["last_outcome"])
        self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.transport.pull["head"]["sha"],REVISED)
        self.assertEqual(len([w for w in self.transport.writes if w[0]=="pulls"]),1)
        self.assertEqual(self.transport.writes[-1],("git/refs/heads/jotasks/development-"+NONCE,{"sha":REVISED,"force":False}))
        self.transport.ci_status="completed";self.transport.ci_failed=False
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done",self.row()["last_outcome"])
        self.assertEqual(p.summary(self.row()["result"])["repairs"],1)
        self.assertEqual(p.summary(self.row()["result"])["run"],124)
        self.assertFalse(self.tick())

    def test_repair_uses_existing_signed_native_root_contract_and_unique_nonce(self):
        from ops.runner import native_owner_helper as helper
        self.model=self.repair_model;self.start_failed_draft()
        old=self.calls[-1]
        config={"binary_sha256":helper.PIN,"state":str(helper.STATE)}
        with patch.object(p,"failed_log",return_value=["FAIL:test_count.TestCount.test_empty"]):
            self.assertTrue(self.tick())
        def check(binding):
            with patch.object(helper,"CFG",self.fixture.cfg),patch.object(helper,"DB",jotasks.DB), \
                 patch.object(helper.os,"getuid",return_value=1000),patch.object(helper.os,"geteuid",return_value=1000), \
                 patch.object(batch,"read_provider_config",return_value=config):
                req,expected=p.turn_request(self.row(),p.load(self.row(),fixtures.KEY))
                self.assertEqual(binding,expected)
                self.assertEqual(helper.planning_journal(binding),(config,req))
                self.assertNotEqual(binding["request_id"],old["request_id"])
                with self.assertRaises(ValueError):helper.planning_journal(old)
                with self.assertRaises(ValueError):helper.planning_journal(binding|{"request_sha256":"0"*64})
            return self.repair_model(binding)
        self.model=check
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])

    def test_no_diagnostic_does_not_dispatch_another_model(self):
        self.start_failed_draft()
        with patch.object(p,"failed_log",return_value=[]):
            self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_CI_FAILED")
        self.assertEqual(len(self.calls),2);self.assertFalse(self.tick())

    def test_repeat_failure_and_uncertain_revision_stop_without_replay(self):
        self.model=self.repair_model;self.start_failed_draft()
        with patch.object(p,"failed_log",return_value=["FAIL:test_count.TestCount.test_empty"]):
            self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.transport.ci_status="completed"
            self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_CI_FAILED")
        self.assertEqual(len(self.calls),3);self.assertFalse(self.tick())

    def test_uncertain_revision_never_replayed(self):
        self.model=self.repair_model;self.start_failed_draft()
        with patch.object(p,"failed_log",return_value=["FAIL:test_count.TestCount.test_empty"]):
            self.assertTrue(self.tick());self.transport.lost_revision=True;self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertTrue(p.summary(self.row()["result"])["delivery_uncertain"])
        self.assertFalse(self.tick())
        self.assertEqual(len([w for w in self.transport.writes if w[0].startswith("git/refs/heads/")]),1)

    def test_foreign_failed_job_and_changed_base_never_repair(self):
        self.start_failed_draft();self.transport.foreign_job=True
        with patch.object(p,"failed_log") as log:
            self.assertTrue(self.tick());log.assert_not_called()
        self.assertEqual(self.row()["last_outcome"],"PROJECT_CI_UNCERTAIN")
        self.assertEqual(len(self.calls),2)

    def test_changed_base_after_failure_stops_repair_before_model(self):
        self.start_failed_draft()
        with patch.object(p,"failed_log",return_value=["FAIL:test_count.TestCount.test_empty"]):
            self.assertTrue(self.tick())
        self.transport.drift=True
        self.assertTrue(self.tick());self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(len(self.calls),2)

    def test_repair_cannot_remove_or_skip_original_or_added_tests(self):
        original={"tests/test_count.py":TEST}
        current=original|{"tests/test_count.py":TEST+"    def test_added(self):\n        self.assertEqual(1,2)\n"}
        for new,reason in (
            ("    def test_renamed(self):","PROJECT_REPAIR_TEST_REMOVED"),
            ("    @unittest.skip('skip')\n    def test_added(self):","PROJECT_REPAIR_TEST_WEAKENED")):
            edit={"status":"ready","reason":"","edits":[{"path":"tests/test_count.py","old":"    def test_added(self):","new":new}]}
            with self.subTest(reason=reason),self.assertRaisesRegex(ValueError,reason):
                p.apply_edits("jodata",edit,current,baseline=original)

    def test_runtime_count_failure_repaired_without_third_model_call(self):
        path="runtime/tests/test_count.py"
        driver="def main(suite):\n    if suite.countTestCases()!=587:\n        raise RuntimeError('UNEXPECTED_RUNTIME_TEST_COUNT')\n"
        for name,source in ((path,TEST),(p.COUNT_DRIVER,driver)):
            self.transport.files[name]=source
            blob=runner.git_hash("blob",source.encode());self.transport.blobs[blob]=source.encode()
            self.transport.entries.append({"path":name,"mode":"100644","blob":blob})
        self.transport.root=runner.source_tree(self.transport.entries)
        plan=PLAN|{"paths":[path]}
        edit=EDIT|{"edits":[EDIT["edits"][1]|{"path":path}]}
        self.model=lambda b:(self.calls.append(b),plans.reply(b,plan if len(self.calls)==1 else edit))[1]
        self.start_failed_draft()
        with patch.object(p,"COUNT_DRIVER_NORMALIZED",runner.git_hash("blob",driver.encode())), \
             patch.object(p,"failed_log",return_value=[p.COUNT_ERROR]):
            self.assertTrue(self.tick())
            self.assertEqual(self.row()["last_outcome"],"project_repair_ready")
            self.assertTrue(self.tick(),self.row()["last_outcome"])
        self.assertEqual(self.row()["last_outcome"],"project_ci_pending",self.row()["last_outcome"])
        self.assertEqual(len(self.calls),2)
        entries=self.transport.trees[self.transport.commit["tree"]["sha"]]
        blob=next(x["blob"] for x in entries if x["path"]==p.COUNT_DRIVER)
        self.assertEqual(self.transport.blobs[blob].decode(),driver.replace("!=587:","!=588:"))
        self.transport.ci_status="completed";self.transport.ci_failed=False
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"done")

    def test_count_repair_refuses_driver_drift_and_dynamic_discovery(self):
        driver="def main(suite):\n    if suite.countTestCases()!=587:\n        raise RuntimeError('UNEXPECTED_RUNTIME_TEST_COUNT')\n"
        with patch.object(p,"COUNT_DRIVER_NORMALIZED",runner.git_hash("blob",driver.encode())):
            self.assertEqual(p.count_driver_update(driver,driver,2),driver.replace("!=587:","!=589:"))
            for old,new,delta in ((driver,driver+"# drift",1),(driver+"# drift",driver+"# drift",1),(driver,driver,-1)):
                with self.assertRaisesRegex(ValueError,"PROJECT_TEST_COUNT_UNCERTAIN"):
                    p.count_driver_update(old,new,delta)
        path="runtime/tests/test_count.py"
        after=TEST+"    def test_added(self):\n        self.assertEqual(1,1)\n"
        self.assertEqual(p.runtime_test_increment({path:TEST},{path:after}),1)
        for changed in (after+"def load_tests(*args): pass\n",after.replace("unittest.TestCase","object"),after.replace("test_added","test_actual_german_image_ocr")):
            with self.assertRaisesRegex(ValueError,"PROJECT_TEST_COUNT_UNCERTAIN"):
                p.runtime_test_increment({path:TEST},{path:changed})

    def test_failed_log_only_exports_test_identifiers(self):
        raw=b"job\tstep\t2026-12-29T11:00:00Z FAIL: test_empty (test_count.TestCount.test_empty)\nAssertionError: private value\nRuntimeError: UNEXPECTED_RUNTIME_TEST_COUNT\nsecret token\n"
        self.assertEqual(p.failure_identifiers(raw),["FAIL:test_count.TestCount.test_empty",p.COUNT_ERROR])

    def test_registry_routes_public_modules_and_rejects_mixed_repositories(self):
        self.assertEqual(p.project_for("JoDiag: Fehler beheben"),"jodiag")
        self.assertEqual(p.project_for("JoLight und JoTune: Offline-Ausgabe"),"jo-system")
        self.assertIsNone(p.project_for("JoData und JoDiag"))
        self.assertIsNone(p.project_for("JoTasks: interne Entwicklung"))
        for project, context in (
            ("jodiag",{"jodiag/example.py":"x=1"}),
            ("jo-system",{"CONTRIBUTING.md":"Synthetic rules","JoLight/example.py":None})):
            request=profile.project_request(project,"Synthetic goal",BASE,1,NONCE,context)
            self.assertEqual(request["schema"],profile.PROJECT_REQUEST)
            self.assertFalse(request["execution_authorized"])
        self.assertFalse(profile.project_path("jo-system","CONTRIBUTING.md"))

    def test_root_helper_requires_signed_running_project_turn(self):
        from ops.runner import native_owner_helper as helper
        self.admit()
        config={"binary_sha256":helper.PIN,"state":str(helper.STATE)}
        def model(binding):
            with patch.object(helper,"CFG",self.fixture.cfg),patch.object(helper,"DB",jotasks.DB), \
                 patch.object(helper.os,"getuid",return_value=1000),patch.object(helper.os,"geteuid",return_value=1000), \
                 patch.object(batch,"read_provider_config",return_value=config):
                request,expected=p.turn_request(self.row(),p.load(self.row(),fixtures.KEY))
                self.assertEqual(expected,binding)
                self.assertEqual(helper.planning_journal(binding),(config,request))
                with self.assertRaises(ValueError):
                    helper.planning_journal(binding|{"request_sha256":"0"*64})
            return plans.reply(binding,PLAN)
        self.model=model;self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"queued")

    def test_root_request_deterministic_and_signed_journal(self):
        self.admit()
        def verify_turn(binding):
            row=self.row();state=p.load(row,fixtures.KEY)
            request,expected=p.turn_request(row,state)
            self.assertEqual(binding,expected)
            self.assertEqual(request,profile.project_request("jodata",GOAL+p.GENERIC_TEST_CONTRACT,BASE,0,binding["request_id"],state["catalog"]))
            forged=dict(row);v=json.loads(row["result"]);v["request"]["prompt"]+=" malicious";forged["result"]=json.dumps(v)
            with self.assertRaisesRegex(ValueError,"PROJECT_GRANT"):p.load(forged,fixtures.KEY)
            return plans.reply(binding,PLAN)
        self.model=verify_turn
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"queued")
