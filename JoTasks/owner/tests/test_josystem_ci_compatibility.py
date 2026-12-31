"""Jo-System software proposal verification with a separate firmware build."""
import base64
import copy
import unittest
from unittest.mock import patch

import antigravity_project as p
from ops.runner import native_runner as runner
from ops.runner import native_systemd as profile
from test_project_integration import FakeGitHub, BASE, HEAD, NONCE


class MultiWorkflow(FakeGitHub):
    def __init__(self):
        super().__init__("jo-system")
        self.primary=b"reviewed offline CI"
        self.alternative=b"reviewed expanded desktop CI"
        self.firmware=b"reviewed path-filtered firmware CI"
        self.actual=self.primary
        self.firmware_actual=self.firmware
        self.policy["workflow_blob"]=runner.git_hash("blob",self.primary)
        self.policy["workflow_alternatives"]=(runner.git_hash("blob",self.alternative),)
        _,path,_=self.policy["conditional_workflows"][0]
        self.policy["conditional_workflows"]=((473177775,path,runner.git_hash("blob",self.firmware)),)
        self.extra_workflows=[]
        self.disable_firmware=False
        self.bad_blob=False
        self.missing_desktop=False

    def _api(self,repo,path,payload=None,absent=False,method=None):
        if path=="actions/workflows?per_page=100":
            rows=[{"id":self.policy["workflow_id"],"path":self.policy["workflow"],"state":"active"},
                  {"id":473177775,"path":self.policy["conditional_workflows"][0][1],
                   "state":"disabled_manually" if self.disable_firmware else "active"}]+self.extra_workflows
            return {"total_count":len(rows),"workflows":rows}
        if path.startswith("contents/"):
            raw=self.actual if path.startswith("contents/"+self.policy["workflow"]+"?") else self.firmware_actual
            return {"sha":runner.git_hash("blob",raw),
                    "content":base64.b64encode(b"tampered bytes" if self.bad_blob else raw).decode()}
        result=super()._api(repo,path,payload,absent,method)
        if self.missing_desktop and "/jobs?" in path:
            result["jobs"]=[j for j in result["jobs"] if j["name"]=="offline-checks"]
            result["total_count"]=len(result["jobs"])
        return result


class JoSystemCI(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(profile.PROJECTS,{"jo-system":copy.deepcopy(profile.PROJECTS["jo-system"])}))
        self.gh=MultiWorkflow()
        self.remote=p.GitHub("jo-system",self.gh)

    def test_exact_reviewed_workflows_and_both_offline_variants(self):
        self.assertEqual(self.remote.verify(),BASE)
        self.gh.actual=self.gh.alternative
        self.assertEqual(self.remote.verify(),BASE)
        self.assertEqual(self.gh.writes,[])

    def test_unreviewed_primary_or_firmware_rejected(self):
        self.gh.actual=b"unreviewed"
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_CHANGED"):self.remote.verify()
        self.gh.actual=self.gh.primary
        self.gh.firmware_actual=b"unreviewed"
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_CHANGED"):self.remote.verify()

    def test_extra_missing_duplicate_or_tampered_workflow_rejected(self):
        self.gh.disable_firmware=True
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_CHANGED"):self.remote.verify()
        self.gh.disable_firmware=False
        self.gh.extra_workflows=[{"id":123,"path":".github/workflows/unknown.yml","state":"active"}]
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_CHANGED"):self.remote.verify()
        self.gh.extra_workflows=[{"id":473177775,"path":self.gh.policy["conditional_workflows"][0][1],"state":"active"}]
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_CHANGED"):self.remote.verify()
        self.gh.extra_workflows=[];self.gh.bad_blob=True
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_CHANGED"):self.remote.verify()

    def test_firmware_scope_not_available_for_software_proposals(self):
        for path in ("JoLight/firmware/calcam/tools/bench_test.py","JoLight/firmware/calcam/new.md",
                     ".github/workflows/calcam-firmware.yml"):
            self.assertFalse(profile.project_path("jo-system",path))
        self.assertTrue(profile.project_path("jo-system","JoLight/engine.py"))
        self.assertTrue(profile.project_path("jo-system","tests/test_jolight_desktop_ui.py"))

    def test_requires_both_exact_jobs_no_firmware_or_foreign_success(self):
        self.gh.refs[self.gh.branch]=HEAD
        self.gh.commits[HEAD]={"sha":HEAD,"tree":{"sha":self.gh.root},"parents":[{"sha":BASE}]}
        repo=self.gh.policy["repository"]
        self.gh.pulls[7]={"number":7,"state":"open","draft":True,
            "head":{"sha":HEAD,"ref":self.gh.branch,"repo":{"full_name":repo}},
            "base":{"sha":BASE,"ref":"main","repo":{"full_name":repo}}}
        state={"base":BASE,"grant":{"nonce":NONCE,"action":"public-source-draft-and-hosted-ci-no-merge"},
               "delivery":{"head":HEAD,"branch":self.gh.branch,"pr":7,"tree":self.gh.root}}
        self.gh.pre_ci=True
        self.assertTrue(self.remote.ci(state)["passed"])
        self.gh.missing_desktop=True
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_UNCERTAIN"):self.remote.ci(state)
        self.gh.missing_desktop=False;self.gh.foreign_job=True
        with self.assertRaisesRegex(ValueError,"PROJECT_CI_UNCERTAIN"):self.remote.ci(state)
        self.assertEqual(self.gh.writes,[])
