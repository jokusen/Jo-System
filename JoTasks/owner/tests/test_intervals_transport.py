"""No-network contract tests for the strictly intervals.py-only GitHub transport."""
import base64
import hashlib
import json
import unittest
from urllib.parse import unquote
from unittest.mock import patch

import ai_software
import github_delivery
import intervals_ci_contract as contract
import intervals_delivery
import intervals_functional
import intervals_transport


class FakeGitHub:
    """Only the fixed GitHub REST shapes; never executes gh or touches network."""
    def __init__(self):
        self.calls = []
        self.writes = []
        self.base_sha = contract.BASELINE_SHA
        self.repository_id = contract.REPOSITORY_ID
        self.workflow_content = contract.SAFE_WORKFLOW.encode()
        self.branch_sha = None
        self.committed_source = None
        self.pr = None
        self.ci = None
        self.ci_job_ok = True
        self.total_count_override = None

    def _api(self, repo, path, payload=None, absent=False, method=None):
        assert repo.repository == contract.REPOSITORY
        self.calls.append((path, method or ("GET" if payload is None else "POST")))
        if payload is not None:
            self.writes.append((path, payload))
        if path == "":
            return dict(id=self.repository_id, full_name=contract.REPOSITORY,
                        visibility="private", archived=False)
        if path == "git/ref/heads/main":
            return {"object":{"sha":self.base_sha}}
        if path == "git/commits/" + contract.BASELINE_SHA:
            return {"tree":{"sha":"1"*40}}
        if path == "git/trees/" + "1"*40 + "?recursive=1":
            return dict(truncated=False,tree=[
                {"path":"README.md","type":"blob","sha":"4"*40},
                {"path":".github/workflows/smoke.yml","type":"blob",
                 "sha":contract.SMOKE_WORKFLOW_BLOB},
                {"path":contract.WORKFLOW_PATH,"type":"blob",
                 "sha":contract.INTERVALS_WORKFLOW_BLOB}])
        if path == "git/blobs/" + contract.INTERVALS_WORKFLOW_BLOB:
            return dict(encoding="base64",
                        content=base64.b64encode(self.workflow_content).decode())
        if path.startswith("git/ref/heads/"):
            if payload is not None:
                assert method == "PATCH" and payload["force"] is False
                if self.branch_sha != contract.BASELINE_SHA:
                    raise AssertionError("stale branch")
                self.branch_sha = payload["sha"]
                return {"object":{"sha":self.branch_sha}}
            if self.branch_sha is None:
                assert absent
                return None
            return {"object":{"sha":self.branch_sha}}
        if path == "git/refs":
            assert self.branch_sha is None
            assert payload["sha"] == contract.BASELINE_SHA
            self.branch_sha = contract.BASELINE_SHA
            return {"ref":payload["ref"]}
        if path == "git/blobs" and payload is not None:
            assert payload["encoding"] == "utf-8"
            self.committed_source = payload["content"]
            return {"sha":"5"*40}
        if path == "git/trees" and payload is not None:
            assert payload["tree"] == [dict(
                path="intervals.py",mode="100644",type="blob",sha="5"*40)]
            return {"sha":"6"*40}
        if path == "git/commits" and payload is not None:
            assert payload["parents"] == [contract.BASELINE_SHA]
            return {"sha":"7"*40}
        if path == "commits/" + "7"*40:
            return dict(parents=[{"sha":contract.BASELINE_SHA}],
                        commit={"message":"JoTasks intervals " + "a"*32},
                        files=[dict(filename="intervals.py",status="added")])
        if path.startswith("contents/intervals.py?ref="):
            return dict(encoding="base64",
                        content=base64.b64encode(self.committed_source.encode()).decode())
        if path.startswith("pulls?"):
            return [self.pr] if self.pr else []
        if path == "pulls" and payload is not None:
            assert payload["draft"] is True
            assert payload["maintainer_can_modify"] is False
            self.pr=dict(number=17,state="open",draft=True,
                head={"sha":self.branch_sha,"repo":{"full_name":contract.REPOSITORY}},
                base={"ref":"main","sha":contract.BASELINE_SHA},body=payload["body"])
            return self.pr
        if path.startswith("actions/runs?"):
            if self.ci is None:
                return dict(total_count=0,workflow_runs=[])
            run=dict(id=42,run_attempt=1,head_sha=self.branch_sha,
                     event="pull_request",path=contract.WORKFLOW_PATH,
                     name="JoTasks intervals static verification",status="completed",
                     conclusion=self.ci,pull_requests=[{"number":17}])
            return dict(total_count=self.total_count_override or 1,
                        workflow_runs=[run])
        if path == "actions/runs/42/attempts/1/jobs?per_page=100":
            job=dict(name="intervals-static",head_sha=self.branch_sha,
                     status="completed",conclusion="success",
                     steps=[{"name":"Verify exact head and static source only",
                             "conclusion":"success"}])
            if not self.ci_job_ok:
                job["steps"] = []
            return dict(total_count=1,jobs=[job])
        raise AssertionError("unexpected GitHub endpoint: " + path)


class IntervalsTransportTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeGitHub()
        self.transport = intervals_transport.GitHubIntervals.__new__(
            intervals_transport.GitHubIntervals)
        self.transport._client = self.remote
        self.transport._repo = intervals_transport._Repository()
        task, parent = "a"*32, "b"*40
        req=ai_software.request(task,parent)
        source="def merge_intervals(intervals):\n    return []\n"
        candidate=ai_software.candidate(json.dumps({
            "task_id":task,"parent_sha":parent,"spec_sha256":req["spec_sha256"],
            "path":"intervals.py","content":source}),req)
        candidate.update(phase="VALIDATION_REQUIRED",executor="codex_appserver_v1",
                         model_identity_verified=True,model_call_verified=True,
                         cost_cents=0,token_limit_policy="HARD_ENFORCED",
                         functional_tests="PASSED")
        candidate["functional_receipt"]=dict(
            schema="jotasks-functional-gate-v1", task_id=task,parent_sha=parent,
            source_sha256=candidate["files"][0]["sha256"],
            verifier_sha256=intervals_functional.VERIFIER_SHA256,
            functional_pass=True,cases=157)
        self.artifact=intervals_delivery._artifact(json.dumps(candidate))
        self.allowed=lambda: True

    def _advance(self):
        self.transport.write("branch",self.artifact,expected_branch=None,
                             allow_write=self.allowed)
        self.transport.write("file",self.artifact,expected_branch=contract.BASELINE_SHA,
                             allow_write=self.allowed)
        self.transport.write("pr",self.artifact,expected_branch="7"*40,
                             allow_write=self.allowed)

    def test_default_no_runtime_and_no_legacy_authority(self):
        import jotasks
        self.assertIsNone(jotasks.INTERVALS_DELIVERY_RUNTIME)
        self.assertFalse(hasattr(intervals_delivery,"GitHubCLI"))
        self.assertNotIn("github_broker",intervals_transport.__dict__)
        with self.assertRaises(TypeError):
            intervals_transport.GitHubIntervals("/usr/bin/gh")
        with self.assertRaises(ValueError):
            intervals_transport.GitHubIntervals("/bin/sh",
                                                 expected_sha256="f"*64)

    def test_fixed_pinned_existing_gh_reused(self):
        with patch.object(intervals_transport.github_delivery,"GitHubCLI") as existing:
            intervals_transport.GitHubIntervals("/usr/bin/gh",
                                                 expected_sha256="f"*64)
            existing.assert_called_once_with("/usr/bin/gh",expected_sha256="f"*64)

    def test_read_only_inventory_and_no_implicit_write(self):
        report=self.transport.observe(self.artifact)
        self.assertEqual(report["baseline"]["base_sha"],contract.BASELINE_SHA)
        self.assertIsNone(report["branch_sha"])
        self.assertEqual(self.remote.writes,[])

    def test_one_branch_one_file_one_draft_pr_only(self):
        self._advance()
        self.assertEqual([x[0] for x in self.remote.writes],[
            "git/refs","git/blobs","git/trees","git/commits",
            "git/ref/heads/"+self.artifact["branch"].replace("/","%2F"),"pulls"])
        result=self.transport.observe(self.artifact)
        self.assertTrue(result["file_verified"])
        self.assertEqual(result["pr"]["number"],17)
        self.assertIsNone(result["ci"])
        self.assertEqual(self.remote.committed_source,self.artifact["file"]["content"])

    def test_exclusive_workflow_and_ci_provenance(self):
        self._advance()
        self.remote.ci="success"
        result=self.transport.observe(self.artifact)
        self.assertEqual(result["ci"]["ci_status"],"success")
        self.assertEqual(result["ci"]["test_kind"],"static_only")
        contract.check_head(result["ci"],task_id=self.artifact["task_id"],
                            expected_head="7"*40,
                            source_sha256=self.artifact["file"]["sha256"])

    def test_ci_failure_not_reported_success(self):
        self._advance()
        self.remote.ci="failure"
        self.assertEqual(self.transport.observe(self.artifact)["ci"]["ci_status"],"failed")

    def test_unverified_job_not_accepted_as_success(self):
        self._advance()
        self.remote.ci="success"
        self.remote.ci_job_ok=False
        with self.assertRaises(ValueError):
            self.transport.observe(self.artifact)

    def test_ci_pagination_gap_not_accepted(self):
        self._advance()
        self.remote.ci="success"
        self.remote.total_count_override=101
        with self.assertRaises(ValueError):
            self.transport.observe(self.artifact)

    def test_wrong_repo_id_never_writes(self):
        self.remote.repository_id=1
        with self.assertRaises(ValueError):
            self.transport.write("branch",self.artifact,expected_branch=None,
                                 allow_write=self.allowed)
        self.assertEqual(self.remote.writes,[])

    def test_changed_baseline_never_writes(self):
        self.remote.base_sha="f"*40
        with self.assertRaises(ValueError):
            self.transport.write("branch",self.artifact,expected_branch=None,
                                 allow_write=self.allowed)
        self.assertEqual(self.remote.writes,[])

    def test_changed_workflow_content_never_writes(self):
        self.remote.workflow_content=b"unsafe"
        with self.assertRaises(ValueError):
            self.transport.write("branch",self.artifact,expected_branch=None,
                                 allow_write=self.allowed)
        self.assertEqual(self.remote.writes,[])

    def test_no_branch_or_file_replay(self):
        self.transport.write("branch",self.artifact,expected_branch=None,
                             allow_write=self.allowed)
        with self.assertRaises(ValueError):
            self.transport.write("branch",self.artifact,expected_branch=None,
                                 allow_write=self.allowed)
        self.assertEqual([p for p,_ in self.remote.writes],["git/refs"])

    def test_no_unknown_operations_or_cancelled_write(self):
        with self.assertRaises(ValueError):
            self.transport.write("merge",self.artifact,expected_branch=None,
                                 allow_write=self.allowed)
        with self.assertRaises(ValueError):
            self.transport.write("branch",self.artifact,expected_branch=None,
                                 allow_write=lambda:False)
        self.assertEqual(self.remote.writes,[])

    def test_guard_rechecked_before_each_mutation(self):
        n=[0]
        def guard():
            n[0]+=1
            return n[0]<2
        with self.assertRaises(ValueError):
            self.transport.write("branch",self.artifact,expected_branch=None,
                                 allow_write=guard)
        self.assertEqual(self.remote.writes,[])
        # Direct independent operation is denied and never calls GitHub on a false guard.
        with self.assertRaises(ValueError):
            self.transport._mutate("git/refs",{},lambda:False)

    def test_stale_head_before_commit_ref_update_never_force_pushes(self):
        self.transport.write("branch",self.artifact,expected_branch=None,
                             allow_write=self.allowed)
        self.remote.branch_sha="7"*40
        self.remote.committed_source=self.artifact["file"]["content"]
        with self.assertRaises(ValueError):
            self.transport.write("file",self.artifact,
                                 expected_branch=contract.BASELINE_SHA,
                                 allow_write=self.allowed)
        self.assertFalse(any(p.endswith("git/ref/heads") for p,_ in self.remote.writes))

    def test_duplicate_or_wrong_pr_never_accepted(self):
        self._advance()
        self.remote.pr["body"]="other"
        with self.assertRaises(ValueError):
            self.transport.observe(self.artifact)
        self.assertFalse(any(p=="merge" for p,_ in self.remote.writes))


    def test_wrong_artifact_fields_or_receipt_fail_before_network(self):
        copies = [
            {**self.artifact, "branch":"main"},
            {**self.artifact, "file":{**self.artifact["file"],"path":"smoke.py"}},
            {**self.artifact, "file":{**self.artifact["file"],"content":"pass\n"}},
            {**self.artifact, "task_id":"../"},
            {**self.artifact, "functional_receipt":{
                **self.artifact["functional_receipt"], "cases":156}},
            {**self.artifact, "unexpected":"extra"},
        ]
        for forged in copies:
            with self.subTest(forged=str(forged)[:65]):
                with self.assertRaises(ValueError):
                    self.transport.observe(forged)
        self.assertEqual(self.remote.calls,[])
        self.assertEqual(self.remote.writes,[])

    def test_ci_rerun_is_not_original_head_approval(self):
        self._advance()
        self.remote.ci="success"
        original=self.remote._api
        def fake(repo,path,payload=None,absent=False,method=None):
            result=original(repo,path,payload,absent,method)
            if path.startswith("actions/runs?"):
                result["workflow_runs"][0]["run_attempt"]=2
            return result
        self.remote._api=fake
        with self.assertRaises(ValueError):
            self.transport.observe(self.artifact)

    def test_wrong_pr_repository_is_rejected(self):
        self._advance()
        self.remote.pr["head"]["repo"]["full_name"]="outside/fork"
        with self.assertRaises(ValueError):
            self.transport.observe(self.artifact)

    def test_branch_moves_after_observation_before_pr(self):
        self._advance()
        # The PR operation must not accept a ref change after observe().
        self.remote.pr=None
        original=self.remote._api
        count=[0]
        def fake(repo,path,payload=None,absent=False,method=None):
            if path.startswith("git/ref/heads/feature%2F"):
                count[0]+=1
                if count[0]==3:
                    self.remote.branch_sha="8"*40
            return original(repo,path,payload,absent,method)
        self.remote._api=fake
        before=len(self.remote.writes)
        with self.assertRaises(ValueError):
            self.transport.write("pr",self.artifact,expected_branch="7"*40,
                                 allow_write=self.allowed)
        self.assertEqual(len(self.remote.writes),before)

    def test_invalid_remote_base64_rejected(self):
        self.assertEqual(intervals_transport.GitHubIntervals._blob({
            "encoding":"base64","content":"YQ==\n"}),b"a")
        for data in ({"encoding":"base64","content":"!!!!"},
                     {"encoding":"base64","content":"YQ="},
                     {"encoding":"utf8","content":"YQ=="}):
            with self.assertRaises(ValueError):
                intervals_transport.GitHubIntervals._blob(data)


if __name__=="__main__":
    unittest.main()
