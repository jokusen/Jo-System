"""Cross-project review fixtures; no native connector, hardware or job writes."""
import copy
import unittest
import software_change_contract as c


class JoDataScopeReviewTests(unittest.TestCase):
    def setUp(self):
        p = c.JODATA_REVIEW
        self.proposal = dict(repository=p["repository"], repository_id=p["repository_id"],
            base_sha=p["base_sha"], intent="test_only", paths=[p["test_file"]],
            test_profile=p["profile"])
        branch = dict(name=p["branch"], commit={"sha":p["base_sha"]})
        entries = [{"path":path,"type":"blob","mode":"100644","sha":sha,"size":size}
                   for path,(sha,size) in c._JODATA_REVIEW_FILES.items()]
        entries += [{"path":"fixture/"+str(i)} for i in range(155-len(entries))]
        self.evidence = {
            "repository":dict(full_name=p["repository"],id=p["repository_id"],
                owner={"id":p["owner_id"]},default_branch=p["branch"],archived=False,
                disabled=False,private=False),
            "branch_before":copy.deepcopy(branch), "branch_after":copy.deepcopy(branch),
            "commit":{"sha":p["base_sha"],"commit":{"tree":{"sha":p["tree_sha"]}}},
            "tree":{"sha":p["tree_sha"],"truncated":False,"tree":entries},
            "ci":{"id":123,"repository":{"id":p["repository_id"]},
                "head_repository":{"id":p["repository_id"]},"head_sha":p["base_sha"],
                "head_branch":p["branch"],"workflow_id":p["workflow_id"],
                "path":p["workflow"],"event":"push","status":"completed",
                "conclusion":"success","run_attempt":1},
            "jobs":[]
        }
        for name,steps in [
            ("portable-core",["Checkout exact revision","Standard-library tests"]),
            ("portable-application",["Checkout exact revision",
             "Install distribution test dependencies","Run isolated application tests"])]:
            self.evidence["jobs"].append(dict(name=name,run_id=123,run_attempt=1,
                head_sha=p["base_sha"],status="completed",conclusion="success",
                runner_group_name="GitHub Actions",labels=["ubuntu-24.04"],
                steps=[dict(name=s,status="completed",conclusion="success") for s in steps]))

    def review(self, proposal=None, **changes):
        return c.review_project_test_scope(self.proposal if proposal is None else proposal,
            **(self.evidence | changes))

    def test_exact_review_has_no_authority(self):
        before=copy.deepcopy(self.evidence)
        r=self.review()
        self.assertEqual(r,self.review())
        self.assertEqual(self.evidence,before)
        self.assertEqual(r["decision"],"PROJECT_SCOPE_REVIEWED_NO_AUTHORITY")
        self.assertEqual(r["baseline_test_count"],6)
        self.assertEqual(r["native_isolation"],"NOT_VERIFIED")
        self.assertEqual(r["owner_registration"],"NOT_SUPPORTED_FOR_PROJECT")
        for field in ("execution_authorized","retry_authorized","deletion_authority"):
            self.assertIs(r[field],False)
        self.assertEqual(r["provider_dispatch"],"NONE")
        self.assertEqual(r["pins"]["repository_id"],990000000010)

    def test_scope_and_repository_never_inferred(self):
        for changes,code in [
            ({"repository":"jo-reference-owner/JoTasks"},"REPOSITORY_NOT_ALLOWED"),
            ({"repository_id":990000000006},"REPOSITORY_NOT_ALLOWED"),
            ({"base_sha":"f"*40},"PROJECT_SOURCE_REVIEW_REQUIRED"),
            ({"paths":["jodata/duplicate_pages.py"]},"PROJECT_SCOPE_NOT_ALLOWED"),
            ({"paths":["tests/test_execution.py"]},"PROJECT_SCOPE_NOT_ALLOWED"),
            ({"paths":self.proposal["paths"]*2},"PROJECT_SCOPE_NOT_ALLOWED"),
            ({"intent":"documentation_only"},"PROJECT_SCOPE_NOT_ALLOWED"),
            ({"test_profile":"jotasks-stdlib-simulated"},"PROJECT_SCOPE_NOT_ALLOWED"),
            ({"execution_authorized":True},"SCHEMA_INVALID")]:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(c.ContractRejected,code):
                    self.review(self.proposal|changes)

    def test_repository_identity_and_visibility(self):
        repo=self.evidence["repository"]
        for change in ({"id":990000000006},{"owner":{"id":1}},{"private":True},
                       {"archived":True},{"disabled":True},{"default_branch":"other"}):
            with self.subTest(change=change):
                with self.assertRaisesRegex(c.ContractRejected,"PROJECT_REPOSITORY_UNVERIFIED"):
                    self.review(repository=repo|change)

    def test_branch_drift_and_foreign_commit(self):
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_BASE_CHANGED"):
            self.review(branch_after={"name":"main","commit":{"sha":"f"*40}})
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_COMMIT_UNVERIFIED"):
            self.review(commit=self.evidence["commit"]|{"sha":"f"*40})

    def test_incomplete_or_duplicate_tree(self):
        t=self.evidence["tree"]
        for change in ({"truncated":True},{"tree":t["tree"][:-1]},
                       {"tree":t["tree"][:-1]+t["tree"][:1]},{"sha":"f"*40}):
            with self.assertRaisesRegex(c.ContractRejected,"PROJECT_TREE_UNVERIFIED"):
                self.review(tree=t|change)

    def test_pinned_workflow_and_file_modes(self):
        for index in range(5):
            for change in ({"sha":"f"*40},{"mode":"120000"},{"size":0}):
                t=copy.deepcopy(self.evidence["tree"])
                t["tree"][index].update(change)
                with self.assertRaisesRegex(c.ContractRejected,"PROJECT_REVIEWED_FILE_CHANGED"):
                    self.review(tree=t)

    def test_wrong_ci_identity_pending_or_failed(self):
        ci=self.evidence["ci"]
        for change in ({"repository":{"id":990000000006}},{"head_repository":{"id":1}},
                       {"head_sha":"f"*40},{"workflow_id":1},{"event":"pull_request"},
                       {"path":".github/workflows/other.yml"},{"status":"queued"},
                       {"conclusion":"failure"},{"run_attempt":False}):
            with self.assertRaisesRegex(c.ContractRejected,"PROJECT_BASELINE_CI_UNVERIFIED"):
                self.review(ci=ci|change)

    def test_cross_run_and_attempt_mixing(self):
        for change in ({"run_id":124},{"run_attempt":2},{"head_sha":"f"*40},
                       {"name":"portable-application"},{"conclusion":"cancelled"},
                       {"labels":["self-hosted"]},{"runner_group_name":"production"},{"run_attempt":True}):
            jobs=copy.deepcopy(self.evidence["jobs"])
            jobs[0].update(change)
            with self.assertRaisesRegex(c.ContractRejected,"PROJECT_BASELINE_JOBS_UNVERIFIED"):
                self.review(jobs=jobs)

    def test_missing_and_failed_required_step(self):
        for step in (None,{"name":"Standard-library tests","status":"completed","conclusion":"skipped"}):
            jobs=copy.deepcopy(self.evidence["jobs"])
            if step is None:jobs[0]["steps"].pop()
            else:jobs[0]["steps"][-1]=step
            with self.assertRaisesRegex(c.ContractRejected,"PROJECT_BASELINE_STEPS_UNVERIFIED"):
                self.review(jobs=jobs)

    def test_malformed_evidence_is_safe_rejection(self):
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_EVIDENCE_INVALID"):
            self.review(repository={})


if __name__=="__main__":
    unittest.main()
