"""Repository-aware draft identity: fixtures only, no owner or provider writes."""
import copy
import unittest
import project_work_binding as b
import software_change_contract as c
import jocontrol_work_pilot as old
import test_jodata_scope_review as fixtures


class ProjectWorkBindingTests(unittest.TestCase):
    def setUp(self):
        f = fixtures.JoDataScopeReviewTests("test_exact_review_has_no_authority")
        f.setUp()
        self.proposal, self.evidence = f.proposal, f.evidence
        p = c.JODATA_REVIEW
        self.repo = {"id":p["repository_id"],"full_name":p["repository"]}
        owner = {"id":p["owner_id"],"login":"jo-reference-owner"}
        self.issue = {"number":186,"state":"open","user":owner,
            "repository_url":"https://api.github.com/repos/"+p["repository"],
            "body":b.PROPOSAL_MARKER+b.canonical(self.proposal).decode("ascii")}
        self.pull = {"number":187,"state":"open","draft":True,"user":owner,
            "head":{"repo":self.repo,"ref":"pilot/project-work-issue-186","sha":"d"*40},
            "base":{"repo":self.repo,"ref":p["branch"],"sha":p["base_sha"]}}
        self.commit = {"sha":"d"*40,"parents":[{"sha":p["base_sha"]}],
            "commit":{"tree":{"sha":"e"*40}},
            "files":[{"filename":"docs/work-pilot/issue-186.md","status":"added",
                      "additions":1,"deletions":0,"patch":"@@ -0,0 +1 @@\n+inert marker"}]}

    def binding(self, **kw):
        return b.review_binding(self.proposal, **({
            "project_evidence":self.evidence,"issue":self.issue,
            "pull":self.pull,"work_commit":self.commit}|kw))

    def test_namespace_legacy_stable_and_repository_separated(self):
        x=b.request_identity(990000000006,186)
        y=b.request_identity(990000000010,186)
        self.assertEqual(x["request_id"],old.issue_request_id(186))
        self.assertEqual(x["source_ref"],"manual-work:"+old.issue_request_id(186))
        self.assertNotEqual(x["request_id"],y["request_id"])
        self.assertFalse(y["source_ref"].startswith("manual-work:"))
        for repo,issue in [(0,186),(990000000010,True),(990000000010,0)]:
            with self.assertRaises(c.ContractRejected):b.request_identity(repo,issue)

    def test_scope_and_capsule_ci_pins_are_non_authorizing(self):
        r=self.binding()
        self.assertEqual(r,self.binding())
        self.assertEqual(r["capsule_expectation"]["head"],self.pull["head"]["sha"])
        self.assertEqual(r["capsule_expectation"]["expected_tests"],6)
        self.assertEqual(r["ci_expectation"]["repository_id"],990000000010)
        self.assertEqual(r["ci_expectation"]["work_pr"],187)
        self.assertEqual(r["owner_registration"],"NOT_SUPPORTED_FOR_PROJECT")
        self.assertFalse(r["execution_authorized"])
        self.assertFalse(r["retry_authorized"])
        self.assertEqual(r["provider_dispatch"],"NONE")

    def test_issue_identity_and_proposal_body_exact(self):
        for change in ({"repository_url":"https://api.github.com/repos/jo-reference-owner/JoTasks"},
                       {"body":self.issue["body"]+"\n"},{"state":"closed"},
                       {"pull_request":{}},{"user":{"id":1,"login":"jo-reference-owner"}}):
            with self.subTest(change=change):
                with self.assertRaises(c.ContractRejected):
                    self.binding(issue=self.issue|change)

    def test_same_pr_number_foreign_repository_is_rejected(self):
        for side in ("head","base"):
            p=copy.deepcopy(self.pull)
            p[side]["repo"]={"id":990000000006,"full_name":"jo-reference-owner/JoTasks"}
            with self.assertRaisesRegex(c.ContractRejected,"PROJECT_WORK_PR_UNVERIFIED"):
                self.binding(pull=p)

    def test_base_head_and_inert_marker_exact(self):
        p=copy.deepcopy(self.pull);p["base"]["sha"]="a"*40
        with self.assertRaises(c.ContractRejected):self.binding(pull=p)
        for change in ({"filename":"tests/test_duplicate_pages.py"},
                       {"deletions":1},{"status":"modified"},{"patch":""}):
            f=copy.deepcopy(self.commit);f["files"][0].update(change)
            with self.assertRaises(c.ContractRejected):self.binding(work_commit=f)

    def run_fixture(self):
        r=self.binding();head="f"*40
        run={"id":12,"run_attempt":1,"repository":self.repo,"head_repository":self.repo,
            "workflow_id":r["ci_expectation"]["workflow_id"],
            "path":r["ci_expectation"]["path"],"event":"pull_request",
            "head_sha":head,"head_branch":r["work_branch"],
            "pull_requests":[{"number":r["work_pr"],
                "head":{"sha":head,"ref":r["work_branch"],"repo":self.repo},
                "base":{"sha":r["base_sha"],"ref":r["target_branch"],"repo":self.repo}}]}
        return r,head,run

    def test_ci_identity_not_completion(self):
        r,head,run=self.run_fixture()
        proof=b.review_ci_identity(r,original=self.binding(),delivered_head=head,run=run)
        self.assertFalse(proof["completion_authorized"])
        self.assertFalse(proof["execution_authorized"])
        self.assertEqual(proof["decision"],"PROJECT_CI_IDENTITY_ONLY")

    def test_foreign_ci_same_pr_and_head_refused(self):
        r,head,run=self.run_fixture()
        for change in ({"repository":{"id":990000000006,"full_name":"jo-reference-owner/JoTasks"}},
                       {"workflow_id":1},{"head_sha":"a"*40},{"event":"push"},
                       {"pull_requests":[]},{"head_branch":"other"}):
            with self.assertRaises(c.ContractRejected):
                b.review_ci_identity(r,original=self.binding(),delivered_head=head,run=run|change)
        p=copy.deepcopy(run);p["pull_requests"][0]["base"]["repo"]={"id":990000000006}
        with self.assertRaises(c.ContractRejected):
            b.review_ci_identity(r,original=self.binding(),delivered_head=head,run=p)

    def test_changed_stored_binding_or_old_head_refused(self):
        r,head,run=self.run_fixture()
        for change in ({"scope_sha256":"a"*64},{"execution_authorized":True},
                       {"work_pr":188},{"allowed_test_file":"tests/test_execution.py"}):
            with self.assertRaises(c.ContractRejected):
                b.review_ci_identity(r|change,original=self.binding(),delivered_head=head,run=run)
        with self.assertRaises(c.ContractRejected):
            b.review_ci_identity(r,original=self.binding(),delivered_head=r["expected_head_sha"],run=run)


if __name__=="__main__":
    unittest.main()
