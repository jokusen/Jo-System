"""Authenticated owner and protected PR integration using offline fake GitHub."""
import base64
import copy
import json
import unittest
from unittest.mock import patch

import antigravity_project as p
import project_integration as integration
import jocontrol_forms
import jocontrol_tasks
import jocontrol_view
import jotasks
from ops.runner import native_runner as runner
from ops.runner import native_systemd as profile
import test_antigravity_batch as fixtures
import test_antigravity_planning as plans
import test_development_readonly_page as pages

BASE="a"*40
HEAD="b"*40
MERGE="c"*40
REVERT="e"*40
NONCE="d"*32
GOAL="Gemini: JoDiag: Ergänze einen neuen Test für gemischte Zeitachsen."
PATH="tests/test_auto_time_axes.py"
SOURCE="""import unittest
from jodiag.telemetry import Series, layout

class TimeAxesTest(unittest.TestCase):
    def test_incompatible_axes(self):
        left = Series("L", "V", "Zeit", ((0, 1),))
        right = Series("R", "V", "Index", ((0, 2),))
        with self.assertRaises(ValueError):
            layout([left, right])

    def test_common_axis(self):
        left = Series("L", "V", "Zeit", ((0, 1), (2, 4)))
        bounds, runs = layout([left])
        self.assertEqual(bounds, (0, 2))
"""
PLAN={"status":"ready","reason":"","paths":["jodiag/telemetry.py",PATH]}
EDIT={"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":SOURCE}]}


class FakeGitHub:
    def __init__(self,project="jodiag",extra=None,*,pr_number=7,pre_run=11,main_run=22):
        self.pr_number=pr_number;self.pre_run=pre_run;self.main_run=main_run
        self.policy=profile.PROJECTS[project]
        self.policy["workflow_blob"]=runner.git_hash("blob",b"synthetic workflow")
        self.files={"tests/test_existing.py":"import unittest\n",
                    self.policy["workflow"]:"synthetic workflow"}
        if project=="jodiag":self.files["jodiag/telemetry.py"]="def layout(s): pass\n"
        if self.policy["rules"]:self.files[self.policy["rules"]]="Offline fixtures only."
        self.files.update(extra or {})
        self.entries=[{"path":k,"mode":"100644","blob":runner.git_hash("blob",v.encode())}
                      for k,v in self.files.items()]
        self.root=runner.source_tree(self.entries)
        self.trees={self.root:copy.deepcopy(self.entries)}
        self.blobs={runner.git_hash("blob",v.encode()):v.encode() for v in self.files.values()}
        self.commits={BASE:{"sha":BASE,"tree":{"sha":self.root},"parents":[]}}
        self.main=BASE;self.refs={};self.pulls={};self.writes=[]
        self.protected=True;self.strict=True;self.enforce_admins=True;self.app_id=integration.ACTIONS_APP
        self.mergeable=True;self.pre_ci=False;self.pre_failed=False;self.main_ci=False;self.main_failed=False
        self.foreign_job=False;self.lost_merge=False;self.merged=False;self.drift_after_merge=False
        self.extra_diff=False
        self.main_attempt=1;self.main_setup_only=False;self.prior_setup_failure=False
        self.main_pending=False;self.lost_rerun=False;self.rerun_unobserved=False
        self.extra_failed_step=False
        self.branch="jotasks/development-"+NONCE
        self.rollback_branch="jotasks/revert-"+NONCE

    def _api(self,repo,path,payload=None,absent=False,method=None):
        assert repo.repository==self.policy["repository"]
        if payload is None:
            if path=="":
                return {"id":self.policy["repository_id"],"full_name":repo.repository,"private":False,"archived":False,
                    "default_branch":"main","permissions":{"push":True},"allow_merge_commit":True}
            if path=="git/ref/heads/main":return {"object":{"sha":self.main}}
            if path=="branches/main":
                return {"protected":self.protected,"commit":{"sha":self.main}}
            if path=="branches/main/protection":
                if not self.protected:return None
                return {"required_status_checks":{"strict":self.strict,"contexts":list(self.policy["ci_jobs"]),
                           "checks":[{"context":n,"app_id":self.app_id} for n in self.policy["ci_jobs"]]},
                    "required_pull_request_reviews":{"required_approving_review_count":0,
                        "require_code_owner_reviews":False,"require_last_push_approval":False,
                        "bypass_pull_request_allowances":{"users":[],"teams":[],"apps":[]}},
                    "enforce_admins":{"enabled":self.enforce_admins},
                    "allow_force_pushes":{"enabled":False},"allow_deletions":{"enabled":False},
                    "required_linear_history":{"enabled":False}}
            if path=="actions/workflows?per_page=100":
                return {"total_count":1,"workflows":[{"id":self.policy["workflow_id"],"path":self.policy["workflow"],"state":"active"}]}
            if path.startswith("contents/"+self.policy["workflow"]+"?"):
                return {"sha":self.policy["workflow_blob"],"content":base64.b64encode(b"synthetic workflow").decode()}
            if path.startswith("git/ref/heads/"):
                sha=self.refs.get(path[len("git/ref/heads/"):])
                return {"object":{"sha":sha}} if sha else None
            if path.startswith("git/commits/"):return copy.deepcopy(self.commits[path.rsplit("/",1)[1]])
            if path.startswith("git/trees/") and path.endswith("?recursive=1"):
                sha=path.split("/")[-1].split("?")[0]
                return {"sha":sha,"truncated":False,"tree":[{"path":x["path"],"mode":x["mode"],"type":"blob","sha":x["blob"]}
                                                            for x in self.trees[sha]]}
            if path.startswith("git/blobs/"):
                sha=path.rsplit("/",1)[1]
                return {"sha":sha,"encoding":"base64","content":base64.b64encode(self.blobs[sha]).decode()}
            if path.startswith("pulls/"):return copy.deepcopy(self.pulls[int(path.split("/")[1])])
            if path.startswith("actions/workflows/"+str(self.policy["workflow_id"])+"/runs?"):
                push="event=push" in path
                if not (self.main_ci if push else self.pre_ci):return {"total_count":0,"workflow_runs":[]}
                head=MERGE if push else HEAD;run=self.main_run if push else self.pre_run
                assert "head_sha="+head in path
                row={"event":"push" if push else "pull_request","workflow_id":self.policy["workflow_id"],
                     "head_sha":head,"head_branch":"main" if push else self.branch,
                     "repository":{"id":self.policy["repository_id"]},"head_repository":{"id":self.policy["repository_id"]},
                     "id":run,"run_attempt":self.main_attempt if push else 1,
                     "status":"in_progress" if push and self.main_pending else "completed",
                     "conclusion":"failure" if (self.main_failed if push else self.pre_failed) else "success",
                     "pull_requests":[] if push else [{"number":self.pr_number,"head":{"sha":HEAD}}]}
                return {"total_count":1,"workflow_runs":[row]}
            if path in tuple(f"actions/runs/{r}/attempts/{a}/jobs?per_page=100" for r in (self.pre_run,self.main_run) for a in (1,2)):
                push=f"/{self.main_run}/" in path;run=self.main_run if push else self.pre_run;head=MERGE if push else HEAD
                attempt=int(path.split("/")[4])
                old=push and attempt==1 and self.main_attempt==2
                failed=(self.prior_setup_failure if old else self.main_failed) if push else self.pre_failed
                setup=push and (self.prior_setup_failure if old else self.main_setup_only)
                jobs=[{"name":n,"status":"completed","id":200+i+1000*(attempt-1),
                    "run_id":run,"run_attempt":attempt,"head_sha":"f"*40 if self.foreign_job else head,
                    "conclusion":"failure" if failed and (n=="windows" if setup else i==0) else "success"} for i,n in enumerate(self.policy["ci_jobs"])]
                if setup:
                    for j in jobs:
                        if j["name"]=="windows":
                            j["steps"]=[{"name":"Set up job","number":1,"status":"completed","conclusion":"failure"}]
                            if self.extra_failed_step:j["steps"].append({"name":"Run tests","number":2,"status":"completed","conclusion":"failure"})
                return {"total_count":len(jobs),"jobs":jobs}
            raise AssertionError(path)
        self.writes.append((path,copy.deepcopy(payload),method))
        if path==f"actions/runs/{self.main_run}/rerun":
            assert method=="POST" and payload=={} and self.main_attempt==1
            if not self.rerun_unobserved:
                self.prior_setup_failure=self.main_setup_only
                self.main_attempt=2;self.main_pending=True
            if self.lost_rerun:raise RuntimeError("GITHUB_REQUEST_FAILED")
            return {}
        if path=="git/blobs":
            raw=base64.b64decode(payload["content"]);sha=runner.git_hash("blob",raw);self.blobs[sha]=raw
            return {"sha":sha}
        if path=="git/trees":
            entries={x["path"]:x for x in copy.deepcopy(self.trees[payload["base_tree"]])}
            for x in payload["tree"]:
                entries[x["path"]]={"path":x["path"],"mode":x["mode"],"blob":x["sha"]}
            result=list(entries.values());tree=runner.source_tree(result);self.trees[tree]=result
            return {"sha":tree}
        if path=="git/commits":
            sha=REVERT if payload["parents"]==[MERGE] else HEAD
            self.commits[sha]={"sha":sha,"tree":{"sha":payload["tree"]},"parents":[{"sha":x} for x in payload["parents"]]}
            return copy.deepcopy(self.commits[sha])
        if path=="git/refs":
            branch=payload["ref"].removeprefix("refs/heads/")
            assert branch not in self.refs
            self.refs[branch]=payload["sha"]
            return {"object":{"sha":payload["sha"]}}
        if path=="pulls":
            branch=payload["head"];number=self.pr_number+1 if branch==self.rollback_branch else self.pr_number
            self.pulls[number]={"number":number,"state":"open","draft":payload["draft"],
                "merged":False,"mergeable":self.mergeable,"mergeable_state":"clean" if self.mergeable else "dirty",
                "head":{"sha":self.refs[branch],"ref":branch,"repo":{"full_name":repo.repository}},
                "base":{"sha":self.main,"ref":"main","repo":{"full_name":repo.repository}}}
            return copy.deepcopy(self.pulls[number])
        if path==f"pulls/{self.pr_number}/merge":
            assert method=="PUT" and payload["sha"]==HEAD and payload["merge_method"]=="merge"
            assert self.main==BASE and not self.merged and not self.pulls[self.pr_number]["draft"]
            self.commits[MERGE]={"sha":MERGE,"tree":self.commits[HEAD]["tree"],"parents":[{"sha":BASE},{"sha":HEAD}]}
            self.pulls[self.pr_number]|={"state":"closed","merged":True,"merge_commit_sha":MERGE}
            self.main=MERGE;self.merged=True
            if self.lost_merge:raise RuntimeError("GITHUB_REQUEST_FAILED")
            return {"sha":MERGE,"merged":True}
        raise AssertionError(path)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.BatchTests("test_one_real_admission_then_two_ordered_turns_and_exact_ci")
        self.addCleanup(self.fixture.doCleanups);self.fixture.setUp()
        self.enterContext(patch.dict(profile.PROJECTS,{k:copy.deepcopy(profile.PROJECTS[k]) for k in ("jodiag","jodata")}))
        # Exercise historical v1 grants in the original suite; new grants
        # are independently exercised below without this legacy fixture.
        self.enterContext(patch.dict(integration.NEW_ACTIONS,{"jodiag":integration.ACTION}))
        self.enterContext(patch.object(p,"provider_ready",return_value=True))
        self.gh=FakeGitHub();self.remote=p.GitHub("jodiag",self.gh)
        self.clock=1000;self.calls=[];self.edit=EDIT

    def model(self,binding):
        self.calls.append(binding)
        return plans.reply(binding,PLAN if len(self.calls)==1 else self.edit)

    def admit(self,goal=GOAL,integrate=True,nonce=NONCE):
        return p.admit(jotasks.db,self.fixture.cfg,goal,nonce,session_check=lambda:True,
                       origin_verified=True,key=fixtures.KEY,at=fixtures.AT,integrate_tests=integrate)

    def row(self):return self.fixture.rows()[0]

    def state(self):return p.load(self.row(),fixtures.KEY)

    def tick(self):
        out=p.tick(jotasks.db,self.fixture.cfg,lambda:fixtures.AT,
                   clock=lambda:self.clock,call=self.model,github=self.remote)
        self.clock+=31
        return out

    def merge_count(self):
        return len([w for w in self.gh.writes if w[0].endswith("/merge")])

    def to_merge_ready(self):
        self.admit()
        self.assertTrue(self.tick(),self.row()["last_outcome"])
        self.assertEqual(self.state()["phase"],"edit_ready",self.row()["last_outcome"])
        self.assertTrue(self.tick(),self.row()["last_outcome"])
        self.assertEqual(self.state()["phase"],"await_ci",self.row()["last_outcome"])
        self.assertFalse(self.gh.pulls[7]["draft"])
        self.gh.pre_ci=True
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"merge_ready",self.row()["last_outcome"])

    def to_main_wait(self):
        self.to_merge_ready()
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"merge_observe",self.row()["last_outcome"])
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_main_ci",self.row()["last_outcome"])
        self.assertEqual(self.merge_count(),1)
        self.assertEqual(self.gh.main,MERGE)

    def test_plain_test_scope_rejects_effects_hooks_and_dynamic_calls(self):
        self.assertTrue(integration.test_source(SOURCE))
        bad=[
            SOURCE+"\nimport os\n",
            SOURCE.replace("import unittest","import subprocess"),
            SOURCE.replace("    def test_common_axis", "    def setUp"),
            SOURCE.replace("        bounds, runs = layout([left])","        open('outside', 'w')\n        bounds, runs = layout([left])"),
            SOURCE.replace("        self.assertEqual(bounds, (0, 2))","        self.assertEqual(left.__dict__, {})"),
            SOURCE.replace("        self.assertEqual(bounds, (0, 2))","        self.assertEqual(bounds, (0, 2))\n        left.points = ()"),
            SOURCE.replace("        with self.assertRaises(ValueError):","        with self.skipTest('skip'):"),
            SOURCE.replace("    def test_common_axis(self):","    @unittest.skip('skip')\n    def test_common_axis(self):"),
            SOURCE+"\nlayout([])\n",
            SOURCE.replace("layout([left])","eval('1')"),
            SOURCE.replace("layout([left])","layout([left])\n        self.assertTrue = len"),
        ]
        for candidate in bad:
            with self.subTest(candidate=candidate):
                with self.assertRaisesRegex(ValueError,"PROJECT_INTEGRATION_SCOPE"):integration.test_source(candidate)

    def test_http_opt_in_and_signed_scope_no_upgrade_of_existing_grant(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        route="/development/native/plan"
        fields={"goal":GOAL,"request_id":NONCE,"integrate_tests":"on","csrf":jocontrol_forms.csrf_token(token)}
        self.assertEqual(self.fixture.browser_request(route,fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.fixture.browser_request(route,fields|{"goal":"Jo-System: Tests"},token=token)[0],409)
        self.assertEqual(self.fixture.browser_request(route,fields|{"integrate_tests":"yes"},token=token)[0],409)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(self.state()["grant"]["action"],integration.ACTION)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        without={k:v for k,v in fields.items() if k!="integrate_tests"}
        self.assertEqual(self.fixture.browser_request(route,without,token=token)[0],409)
        state=self.state();state["grant"]["action"]=integration.DRAFT
        with self.assertRaisesRegex(ValueError,"PROJECT_GRANT"):
            p.load(dict(self.row())|{"result":json.dumps(state)},fixtures.KEY)

    def test_default_draft_never_merges(self):
        self.admit(integrate=False)
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertTrue(self.gh.pulls[7]["draft"])
        self.gh.pre_ci=True
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(self.merge_count(),0)

    def test_unprotected_repo_stops_before_model_or_writes(self):
        self.gh.protected=False
        self.admit()
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_PROTECTION")
        self.assertEqual(self.calls,[]);self.assertEqual(self.gh.writes,[])

    def test_incorrect_protection_after_ci_never_merges(self):
        self.to_merge_ready()
        self.gh.enforce_admins=False
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_PROTECTION")
        self.assertEqual(self.merge_count(),0)

    def test_wrong_check_app_and_loose_protection_rejected(self):
        for attr,value in (("app_id",-1),("strict",False)):
            with self.subTest(attr=attr):
                old=getattr(self.gh,attr);setattr(self.gh,attr,value)
                with self.assertRaisesRegex(ValueError,"PROJECT_INTEGRATION_PROTECTION"):
                    integration.protected(self.remote,BASE)
                setattr(self.gh,attr,old)
        self.assertEqual(self.gh.writes,[])

    def test_scope_edit_violation_stops_before_publication(self):
        self.admit()
        self.assertTrue(self.tick())
        self.edit={"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":SOURCE+"\nimport os\n"}]}
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_SCOPE")
        self.assertEqual(self.gh.writes,[])

    def test_planner_selecting_only_new_test_gets_required_reference_context(self):
        requests=[]
        def model(binding):
            self.calls.append(binding)
            state=self.state()
            request,expected=p.turn_request(self.row(),state)
            self.assertEqual(binding,expected)
            requests.append(request)
            if len(requests)==1:
                return plans.reply(binding,{"status":"ready","reason":"","paths":[PATH]})
            self.assertEqual(request["context"][integration.REFERENCE],self.gh.files[integration.REFERENCE])
            self.assertIsNone(request["context"][PATH])
            return plans.reply(binding,EDIT)
        self.model=model
        self.admit()
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["paths"],[integration.REFERENCE,PATH])
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_ci")
        self.assertEqual(len(requests),2)
        self.assertEqual(self.state()["changed_paths"],[PATH])

    def test_reference_context_does_not_authorize_production_edits(self):
        self.admit()
        self.assertTrue(self.tick())
        self.edit={"status":"ready","reason":"","edits":EDIT["edits"]+[
            {"path":integration.REFERENCE,"old":"def layout(s): pass","new":"def layout(s): return []"}]}
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_SCOPE")
        self.assertEqual(self.gh.writes,[])

    def test_missing_reference_or_multiple_new_files_refused(self):
        catalog=[integration.REFERENCE,"tests/test_existing.py"]
        with self.assertRaisesRegex(ValueError,"PROJECT_INTEGRATION_SCOPE"):
            integration.complete_paths([PATH,"tests/test_other.py"],catalog)
        with self.assertRaisesRegex(ValueError,"PROJECT_INTEGRATION_CONTEXT"):
            integration.complete_paths([PATH],["tests/test_existing.py"])
        self.assertEqual(integration.complete_paths([PATH],catalog+[ "jodiag/lpg.py","tests/test_telemetry.py"]),
                         sorted([PATH,integration.REFERENCE,"jodiag/lpg.py","tests/test_telemetry.py"]))

    def test_previous_confirmed_context_failure_resumes_once_with_fresh_binding(self):
        self.admit()
        self.assertTrue(self.tick())
        prior=self.state()
        original_grant=copy.deepcopy(prior["grant"])
        # Reconstruct the exact pre-fix state: planner selected only a null
        # new test file and the subsequent native response was unsupported.
        prior|={"phase":"editing","paths":[PATH]}
        prior["request"]=p.prepare_turn(prior,1,{PATH:None})
        old=copy.deepcopy(prior["request"])
        prior|={"phase":"failed","reason":"PROJECT_GOAL_UNSUPPORTED"}
        with jotasks.db() as c:
            p.change(c,self.row(),prior,"failed",fixtures.AT,"PROJECT_GOAL_UNSUPPORTED",fixtures.KEY)
        fresh=p.resume_missing_integration_context(jotasks.db,self.fixture.cfg,self.row()["id"],
                    key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        self.assertNotEqual(fresh,old["request_id"])
        self.assertEqual(self.state()["grant"],original_grant)
        self.assertEqual(self.state()["context_recovery"]["request_sha256"],old["request_sha256"])
        self.assertEqual(self.state()["phase"],"edit_ready")
        with self.assertRaisesRegex(ValueError,"PROJECT_CONTEXT_RECOVERY_NOT_ELIGIBLE"):
            p.resume_missing_integration_context(jotasks.db,self.fixture.cfg,self.row()["id"],
                    key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        def model(binding):
            self.calls.append(binding)
            request,_=p.turn_request(self.row(),self.state())
            self.assertEqual(request["request_id"],fresh)
            self.assertIn(integration.REFERENCE,request["context"])
            return plans.reply(binding,EDIT)
        self.model=model
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_ci")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.state()["grant"],original_grant)
        self.assertEqual(self.state()["changed_paths"],[PATH])

    def test_context_recovery_refuses_uncertain_write_and_old_draft_grant(self):
        self.admit()
        self.assertTrue(self.tick())
        state=self.state()|{"phase":"editing","paths":[PATH]}
        state["request"]=p.prepare_turn(state,1,{PATH:None})
        state|={"phase":"failed","reason":"PROJECT_GOAL_UNSUPPORTED"}
        with jotasks.db() as c:
            p.change(c,self.row(),state|{"delivery":{"step":"pr_intent"}},"failed",
                     fixtures.AT,"PROJECT_GOAL_UNSUPPORTED",fixtures.KEY)
        with self.assertRaisesRegex(ValueError,"PROJECT_CONTEXT_RECOVERY_NOT_ELIGIBLE"):
            p.resume_missing_integration_context(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        state["grant"]["action"]=integration.DRAFT
        with jotasks.db() as c:
            p.change(c,self.row(),state,"failed",fixtures.AT,"PROJECT_GOAL_UNSUPPORTED",fixtures.KEY)
        with self.assertRaisesRegex(ValueError,"PROJECT_CONTEXT_RECOVERY_NOT_ELIGIBLE"):
            p.resume_missing_integration_context(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        self.assertEqual(self.gh.writes,[])

    def test_expanded_diag_scope_preserves_old_grant_and_excludes_file_load(self):
        raw="""import unittest
from jodiag.measure_import import validate
class OfflineTests(unittest.TestCase):
    def test_invalid_schema(self):
        with self.assertRaises(ValueError):
            validate({})
"""
        self.assertTrue(integration.test_source(raw,integration.DIAG_ACTION))
        for action in (integration.ACTION,integration.DATA_ACTION):
            with self.assertRaisesRegex(ValueError,"PROJECT_INTEGRATION_SCOPE"):
                integration.test_source(raw,action)
        with self.assertRaisesRegex(ValueError,"PROJECT_INTEGRATION_SCOPE"):
            integration.test_source(raw.replace("validate","load"),integration.DIAG_ACTION)
        self.assertEqual(integration.goal_for({"action":integration.ACTION},"old"),"old"+integration.INSTRUCTION)
        with patch.dict(integration.NEW_ACTIONS,{"jodiag":integration.DIAG_ACTION}):
            self.gh=FakeGitHub(extra={"jodiag/measure_import.py":"def validate(data): pass",
                                     "jodiag/measure_compare.py":"def prepare(*args): pass"})
            self.remote=p.GitHub("jodiag",self.gh)
            self.edit={"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":raw}]}
            self.to_main_wait()
            self.assertEqual(self.state()["grant"]["action"],integration.DIAG_ACTION)
            self.assertTrue(set(integration.SCOPES[integration.DIAG_ACTION]["required"])<=set(self.state()["paths"]))
            self.gh.main_ci=True;self.assertTrue(self.tick())
            self.assertEqual(self.row()["status"],"done")

    def test_jodata_pagination_scope_full_protected_flow(self):
        raw="""import unittest
from jodata.duplicate_pages import duplicate_next_page
class PaginationTests(unittest.TestCase):
    def test_empty_page(self):
        result = duplicate_next_page("sweep", None, [], 0)
        self.assertTrue(result["sweep_reached_end"])
"""
        self.assertTrue(integration.test_source(raw,integration.DATA_ACTION))
        with self.assertRaisesRegex(ValueError,"PROJECT_INTEGRATION_SCOPE"):
            integration.test_source(raw.replace("duplicate_next_page","duplicate_group_page"),integration.DATA_ACTION)
        with self.assertRaisesRegex(ValueError,"PROJECT_INTEGRATION_SCOPE"):
            integration.test_source(raw,integration.DIAG_ACTION)
        self.gh=FakeGitHub("jodata",extra={"jodata/duplicate_pages.py":"def duplicate_next_page(*args): pass"})
        self.remote=p.GitHub("jodata",self.gh)
        self.fixture.browser_context();token=self.fixture.browser_login()
        fields={"goal":"Gemini: JoData: Teste den Dubletten-Seitenfortschritt.","request_id":NONCE,
                "integrate_tests":"on","csrf":jocontrol_forms.csrf_token(token)}
        self.assertEqual(self.fixture.browser_request("/development/native/plan",fields,token=token)[0],303)
        def model(binding):
            self.calls.append(binding)
            state=self.state()
            request,expected=p.turn_request(self.row(),state)
            self.assertEqual(binding,expected)
            if request["index"]==0:return plans.reply(binding,{"status":"ready","reason":"","paths":[PATH]})
            self.assertEqual(request["context"]["jodata/duplicate_pages.py"],self.gh.files["jodata/duplicate_pages.py"])
            self.assertEqual(request["context"]["AGENTS.md"],self.gh.files["AGENTS.md"])
            return plans.reply(binding,{"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":raw}]})
        self.model=model
        self.assertEqual(self.state()["grant"]["action"],integration.DATA_ACTION)
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_ci")
        self.gh.pre_ci=True;self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"merge_ready")
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_main_ci")
        self.gh.main_ci=True;self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(self.merge_count(),1)
        self.assertEqual(self.state()["changed_paths"],[PATH])
        self.assertFalse(integration.valid_action(self.state()["grant"]|{"project":"jodiag"}))

    def scope_data_fixture(self):
        self.gh=FakeGitHub("jodata",extra={"jodata/duplicate_pages.py":"def duplicate_next_page(*args): pass"})
        self.remote=p.GitHub("jodata",self.gh)
        raw="""import unittest
from jodata.duplicate_pages import duplicate_next_page
class PaginationTests(unittest.TestCase):
    def test_empty_page(self):
        result = duplicate_next_page("sweep", None, [], 0)
        self.assertTrue(result["sweep_reached_end"])
"""
        self.admit(goal="Gemini: JoData: Teste den Seitenfortschritt.")
        return raw

    def test_rejected_new_test_automatically_corrected_once_with_exact_grant(self):
        raw=self.scope_data_fixture()
        requests=[]
        bad=raw+"\nif __name__ == '__main__': unittest.main()\n"
        def model(binding):
            self.calls.append(binding)
            request,expected=p.turn_request(self.row(),self.state())
            self.assertEqual(binding,expected);requests.append(request)
            if request["index"]==0:
                return plans.reply(binding,{"status":"ready","reason":"","paths":[PATH]})
            content=bad if len(requests)==2 else raw
            return plans.reply(binding,{"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":content}]})
        self.model=model
        original=copy.deepcopy(self.state()["grant"])
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_scope_correction_ready")
        self.assertEqual(self.state()["phase"],"edit_ready")
        self.assertEqual(self.gh.writes,[])
        correction=self.state()["scope_correction"]
        self.assertEqual(correction["detail"],"top_level")
        self.assertEqual(correction["request_id"],requests[1]["request_id"])
        self.assertEqual(correction["request_sha256"],requests[1]["request_sha256"])
        self.assertNotIn(bad,self.row()["result"])
        self.assertEqual(self.state()["grant"],original)
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_ci")
        self.assertNotEqual(requests[1]["request_id"],requests[2]["request_id"])
        self.assertEqual(requests[1]["context"],requests[2]["context"])
        self.assertIn("No runner guard",requests[2]["goal"])
        self.assertEqual(self.state()["changed_paths"],[PATH])
        self.gh.pre_ci=True;self.assertTrue(self.tick())
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.gh.main_ci=True;self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(self.state()["grant"],original)
        self.assertEqual(self.merge_count(),1)
        self.assertEqual(len(self.calls),3)

    def test_scope_correction_stops_on_second_rejection_no_publication(self):
        raw=self.scope_data_fixture()
        bad=raw.replace('result["sweep_reached_end"]','result.get("sweep_reached_end")')
        def model(binding):
            self.calls.append(binding)
            if len(self.calls)==1:return plans.reply(binding,{"status":"ready","reason":"","paths":[PATH]})
            return plans.reply(binding,{"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":bad}]})
        self.model=model
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.state()["scope_correction"]["detail"],"call")
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_SCOPE")
        self.assertEqual(self.state()["scope_diagnostic"],"call")
        self.assertFalse(self.tick())
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.gh.writes,[])

    def test_owner_resumes_historical_scope_rejection_without_replaying(self):
        raw=self.scope_data_fixture()
        def planner(binding):
            return plans.reply(binding,{"status":"ready","reason":"","paths":[PATH]})
        self.model=planner
        self.assertTrue(self.tick())
        old=self.state()|{"phase":"editing"}
        _,entries=self.remote.tree(BASE)
        old["request"]=p.prepare_turn(old,1,self.remote.source(entries,old["paths"]))
        request=copy.deepcopy(old["request"]);grant=copy.deepcopy(old["grant"])
        old|={"phase":"failed","reason":"PROJECT_INTEGRATION_SCOPE"}
        with jotasks.db() as c:
            p.change(c,self.row(),old,"failed",fixtures.AT,"PROJECT_INTEGRATION_SCOPE",fixtures.KEY)
        # A foreign or uncertain existing branch prevents even the new request.
        self.gh.refs[self.gh.branch]=HEAD
        with self.assertRaisesRegex(ValueError,"PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE"):
            p.resume_rejected_integration_scope(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        self.gh.refs.clear()
        fresh=p.resume_rejected_integration_scope(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        self.assertNotEqual(fresh,request["request_id"])
        self.assertEqual(self.state()["grant"],grant)
        self.assertEqual(self.state()["scope_correction"]["detail"],"historical_scope")
        self.assertIsNone(self.state()["scope_correction"]["candidate_sha256"])
        with self.assertRaisesRegex(ValueError,"PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE"):
            p.resume_rejected_integration_scope(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        def model(binding):
            request2,_=p.turn_request(self.row(),self.state())
            self.assertEqual(request2["request_id"],fresh)
            self.assertEqual(request2["context"],request["context"])
            return plans.reply(binding,{"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":raw}]})
        self.model=model
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_ci")
        self.assertEqual(self.state()["grant"],grant)

    def test_queued_scope_correction_stops_on_changed_base(self):
        raw=self.scope_data_fixture()
        bad=raw+"\nif __name__ == '__main__': unittest.main()\n"
        def model(binding):
            self.calls.append(binding)
            if len(self.calls)==1:return plans.reply(binding,{"status":"ready","reason":"","paths":[PATH]})
            return plans.reply(binding,{"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":bad}]})
        self.model=model
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"edit_ready")
        self.gh.main="f"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.gh.writes,[])

    def test_scope_correction_never_reissues_uncertain_model(self):
        raw=self.scope_data_fixture()
        def planner(binding):
            return plans.reply(binding,{"status":"ready","reason":"","paths":[PATH]})
        self.model=planner
        self.assertTrue(self.tick())
        def lost(binding):raise RuntimeError("transport lost")
        self.model=lost
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertNotIn("scope_correction",self.state())
        self.assertEqual(self.gh.writes,[])
        self.assertFalse(self.tick())

    def test_jodata_unprotected_stops_before_model_and_publication(self):
        self.gh=FakeGitHub("jodata",extra={"jodata/duplicate_pages.py":"def duplicate_next_page(*args): pass"})
        self.remote=p.GitHub("jodata",self.gh)
        self.gh.protected=False
        self.admit(goal="Gemini: JoData: Teste den Seitenfortschritt.")
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_PROTECTION")
        self.assertEqual(self.calls,[]);self.assertEqual(self.gh.writes,[])

    def test_conflict_after_ci_never_merges(self):
        self.to_merge_ready()
        self.gh.pulls[7]["mergeable"]=False
        self.gh.pulls[7]["mergeable_state"]="dirty"
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_CONFLICT")
        self.assertEqual(self.merge_count(),0)

    def test_transient_merge_readiness_waits_without_new_model_or_merge(self):
        self.to_merge_ready()
        before=self.state();writes=list(self.gh.writes)
        for mergeable,status in ((None,"unknown"),(True,"blocked"),(True,"unstable")):
            self.gh.pulls[7].update(mergeable=mergeable,mergeable_state=status)
            self.assertTrue(self.tick())
            self.assertEqual(self.row()["status"],"queued")
            self.assertEqual(self.row()["last_outcome"],"project_merge_readiness_wait")
            self.assertEqual(self.state(),before)
            self.assertEqual(self.gh.writes,writes)
            self.assertEqual(len(self.calls),2)
        with jotasks.db() as c:p.recover(c,fixtures.AT)
        self.gh.pulls[7].update(mergeable=True,mergeable_state="clean")
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"merge_observe")
        self.assertEqual(self.merge_count(),1)
        self.assertTrue(self.tick())
        self.gh.main_ci=True;self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(len(self.calls),2)

    def test_merge_readiness_timeout_keeps_original_deadline(self):
        self.to_merge_ready()
        self.gh.pulls[7].update(mergeable=None,mergeable_state="unknown")
        self.clock=self.state()["merge_ready_since"]+880
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_PENDING_TIMEOUT")
        self.assertEqual(self.merge_count(),0)
        self.assertEqual(len(self.calls),2)

    def test_pending_merge_still_rejects_changed_ref_or_protection(self):
        self.to_merge_ready()
        self.gh.pulls[7].update(mergeable=True,mergeable_state="blocked")
        self.gh.refs[self.gh.branch]="f"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_CONFLICT")
        self.assertEqual(self.merge_count(),0)

    def test_pending_merge_never_overrides_protection(self):
        self.to_merge_ready()
        self.gh.pulls[7].update(mergeable=None,mergeable_state="unknown")
        self.gh.enforce_admins=False
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_PROTECTION")
        self.assertEqual(self.merge_count(),0)

    def test_historical_conflict_recovery_only_reuses_verified_delivery(self):
        self.to_merge_ready()
        self.gh.pulls[7].update(mergeable=False,mergeable_state="dirty")
        self.assertTrue(self.tick())
        original=self.state();writes=list(self.gh.writes)
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTEGRATION_CONFLICT")
        self.gh.pulls[7].update(mergeable=True,mergeable_state="clean")
        intent=p.resume_confirmed_merge_readiness(jotasks.db,self.fixture.cfg,
            self.row()["id"],key=fixtures.KEY,at=fixtures.AT,clock=lambda:self.clock,github=self.remote)
        self.assertEqual(intent["head"],HEAD)
        self.assertEqual(self.state()["grant"],original["grant"])
        self.assertEqual(self.state()["proof"],original["proof"])
        self.assertEqual(self.state()["delivery"],original["delivery"])
        self.assertEqual(self.gh.writes,writes)
        self.assertEqual(len(self.calls),2)
        self.assertTrue(self.tick())
        self.assertTrue(self.tick())
        self.gh.main_ci=True;self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(self.merge_count(),1)
        self.assertEqual(len(self.calls),2)
        with self.assertRaisesRegex(ValueError,"PROJECT_MERGE_RECOVERY_NOT_ELIGIBLE"):
            p.resume_confirmed_merge_readiness(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,clock=lambda:self.clock,github=self.remote)

    def test_recovery_rejects_uncertain_merge_intent_and_changed_ci(self):
        self.to_merge_ready()
        self.gh.pulls[7].update(mergeable=False,mergeable_state="dirty")
        self.assertTrue(self.tick())
        self.gh.pulls[7].update(mergeable=True,mergeable_state="clean")
        old=self.state()
        self.gh.foreign_job=True
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_UNCERTAIN"):
            p.resume_confirmed_merge_readiness(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,clock=lambda:self.clock,github=self.remote)
        self.assertEqual(self.state(),old)
        self.gh.foreign_job=False
        with jotasks.db() as c:
            p.change(c,self.row(),old|{"merge_intent":{"pr":7}},"failed",fixtures.AT,
                     "PROJECT_INTEGRATION_CONFLICT",fixtures.KEY)
        with self.assertRaisesRegex(ValueError,"PROJECT_MERGE_RECOVERY_NOT_ELIGIBLE"):
            p.resume_confirmed_merge_readiness(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,clock=lambda:self.clock,github=self.remote)
        self.assertEqual(self.merge_count(),0)
        self.assertEqual(len(self.calls),2)

    def test_foreign_success_jobs_not_accepted(self):
        self.to_merge_ready();self.gh.foreign_job=True
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_CI_UNCERTAIN")
        self.assertEqual(self.merge_count(),0)

    def test_main_advanced_before_merge_stops(self):
        self.to_merge_ready();self.gh.main="f"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(self.merge_count(),0)

    def prepare_order(self):
        self.enterContext(patch.dict(integration.NEW_ACTIONS,{"jodiag":integration.DIAG_ACTION}))
        self.gh=FakeGitHub(extra={"jodiag/measure_import.py":"def validate(data): pass",
                                 "jodiag/measure_compare.py":"def prepare(*args): pass"})
        self.remote=p.GitHub("jodiag",self.gh)
        self.order_goal=GOAL+"; danach ergänze einen Test für leere Messreihen."
        self.fixture.browser_context();token=self.fixture.browser_login()
        self.order_token=token
        self.order_fields={"goal":self.order_goal,"request_id":NONCE,
                 "integrate_tests":"on","csrf":jocontrol_forms.csrf_token(token)}
        route="/development/native/plan"
        self.assertEqual(self.fixture.browser_request(route,self.order_fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,self.order_fields,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.fixture.browser_request(route,{k:v for k,v in self.order_fields.items() if k!="integrate_tests"},token=token)[0],409)
        self.assertEqual(self.fixture.browser_request(route,self.order_fields,token=token)[0],303)
        self.assertEqual(self.fixture.browser_request(route,self.order_fields,token=token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertEqual(self.state()["grant"]["goal"],GOAL)
        self.assertEqual(self.state()["grant"]["order"]["goal"],self.order_goal)
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.gh.pre_ci=True;self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_main_ci")
        self.assertTrue(self.tick())
        self.assertEqual(len(self.fixture.rows()),1)
        self.gh.main_ci=True

    def test_one_admission_two_sequential_protected_merges_and_final_proof(self):
        self.prepare_order()
        self.assertTrue(self.tick())
        first,second=self.fixture.rows()
        self.assertEqual((first["status"],second["status"]),("done","queued"))
        one=p.load(first,fixtures.KEY);two=p.load(second,fixtures.KEY)
        self.assertEqual(two["grant"]["order"]["previous"],[p.order_receipt(one)])
        self.assertEqual(two["grant"]["goal"],"Gemini: JoDiag: ergänze einen Test für leere Messreihen.")
        self.assertEqual(two["grant"]["nonce"],p.order_nonce(NONCE,1))
        self.assertNotEqual(one["grant"]["approval"],two["grant"]["approval"])
        self.assertEqual(self.fixture.browser_request("/development/native/plan",self.order_fields,token=self.order_token)[0],303)
        self.assertEqual(len(self.fixture.rows()),2)
        summary=jocontrol_tasks.tasks_snapshot(jotasks.DB)["current_development"]["native_project"]
        self.assertEqual((len(summary["order"]["completed"]),summary["order"]["total"]),(1,2))
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        self.assertIn("1 von 2 Teilaufträgen abgeschlossen",html)
        self.assertEqual(self.merge_count(),1)
        first_merge=MERGE
        next_head="4"*40;next_merge="5"*40
        next_path="tests/test_order_empty_series.py"
        prior={**self.gh.files,PATH:SOURCE}
        with patch.multiple(__import__(__name__),BASE=first_merge,HEAD=next_head,MERGE=next_merge,NONCE=two["grant"]["nonce"]):
            self.gh=FakeGitHub(extra=prior,pr_number=17,pre_run=33,main_run=44)
            self.remote=p.GitHub("jodiag",self.gh)
            def model(binding):
                self.calls.append(binding)
                row=self.fixture.rows()[-1];state=p.load(row,fixtures.KEY)
                request,expected=p.turn_request(row,state)
                self.assertEqual(expected,binding)
                self.assertEqual(state["base"],first_merge)
                if request["index"]==0:
                    return plans.reply(binding,{"status":"ready","reason":"","paths":[next_path]})
                return plans.reply(binding,{"status":"ready","reason":"","edits":[{"path":next_path,"old":"","new":SOURCE.replace("TimeAxesTest","SecondOrderTest")}]})
            self.model=model
            self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.gh.pre_ci=True;self.assertTrue(self.tick())
            self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.gh.main_ci=True;self.assertTrue(self.tick())
            self.assertEqual(self.merge_count(),1)
        rows=self.fixture.rows()
        self.assertEqual([r["status"] for r in rows],["done","done"])
        last=p.load(rows[-1],fixtures.KEY)
        self.assertEqual(last["merged_sha"],next_merge)
        self.assertEqual(last["main_proof"],{"run":44,"attempt":1,"passed":True})
        summary=jocontrol_tasks.tasks_snapshot(jotasks.DB)["current_development"]["native_project"]
        self.assertEqual([r["pr"] for r in summary["order"]["completed"]],[7,17])
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        self.assertIn("2 von 2 Teilaufträgen abgeschlossen",html)
        self.assertIn("Gesamtauftrag abgeschlossen",html)
        self.assertEqual(len(self.calls),4)

    def test_order_does_not_advance_without_successful_main_ci(self):
        self.prepare_order();self.gh.main_failed=True
        self.assertTrue(self.tick())
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertEqual(self.state()["phase"],"rollback_ready")
        self.assertEqual(len(self.calls),2)
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(len(self.fixture.rows()),1)

    def test_order_waits_for_selected_provider_without_replaying(self):
        self.prepare_order()
        with patch.object(p,"provider_ready",return_value=False):
            self.assertTrue(self.tick())
            self.assertEqual(self.state()["phase"],"order_wait")
            self.assertEqual(len(self.fixture.rows()),1)
            self.assertEqual(len(self.calls),2)
        self.clock+=61
        self.assertTrue(self.tick())
        self.assertEqual([r["status"] for r in self.fixture.rows()],["done","queued"])
        self.assertEqual(len(self.calls),2)

    def test_order_rejects_changed_predecessor_and_history_before_model(self):
        self.prepare_order();self.assertTrue(self.tick())
        one,two=self.fixture.rows()
        with jotasks.db() as c:c.execute("UPDATE jobs SET status='failed' WHERE id=?",(one["id"],))
        self.assertTrue(self.tick())
        self.assertEqual(self.fixture.rows()[-1]["last_outcome"],"PROJECT_ORDER_HISTORY")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.merge_count(),1)

    def test_order_restart_after_atomic_handoff_never_creates_duplicate(self):
        self.prepare_order();self.assertTrue(self.tick())
        first,second=self.fixture.rows()
        with jotasks.db() as c:p.recover(c,fixtures.AT)
        self.assertEqual(self.fixture.rows(),[first,second])
        self.assertEqual(self.fixture.browser_request("/development/native/plan",self.order_fields,token=self.order_token)[0],303)
        self.assertEqual(len(self.fixture.rows()),2)
        # Another main revision is not the previously verified dependency.
        self.gh.main="9"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.fixture.rows()[-1]["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(self.merge_count(),1)
        self.assertEqual(len(self.calls),2)

    def test_order_cancel_queued_successor_does_not_run_later_steps(self):
        self.prepare_order();self.assertTrue(self.tick())
        first,second=self.fixture.rows()
        with jotasks.db() as c:
            c.execute("UPDATE jobs SET status='cancelled' WHERE id=? AND status='queued'",(second["id"],))
        self.assertFalse(self.tick())
        self.assertEqual([r["status"] for r in self.fixture.rows()],["done","cancelled"])
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.merge_count(),1)

    def test_order_parser_rejects_ambiguous_or_expanding_goals(self):
        for text in (GOAL+"; danach JoData: Teste Seiten.",
                     GOAL+"; danach Codex: Ergänze etwas.",
                     GOAL+"; danach ",
                     GOAL+"; danach JoDiag: Ergänze einen neuen Test für gemischte Zeitachsen."):
            with self.subTest(text=text),self.assertRaises(ValueError):p.order_goals(text,"jodiag")
        self.assertIsNone(p.order_goals(GOAL,"jodiag"))

    def prepare_decomposition(self,answer=None,*,automatic=False,goal=None):
        self.enterContext(patch.dict(integration.NEW_ACTIONS,{"jodiag":integration.DIAG_ACTION}))
        self.gh=FakeGitHub(extra={"jodiag/measure_import.py":"def validate(data): pass",
                                 "jodiag/measure_compare.py":"def prepare(*args): pass"})
        self.remote=p.GitHub("jodiag",self.gh)
        self.free_goal=(" " if automatic else "Gemini: ")+"JoDiag: Verbessere die Testabdeckung der Diagramme bei ungültigen Achsen und fehlenden Messwerten."
        self.free_goal=goal if goal is not None else self.free_goal.strip()
        self.plan={"status":"ready","reason":"","tasks":[
            {"function":"layout","test_file":PATH,"objective":"Gemischte Zeitachsen ablehnen und gleiche Achsen korrekt darstellen."},
            {"function":"segments","test_file":"tests/test_planned_missing.py","objective":"Fehlende Messwerte trennen und leere Messreihen abdecken."}]}
        self.fixture.browser_context();token=self.fixture.browser_login()
        self.plan_token=token
        self.plan_fields={"goal":self.free_goal,"request_id":NONCE,
                 "decompose_tests":"on","csrf":jocontrol_forms.csrf_token(token)}
        route="/development/native/plan"
        self.assertEqual(self.fixture.browser_request(route,self.plan_fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,self.plan_fields,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.fixture.browser_request(route,self.plan_fields,token=token)[0],303)
        self.assertEqual(self.fixture.browser_request(route,self.plan_fields,token=token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertEqual(self.state()["phase"],"decompose_catalog")
        self.assertEqual(self.state()["grant"]["goal"],self.free_goal)
        def model(binding):
            self.calls.append(binding)
            state=self.state()
            request,expected=p.turn_request(self.row(),state)
            self.assertEqual(binding,expected)
            self.assertEqual(request["index"],2)
            self.assertEqual(request["goal"],self.free_goal)
            self.assertEqual(set(request["context"]["sources"]),set(profile.DECOMPOSITION_SOURCES["jodiag"]))
            self.assertFalse(request["execution_authorized"])
            return plans.reply(binding,self.plan if answer is None else answer)
        self.model=model

    def test_free_goal_one_planning_turn_then_two_verified_merges(self):
        self.prepare_decomposition()
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"decompose_ready",self.row()["last_outcome"])
        self.assertEqual(self.gh.writes,[])
        # A restart or the original HTTP request cannot repeat the plan.
        with jotasks.db() as c:p.recover(c,fixtures.AT)
        self.assertTrue(self.tick())
        order=self.state()["grant"]["order"]
        self.assertEqual(order["version"],2)
        self.assertEqual(order["goal"],self.free_goal)
        self.assertEqual(order["plan"]["tasks"],self.plan["tasks"])
        self.assertEqual(self.fixture.browser_request("/development/native/plan",self.plan_fields,token=self.plan_token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"edit_ready")
        def first_edit(binding):
            self.calls.append(binding)
            request,expected=p.turn_request(self.row(),self.state())
            self.assertEqual(binding,expected)
            self.assertEqual(request["index"],1)
            self.assertIn(PATH,request["context"])
            self.assertIsNone(request["context"][PATH])
            return plans.reply(binding,EDIT)
        self.model=first_edit
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_ci",self.row()["last_outcome"])
        self.gh.pre_ci=True;self.assertTrue(self.tick())
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_main_ci")
        self.assertTrue(self.tick())
        self.assertEqual(len(self.fixture.rows()),1)
        self.gh.main_ci=True;self.assertTrue(self.tick())
        first,second=self.fixture.rows()
        self.assertEqual((first["status"],second["status"]),("done","queued"))
        two=p.load(second,fixtures.KEY)
        self.assertEqual(two["grant"]["order"]["plan"],order["plan"])
        self.assertEqual(two["grant"]["order"]["previous"],[p.order_receipt(p.load(first,fixtures.KEY))])
        self.assertEqual(len(self.calls),2)
        first_merge=MERGE;next_head="4"*40;next_merge="5"*40
        next_path=self.plan["tasks"][1]["test_file"]
        source='''import unittest
from jodiag.telemetry import Series, segments

class MissingTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(segments(Series("x","V","Zeit",())), [])
'''
        prior={**self.gh.files,PATH:SOURCE}
        with patch.multiple(__import__(__name__),BASE=first_merge,HEAD=next_head,MERGE=next_merge,NONCE=two["grant"]["nonce"]):
            self.gh=FakeGitHub(extra=prior,pr_number=17,pre_run=33,main_run=44)
            self.remote=p.GitHub("jodiag",self.gh)
            def second_edit(binding):
                self.calls.append(binding)
                row=self.fixture.rows()[-1];state=p.load(row,fixtures.KEY)
                request,expected=p.turn_request(row,state)
                self.assertEqual(binding,expected)
                self.assertEqual(request["index"],1)
                self.assertEqual(state["base"],first_merge)
                self.assertIsNone(request["context"][next_path])
                return plans.reply(binding,{"status":"ready","reason":"","edits":[{"path":next_path,"old":"","new":source}]})
            self.model=second_edit
            self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.gh.pre_ci=True;self.assertTrue(self.tick())
            self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.gh.main_ci=True;self.assertTrue(self.tick())
            self.assertEqual(self.merge_count(),1)
        self.assertEqual([r["status"] for r in self.fixture.rows()],["done","done"])
        self.assertEqual(len(self.calls),3)
        summary=jocontrol_tasks.tasks_snapshot(jotasks.DB)["current_development"]["native_project"]
        self.assertEqual(summary["order"]["goal"],self.free_goal)
        self.assertEqual([r["pr"] for r in summary["order"]["completed"]],[7,17])
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        self.assertIn("2 von 2 Teilaufträgen abgeschlossen",html)
        self.assertIn("Gesamtauftrag abgeschlossen",html)

    def test_decomposition_rejects_unapproved_functions_or_files(self):
        self.prepare_decomposition()
        for bad in (
            self.plan["tasks"]+[dict(self.plan["tasks"][0])],
            [dict(self.plan["tasks"][0],function="load")],
            [dict(self.plan["tasks"][0],test_file="jodiag/telemetry.py")],
            [dict(self.plan["tasks"][0],test_file="tests/../test_foo.py")],
            [dict(self.plan["tasks"][0],objective="Work: ändere die CI")],
            [dict(self.plan["tasks"][0],objective="Ändere JoData")],
            [dict(self.plan["tasks"][0],objective="")],
        ):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                p.decomposition_goals(self.free_goal,"jodiag",bad)
        self.plan["tasks"][0]["test_file"]="tests/test_existing.py"
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_DECOMPOSITION_PLAN")
        self.assertEqual(self.gh.writes,[])
        self.assertEqual(len(self.calls),1)

    def test_decomposition_refusal_never_creates_partial_tasks(self):
        self.prepare_decomposition({"status":"unsupported","reason":"Produktionsänderung verlangt","tasks":[]})
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_GOAL_UNSUPPORTED")
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertEqual(self.gh.writes,[])

    def test_decomposition_restart_interrupted_turn_is_not_replayed(self):
        self.prepare_decomposition()
        def interrupted(binding):
            self.calls.append(binding)
            with jotasks.db() as c:p.recover(c,fixtures.AT)
            raise RuntimeError("interrupted")
        # Simulate the durable running checkpoint and owner restart, not an
        # actual model invocation or a second write after recovery.
        with jotasks.db() as c:
            row=c.execute("SELECT * FROM jobs").fetchone()
            p.change(c,row,p.load(row,fixtures.KEY)|{"phase":"decomposing"},"running",fixtures.AT,"project_decomposing",fixtures.KEY)
            p.recover(c,fixtures.AT)
        self.assertFalse(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_INTERRUPTED")
        self.assertEqual(self.calls,[])
        self.assertEqual(self.gh.writes,[])

    def test_decomposition_rejects_changed_base_before_next_model_call(self):
        self.prepare_decomposition()
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.gh.main="9"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.gh.writes,[])

    def test_decomposition_retries_read_after_plan_without_new_provider_call(self):
        self.prepare_decomposition()
        self.assertTrue(self.tick())
        saved=self.state()
        self.assertEqual(saved["phase"],"decompose_ready")
        with patch.object(self.remote,"verify",side_effect=RuntimeError("GITHUB_REQUEST_FAILED")):
            self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_read_retry")
        self.assertEqual(self.state()["decomposition_plan"],saved["decomposition_plan"])
        self.assertEqual(len(self.calls),1)
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"catalog")
        self.assertEqual(len(self.calls),1)

    def test_decomposition_provider_wait_keeps_plan_and_no_replay(self):
        self.prepare_decomposition();self.assertTrue(self.tick())
        with patch.object(p,"provider_ready",return_value=False):
            self.assertTrue(self.tick())
            self.assertEqual(self.state()["phase"],"decompose_ready")
            self.assertEqual(self.row()["last_outcome"],"project_decomposition_provider_wait")
        self.clock+=61
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"catalog")
        self.assertEqual(len(self.calls),1)

    def test_decomposition_original_goal_is_not_a_public_artifact(self):
        self.prepare_decomposition()
        self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        def leak(binding):
            self.calls.append(binding)
            return plans.reply(binding,{"status":"ready","reason":"","edits":[
                {"path":PATH,"old":"","new":repr(self.free_goal)+"\n"+SOURCE}]})
        self.model=leak
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_PRIVATE_GOAL")
        self.assertEqual(self.gh.writes,[])

    def test_automatic_plan_provider_switch_preserves_goal_base_and_scope(self):
        self.prepare_decomposition(automatic=True)
        old=self.state()["grant"]
        def first_failure(binding):
            self.calls.append(binding)
            raise ValueError("NATIVE_DECOMPOSITION_EXIT_QUOTA")
        self.model=first_failure
        self.assertTrue(self.tick())
        saved=self.state();switch=saved["planning_switch"]
        self.assertEqual(saved["grant"],old)
        self.assertEqual(switch["from"],old["provider"])
        self.assertNotEqual(switch["from"],switch["to"])
        self.assertEqual(self.row()["last_outcome"],"project_decomposition_provider_switched")
        self.assertEqual(self.gh.writes,[])
        with jotasks.db() as c:p.recover(c,fixtures.AT)
        def model(binding):
            self.calls.append(binding)
            request,expected=p.turn_request(self.row(),self.state())
            self.assertEqual(binding,expected)
            self.assertEqual(request["goal"],self.free_goal)
            self.assertEqual(request["base"],BASE)
            self.assertEqual(request.get("provider","gemini"),switch["to"])
            self.assertNotEqual(request["request_id"],switch["request_id"])
            if switch["to"]=="gemini":return plans.reply(binding,self.plan)
            raw=json.dumps(self.plan).encode()
            return {"binding":binding,"stdout":base64.b64encode(raw).decode(),
                    "returncode":0,"output_sha256":p.hashlib.sha256(raw).hexdigest(),"provider":"codex"}
        self.model=model
        with patch.object(p,"provider_ready",return_value=False):
            self.assertTrue(self.tick())
        self.assertEqual(len(self.calls),1)
        self.clock+=61
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"decompose_ready",self.row()["last_outcome"])
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["grant"]["order"]["plan"]["planning_switch"],switch)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.gh.writes,[])
        self.assertEqual(self.fixture.browser_request("/development/native/plan",self.plan_fields,token=self.plan_token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)

    def test_automatic_gemini_failure_switches_to_codex_without_new_goal(self):
        self.prepare_decomposition(automatic=True,goal="JoDiag: Prüfe Grenzfälle der Messwerte.")
        self.assertEqual(self.state()["grant"]["provider"],"gemini")
        def failure(binding):
            self.calls.append(binding)
            raise ValueError("NATIVE_DECOMPOSITION_EXIT_OTHER")
        self.model=failure
        self.assertTrue(self.tick())
        saved=self.state()
        self.assertEqual(saved["planning_switch"]["to"],"codex")
        self.assertEqual(p.summary(self.row()["result"])["provider"],"codex")
        self.gh.main="9"*40
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_BASE_CHANGED")
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.gh.writes,[])

    def test_explicit_provider_failure_is_not_automatically_switched(self):
        self.prepare_decomposition()
        def failure(binding):
            self.calls.append(binding)
            raise ValueError("NATIVE_DECOMPOSITION_EXIT_AUTH")
        self.model=failure
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"NATIVE_DECOMPOSITION_EXIT_AUTH")
        self.assertFalse(self.tick())
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.gh.writes,[])

    def test_automatic_switch_only_once_and_never_on_uncertain_exit(self):
        self.prepare_decomposition(automatic=True)
        def failure(binding):
            self.calls.append(binding)
            raise ValueError("NATIVE_DECOMPOSITION_EXIT_NETWORK")
        self.model=failure
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(len(self.calls),2)
        self.assertFalse(self.tick())
        self.assertEqual(self.gh.writes,[])

    def test_unconfirmed_automatic_planning_exit_is_not_replayed(self):
        self.prepare_decomposition(automatic=True)
        def failure(binding):
            self.calls.append(binding)
            raise ValueError("NATIVE_ROOT_TURN_UNCONFIRMED")
        self.model=failure
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"NATIVE_ROOT_TURN_UNCONFIRMED")
        self.assertFalse(self.tick());self.assertEqual(len(self.calls),1)
        self.assertEqual(self.gh.writes,[])

    def test_attended_historical_recovery_reuses_only_exact_public_context(self):
        self.prepare_decomposition()
        def failure(binding):
            self.calls.append(binding)
            raise ValueError("NATIVE_MODEL_EXIT_NONZERO")
        self.model=failure
        self.assertTrue(self.tick())
        old=self.state()
        self.gh.main="9"*40
        with self.assertRaisesRegex(ValueError,"PROJECT_BASE_CHANGED"):
            p.resume_failed_decomposition(jotasks.db,self.fixture.cfg,self.row()["id"],
                provider="codex",key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        self.gh.main=BASE
        fresh=p.resume_failed_decomposition(jotasks.db,self.fixture.cfg,self.row()["id"],
            provider="codex",key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        state=self.state()
        self.assertEqual(state["grant"]["approval"],old["grant"]["approval"])
        self.assertEqual(state["grant"]["action"],old["grant"]["action"])
        self.assertEqual(state["grant"]["goal"],self.free_goal.replace("Gemini:","Codex:",1))
        self.assertEqual(state["planning_switch"]["original_goal"],self.free_goal)
        self.assertNotEqual(fresh,old["request"]["request_id"])
        self.assertEqual(self.gh.writes,[])
        def model(binding):
            self.calls.append(binding)
            request,expected=p.turn_request(self.row(),self.state())
            self.assertEqual(binding,expected)
            self.assertEqual(request["request_id"],fresh)
            self.assertEqual(request["context"],old["request"]["context"])
            raw=json.dumps(self.plan).encode()
            return {"binding":binding,"stdout":base64.b64encode(raw).decode(),
                    "returncode":0,"output_sha256":p.hashlib.sha256(raw).hexdigest(),"provider":"codex"}
        self.model=model
        self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.state()["grant"]["order"]["plan"]["planning_switch"]["mode"],"attended")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.gh.writes,[])
        with self.assertRaisesRegex(ValueError,"PROJECT_DECOMPOSITION_RECOVERY"):
            p.resume_failed_decomposition(jotasks.db,self.fixture.cfg,self.row()["id"],
                provider="gemini",key=fixtures.KEY,at=fixtures.AT,github=self.remote)

    def test_planned_contract_examples_are_accepted_by_actual_scope(self):
        for function,source in integration.CONTRACT_EXAMPLES.items():
            with self.subTest(function=function):
                self.assertTrue(integration.test_source(source,integration.DIAG_ACTION))
                grant={"action":integration.DIAG_ACTION,"order":{"version":2,"index":0,
                    "plan":{"tasks":[{"function":function,"test_file":PATH}]}}}
                integration.planned_test_scope(grant,{PATH:source})
                # No widening of the old AST gate or import policy.
                for unsafe in (source+"\nif __name__ == '__main__': unittest.main()",
                               source.replace("import unittest","import unittest\nimport os",1)):
                    with self.assertRaises(integration.ScopeRejection):
                        integration.planned_test_scope(grant,{PATH:unsafe})

    def test_new_planned_edit_has_versioned_grammar_and_one_correction(self):
        self.prepare_decomposition()
        self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        requests=[]
        def model(binding):
            self.calls.append(binding)
            request,_=p.turn_request(self.row(),self.state())
            requests.append(request)
            self.assertIn("Build variants with dict(base, key=value)",request["goal"])
            self.assertIn("directly calls layout",request["goal"])
            content=SOURCE+"\nif __name__ == '__main__': unittest.main()" if len(requests)==1 else SOURCE
            return plans.reply(binding,{"status":"ready","reason":"","edits":[{"path":PATH,"old":"","new":content}]})
        self.model=model
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["scope_correction"]["detail"],"top_level")
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_ci")
        self.assertEqual(requests[0]["context"],requests[1]["context"])
        self.assertNotEqual(requests[0]["request_id"],requests[1]["request_id"])

    def test_attended_contract_recovery_preserves_original_plan_and_prior_requests(self):
        self.prepare_decomposition()
        self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        # Reconstruct the historical pre-contract running request and rejection.
        old=self.state();old.pop("test_contract");old["phase"]="editing"
        _,entries=self.remote.tree(BASE)
        context=self.remote.source(entries,old["paths"])
        old["request"]=p.prepare_turn(old,1,context)
        old["mac"]=p.signed(old,fixtures.KEY)["mac"]
        replacement,_=p.scope_correction_state(old,old["request"],"top_level","1"*64)
        replacement["phase"]="editing"
        replacement["request"]=p.prepare_turn(replacement,1,context)
        replacement.update(phase="failed",reason="PROJECT_INTEGRATION_SCOPE",scope_diagnostic="structure")
        with jotasks.db() as c:
            p.change(c,self.row(),replacement,"failed",fixtures.AT,"PROJECT_INTEGRATION_SCOPE",fixtures.KEY)
        historical=self.state();grant=historical["grant"]
        self.gh.refs[self.gh.branch]=HEAD
        with self.assertRaisesRegex(ValueError,"PROJECT_TEST_CONTRACT"):
            p.resume_planned_test_contract(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        self.gh.refs.clear()
        fresh=p.resume_planned_test_contract(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        self.assertEqual(self.state()["grant"],grant)
        self.assertEqual(self.state()["scope_correction"],historical["scope_correction"])
        self.assertEqual(self.state()["scope_resume"]["request_id"],historical["request"]["request_id"])
        self.assertEqual(self.state()["phase"],"edit_ready")
        self.assertEqual(self.gh.writes,[])
        with self.assertRaisesRegex(ValueError,"PROJECT_TEST_CONTRACT"):
            p.resume_planned_test_contract(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        def model(binding):
            self.calls.append(binding)
            request,_=p.turn_request(self.row(),self.state())
            self.assertEqual(request["request_id"],fresh)
            self.assertEqual(request["context"],context)
            self.assertIn("Last rejection: structure",request["goal"])
            return plans.reply(binding,EDIT)
        self.model=model
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_ci",self.row()["last_outcome"])
        self.assertEqual(self.state()["grant"],grant)
        self.assertEqual(len(self.calls),2)

    def test_decomposition_target_cannot_silently_change(self):
        self.prepare_decomposition()
        self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        state=self.state()
        grant=state["grant"]
        self.assertEqual(p.planned_task(grant)["function"],"layout")
        valid_other='''import unittest
from jodiag.telemetry import Series, segments

class OtherTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(segments(Series("x","V","Zeit",())), [])
'''
        self.assertTrue(integration.test_source(valid_other,integration.DIAG_ACTION))
        with self.assertRaises(integration.ScopeRejection):
            integration.planned_test_scope(grant,{PATH:valid_other})
        with self.assertRaises(integration.ScopeRejection):
            integration.planned_test_scope(grant,{"tests/test_other.py":SOURCE})
        self.assertEqual(self.gh.writes,[])

    def test_merge_and_main_ci_required_for_done(self):
        self.to_main_wait()
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"queued")
        self.gh.main_ci=True
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(self.state()["main_proof"],{"run":22,"attempt":1,"passed":True})
        self.assertEqual(self.merge_count(),1);self.assertEqual(len(self.calls),2)
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        summary=snap["current_development"]["native_project"]
        self.assertTrue(summary["main_ci_passed"]);self.assertEqual(summary["merged_sha"],MERGE)
        html=jocontrol_view.render(snap,pages.PLANNER,pages.PROVIDERS,csrf="synthetic").decode()
        self.assertIn("Hauptversion: CI bestanden",html)
        self.assertIn("https://github.com/jo-reference-owner/JoDiag/commit/"+MERGE,html)

    def test_lost_merge_ack_and_restart_observe_without_second_merge(self):
        self.to_merge_ready();self.gh.lost_merge=True
        self.assertTrue(self.tick())
        state=self.state();self.assertEqual(state["phase"],"merge_observe")
        self.assertNotIn("merge_reply",state);self.assertEqual(self.merge_count(),1)
        with jotasks.db() as c:
            c.execute("UPDATE jobs SET status='running' WHERE id=?",(self.row()["id"],))
            p.recover(c,fixtures.AT)
        self.assertEqual(self.row()["status"],"queued")
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_main_ci")
        self.gh.main_ci=True;self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"done");self.assertEqual(self.merge_count(),1)

    def reruns(self):
        return [w for w in self.gh.writes if w[0].endswith("/rerun")]

    def test_windows_setup_only_rerun_keeps_order_and_requires_all_new_jobs(self):
        self.prepare_order()
        self.gh.main_failed=True;self.gh.main_setup_only=True
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"await_main_ci")
        self.assertEqual(len(self.reruns()),1)
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertTrue(self.tick())
        self.assertEqual(len(self.fixture.rows()),1)
        self.gh.main_pending=False;self.gh.main_failed=False
        self.assertTrue(self.tick())
        first,second=self.fixture.rows()
        self.assertEqual((first["status"],second["status"]),("done","queued"))
        self.assertEqual(p.load(first,fixtures.KEY)["main_proof"],{"run":22,"attempt":2,"passed":True})
        self.assertEqual(p.load(second,fixtures.KEY)["grant"]["order"]["previous"][0]["main_attempt"],2)
        self.assertEqual(len(self.reruns()),1);self.assertEqual(self.merge_count(),1)
        self.assertEqual(len(self.calls),2);self.assertNotIn(8,self.gh.pulls)

    def test_rerun_lost_reply_and_restart_never_replay_write(self):
        self.to_main_wait();self.gh.main_ci=True;self.gh.main_failed=True
        self.gh.main_setup_only=True;self.gh.lost_rerun=True;self.gh.rerun_unobserved=True
        self.assertTrue(self.tick());self.assertEqual(len(self.reruns()),1)
        with jotasks.db() as c:
            c.execute("UPDATE jobs SET status='running' WHERE id=?",(self.row()["id"],))
            p.recover(c,fixtures.AT)
        self.assertEqual(self.row()["status"],"queued")
        self.assertTrue(self.tick());self.assertEqual(len(self.reruns()),1)
        self.clock+=1801
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(self.row()["last_outcome"],"PROJECT_MAIN_CI_RERUN_UNCONFIRMED")
        self.assertNotIn(8,self.gh.pulls);self.assertEqual(len(self.reruns()),1)

    def test_second_setup_failure_is_not_retried(self):
        self.to_main_wait();self.gh.main_ci=True;self.gh.main_failed=True;self.gh.main_setup_only=True
        self.assertTrue(self.tick())
        self.gh.main_pending=False
        self.assertTrue(self.tick());self.assertEqual(self.state()["phase"],"rollback_ready")
        self.assertTrue(self.tick());self.assertEqual(self.row()["status"],"failed")
        self.assertEqual(len(self.reruns()),1);self.assertIn(8,self.gh.pulls)

    def test_setup_failure_with_later_failed_step_is_not_retried(self):
        self.to_main_wait();self.gh.main_ci=True;self.gh.main_failed=True
        self.gh.main_setup_only=True;self.gh.extra_failed_step=True
        self.assertTrue(self.tick());self.assertEqual(self.state()["phase"],"rollback_ready")
        self.assertEqual(self.reruns(),[])

    def test_historical_main_recovery_requires_closed_exact_revert_and_success(self):
        self.prepare_order();self.gh.main_failed=True;self.gh.main_setup_only=True
        # Simulate the old owner, which created a revert draft on any failure.
        with patch.object(integration,"main_setup_failure",return_value=False):
            self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_MAIN_CI_FAILED_ROLLBACK_READY")
        old=self.state();self.gh.prior_setup_failure=True;self.gh.main_attempt=2
        self.gh.main_failed=False
        def resume():
            return p.resume_confirmed_main_ci(jotasks.db,self.fixture.cfg,self.row()["id"],
                key=fixtures.KEY,at=fixtures.AT,github=self.remote)
        with self.assertRaisesRegex(ValueError,"PROJECT_ROLLBACK_UNCERTAIN"):resume()
        self.gh.pulls[8]["state"]="closed"
        self.assertEqual(resume(),{"run":22,"attempt":2,"passed":True})
        self.assertEqual(self.state()["grant"],old["grant"])
        self.assertEqual(self.state()["rollback_delivery"],old["rollback_delivery"])
        self.assertEqual(self.state()["main_ci_recovery"]["previous_proof"],old["main_proof"])
        with self.assertRaisesRegex(ValueError,"PROJECT_MAIN_CI_RECOVERY"):resume()
        self.assertTrue(self.tick())
        self.assertEqual([r["status"] for r in self.fixture.rows()],["done","queued"])
        self.assertEqual(len(self.reruns()),0);self.assertEqual(len(self.calls),2);self.assertEqual(self.merge_count(),1)

    def test_confirmed_main_failure_prepares_exact_inverse_draft(self):
        self.to_main_wait();self.gh.main_ci=True;self.gh.main_failed=True
        self.assertTrue(self.tick())
        self.assertEqual(self.state()["phase"],"rollback_ready")
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"PROJECT_MAIN_CI_FAILED_ROLLBACK_READY",self.row()["last_outcome"])
        rollback=self.state()["rollback_delivery"]
        self.assertEqual(rollback["pr"],8)
        self.assertEqual(self.gh.commits[REVERT]["tree"]["sha"],self.gh.root)
        self.assertEqual(self.gh.commits[REVERT]["parents"],[{"sha":MERGE}])
        self.assertTrue(self.gh.pulls[8]["draft"])
        self.assertEqual(self.gh.main,MERGE);self.assertEqual(self.merge_count(),1)

    def test_main_changes_after_merge_never_reverts_foreign_commit(self):
        self.to_main_wait();self.gh.main="f"*40
        self.gh.main_ci=True;self.gh.main_failed=True
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"failed")
        self.assertNotIn(8,self.gh.pulls);self.assertEqual(self.merge_count(),1)


if __name__=="__main__":unittest.main()
