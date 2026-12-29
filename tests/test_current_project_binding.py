"""Existing cross-project review and CI identity checks with synthetic GET fixtures."""
import copy
import unittest

from JoControl import software_change_contract as legacy
from JoTasks import work_source_preflight as capsule
try:
    from JoTasks import project_scope_review as review, project_work_binding as binding
except ImportError:
    review=binding=None


def fixture():
    # Build real Git blob/tree hashes from entirely synthetic file contents.
    files={".github/workflows/ci.yml":b"synthetic workflow",
           "tests/test_example.py":b"synthetic test",
           "README.md":b"synthetic readme"}
    entries=[{"path":p,"type":"blob","mode":"100644","sha":capsule.git_hash("blob",raw),"size":len(raw)}
             for p,raw in sorted(files.items())]
    roots=[{"path":x["path"],"mode":x["mode"],"blob":x["sha"]} for x in entries]
    tree=capsule.tree_hash(roots)
    dirs=sorted({"/".join(p.split("/")[:i]) for p in files for i in range(1,len(p.split("/")))})
    for path in dirs:
        rel=[dict(x,path=x["path"][len(path)+1:]) for x in roots if x["path"].startswith(path+"/")]
        entries.append({"path":path,"type":"tree","mode":"040000","sha":capsule.tree_hash(rel)})
    pins={"repository":"example/project","repository_id":42,"owner_id":7,"owner_login":"example",
          "branch":"main","base_sha":"a"*40,"tree_sha":tree,"workflow_id":99,
          "workflow":".github/workflows/ci.yml","test_file":"tests/test_example.py",
          "profile":"synthetic-stdlib-review-v1","tree_entries":len(entries),"baseline_test_count":6,
          "reviewed_files":{x["path"]:{"git_blob":x["sha"],"size":x["size"]}
                            for x in entries if x["type"]=="blob"},
          "jobs":{"portable-core":{"runner_group":"GitHub Actions","labels":["ubuntu-24.04"],
                                  "steps":["Checkout exact revision","Standard-library tests"]},
                  "portable-application":{"runner_group":"GitHub Actions","labels":["ubuntu-24.04"],
                                  "steps":["Checkout exact revision","Run isolated application tests"]}}}
    proposal={"repository":pins["repository"],"repository_id":42,"base_sha":pins["base_sha"],
              "intent":"test_only","paths":[pins["test_file"]],"test_profile":pins["profile"]}
    branch={"name":"main","commit":{"sha":pins["base_sha"]}}
    evidence={
        "repository":{"full_name":pins["repository"],"id":42,"owner":{"id":7,"login":"example"},
                      "default_branch":"main","archived":False,"disabled":False,"private":False},
        "branch_before":copy.deepcopy(branch),"branch_after":copy.deepcopy(branch),
        "commit":{"sha":pins["base_sha"],"commit":{"tree":{"sha":tree}}},
        "tree":{"sha":tree,"truncated":False,"tree":entries},
        "ci":{"id":100,"repository":{"id":42},"head_repository":{"id":42},
              "head_sha":pins["base_sha"],"head_branch":"main","workflow_id":99,
              "path":pins["workflow"],"event":"push","status":"completed","conclusion":"success","run_attempt":1},
        "jobs":[{"name":name,"run_id":100,"run_attempt":1,"head_sha":pins["base_sha"],
                 "status":"completed","conclusion":"success","runner_group_name":job["runner_group"],
                 "labels":job["labels"],"steps":[{"name":s,"status":"completed","conclusion":"success"}
                                                  for s in job["steps"]]}
                for name,job in pins["jobs"].items()]}
    return pins,proposal,evidence


class ProjectReviewTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(review,"public project scope component missing")
        self.pins,self.proposal,self.evidence=fixture()

    def check(self,proposal=None,**changes):
        return review.review_project_test_scope(self.proposal if proposal is None else proposal,
                                                 pins=self.pins,**(self.evidence|changes))

    def test_exact_review_no_authority(self):
        before=copy.deepcopy((self.pins,self.evidence,self.proposal))
        result=self.check()
        self.assertEqual(result,self.check())
        self.assertEqual((self.pins,self.evidence,self.proposal),before)
        self.assertEqual(result["baseline_test_count"],6)
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["retry_authorized"])
        self.assertFalse(result["deletion_authority"])
        self.assertEqual(result["native_isolation"],"NOT_VERIFIED")
        self.assertEqual(result["owner_registration"],"NOT_SUPPORTED_FOR_PROJECT")

    def test_foreign_proposal_and_unreviewed_paths_refused(self):
        for changes in ({"repository":"other/project"},{"repository_id":43},{"base_sha":"f"*40},
                        {"paths":["tests/test_other.py"]},{"intent":"documentation_only"},
                        {"test_profile":"other"},{"execution_authorized":True}):
            with self.subTest(changes=changes),self.assertRaises(legacy.ContractRejected):
                self.check(self.proposal|changes)

    def test_repository_identity_and_visibility(self):
        for changes in ({"id":43},{"owner":{"id":8}},{"private":True},
                        {"archived":True},{"disabled":True},{"default_branch":"other"}):
            with self.subTest(changes=changes),self.assertRaises(legacy.ContractRejected):
                self.check(repository=self.evidence["repository"]|changes)

    def test_branch_drift_and_foreign_commit(self):
        with self.assertRaises(legacy.ContractRejected):
            self.check(branch_after={"name":"main","commit":{"sha":"f"*40}})
        with self.assertRaises(legacy.ContractRejected):
            self.check(commit=self.evidence["commit"]|{"sha":"f"*40})

    def test_incomplete_duplicate_or_forged_tree(self):
        source=self.evidence["tree"]
        for change in ({"truncated":True},{"tree":source["tree"][:-1]},
                       {"tree":source["tree"][:-1]+source["tree"][:1]},{"sha":"f"*40}):
            with self.assertRaises(legacy.ContractRejected):
                self.check(tree=source|change)
        entries=copy.deepcopy(source["tree"])
        next(x for x in entries if x["type"]=="tree")["sha"]="f"*40
        with self.assertRaises(legacy.ContractRejected):
            self.check(tree=source|{"tree":entries})

    def test_pinned_file_modes_and_hash(self):
        for change in ({"sha":"f"*40},{"mode":"120000"},{"size":0}):
            t=copy.deepcopy(self.evidence["tree"])
            t["tree"][0].update(change)
            with self.assertRaises(legacy.ContractRejected):
                self.check(tree=t)

    def test_wrong_ci_identity_pending_failed_or_foreign_attempt(self):
        ci=self.evidence["ci"]
        for change in ({"repository":{"id":43}},{"head_repository":{"id":8}},
                       {"head_sha":"f"*40},{"workflow_id":1},{"event":"pull_request"},
                       {"path":".github/workflows/other.yml"},{"status":"queued"},
                       {"conclusion":"failure"},{"run_attempt":True}):
            with self.assertRaises(legacy.ContractRejected):
                self.check(ci=ci|change)
        for change in ({"run_id":101},{"run_attempt":2},{"head_sha":"f"*40},
                       {"name":"portable-application"},{"conclusion":"cancelled"},
                       {"labels":["self-hosted"]},{"runner_group_name":"production"}):
            jobs=copy.deepcopy(self.evidence["jobs"]);jobs[0].update(change)
            with self.assertRaises(legacy.ContractRejected):
                self.check(jobs=jobs)

    def test_required_step_missing_duplicated_or_skipped_refused(self):
        for action in ("missing","duplicate","skip"):
            jobs=copy.deepcopy(self.evidence["jobs"])
            if action=="missing": jobs[0]["steps"].pop()
            elif action=="duplicate": jobs[0]["steps"].append(jobs[0]["steps"][1])
            else: jobs[0]["steps"][1]["conclusion"]="skipped"
            with self.assertRaises(legacy.ContractRejected):
                self.check(jobs=jobs)


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(binding,"public project binding component missing")
        self.pins,self.proposal,self.evidence=fixture()
        p=self.pins
        self.repo={"id":42,"full_name":p["repository"]}
        owner={"id":7,"login":"example"}
        self.issue={"number":6,"state":"open","user":owner,
                    "repository_url":"https://api.github.com/repos/"+p["repository"],
                    "body":binding.PROPOSAL_MARKER+binding.canonical(self.proposal).decode("ascii")}
        self.pull={"number":7,"state":"open","draft":True,"user":owner,
                   "head":{"repo":self.repo,"ref":"pilot/project-work-issue-6","sha":"d"*40},
                   "base":{"repo":self.repo,"ref":"main","sha":p["base_sha"]}}
        self.commit={"sha":"d"*40,"parents":[{"sha":p["base_sha"]}],
                     "commit":{"tree":{"sha":"e"*40}},
                     "files":[{"filename":"docs/work-pilot/issue-6.md","status":"added",
                               "additions":1,"deletions":0,"patch":"@@ -0,0 +1 @@\n+inert marker"}]}

    def bind(self,**changes):
        return binding.review_binding(self.proposal,pins=self.pins,project_evidence=self.evidence,
                **({"issue":self.issue,"pull":self.pull,"work_commit":self.commit,
                    "work_files_complete":True}|changes))

    def test_binding_deterministic_and_non_authorizing(self):
        result=self.bind()
        self.assertEqual(result,self.bind())
        self.assertEqual(result["capsule_expectation"]["head"],self.pull["head"]["sha"])
        self.assertEqual(result["capsule_expectation"]["expected_tests"],6)
        self.assertEqual(result["ci_expectation"]["repository_id"],42)
        self.assertEqual(result["owner_registration"],"NOT_SUPPORTED_FOR_PROJECT")
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["retry_authorized"])

    def test_minimal_initial_evidence_recreates_same_binding(self):
        issue=copy.deepcopy(self.issue);issue["user"]["email"]="private-contact"
        issue["comments_url"]="private-comment-link"
        evidence=copy.deepcopy(self.evidence);evidence["repository"]["private_metadata"]="private-details"
        stored=binding.initial_evidence(self.proposal,pins=self.pins,project_evidence=evidence,
                issue=issue,pull=self.pull,work_commit=self.commit,work_files_complete=True)
        self.assertNotIn("private-contact",str(stored))
        self.assertNotIn("private-comment-link",str(stored))
        self.assertNotIn("private-details",str(stored))
        self.assertEqual(binding.review_binding(pins=self.pins,**stored),self.bind())

    def test_v2_namespace_repo_separated(self):
        a=binding.request_identity(42,6)
        b=binding.request_identity(43,6)
        self.assertNotEqual(a["request_id"],b["request_id"])
        self.assertTrue(a["source_ref"].startswith("manual-work-v2:42:"))
        for args in ((True,6),(0,6),(42,True),(42,0)):
            with self.assertRaises(legacy.ContractRejected):
                binding.request_identity(*args)

    def test_wrong_issue_identity_and_proposal_body_exact(self):
        for change in ({"repository_url":"https://api.github.com/repos/other/project"},
                       {"body":self.issue["body"]+"\n"},{"state":"closed"},{"pull_request":{}},
                       {"user":{"id":8,"login":"example"}}):
            with self.assertRaises(legacy.ContractRejected):
                self.bind(issue=self.issue|change)

    def test_foreign_pr_or_base_and_inert_marker_refused(self):
        for side in ("head","base"):
            p=copy.deepcopy(self.pull);p[side]["repo"]={"id":43,"full_name":"other/project"}
            with self.assertRaises(legacy.ContractRejected):
                self.bind(pull=p)
        for change in ({"filename":"tests/test_example.py"},{"status":"modified"},
                       {"deletions":1},{"patch":""}):
            c=copy.deepcopy(self.commit);c["files"][0].update(change)
            with self.assertRaises(legacy.ContractRejected):
                self.bind(work_commit=c)
        with self.assertRaises(legacy.ContractRejected):
            self.bind(work_files_complete=False)

    def ci(self):
        r=self.bind(); head="f"*40
        run={"id":200,"run_attempt":1,"repository":self.repo,"head_repository":self.repo,
             "workflow_id":99,"path":self.pins["workflow"],"event":"pull_request",
             "head_sha":head,"head_branch":r["work_branch"],"pull_requests":[{"number":7,
                 "head":{"sha":head,"ref":r["work_branch"],"repo":self.repo},
                 "base":{"sha":r["base_sha"],"ref":"main","repo":self.repo}}]}
        return r,head,run

    def test_exact_ci_identity_is_not_completion(self):
        r,head,run=self.ci()
        result=binding.review_ci_identity(r,original=self.bind(),delivered_head=head,run=run)
        self.assertEqual(result["decision"],"PROJECT_CI_IDENTITY_ONLY")
        self.assertFalse(result["completion_authorized"])
        self.assertFalse(result["execution_authorized"])

    def test_foreign_ci_mixed_attempt_or_changed_binding_refused(self):
        r,head,run=self.ci()
        for change in ({"repository":{"id":43,"full_name":"other/project"}},
                       {"workflow_id":1},{"head_sha":"a"*40},{"event":"push"},
                       {"pull_requests":[]},{"head_branch":"other"},{"run_attempt":True}):
            with self.assertRaises(legacy.ContractRejected):
                binding.review_ci_identity(r,original=self.bind(),delivered_head=head,run=run|change)
        tampered=r|{"scope_sha256":"a"*64}
        with self.assertRaises(legacy.ContractRejected):
            binding.review_ci_identity(tampered,original=tampered,delivered_head=head,run=run)

if __name__=="__main__":
    unittest.main()
