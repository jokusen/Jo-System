"""Synthetic full-tree and CI evidence, no owner or provider effects."""
import copy
import unittest

import project_delivery_review as d
import project_work_binding as b
import software_change_contract as c
from ops.work_pilot.work_source_preflight import git_hash, tree_hash
import test_project_work_binding as fixtures


def make_tree(files):
    blobs=[dict(path=p,mode="100644",type="blob",size=len(raw),
                sha=git_hash("blob",raw)) for p,raw in files.items()]
    entries=[dict(path=x["path"],mode=x["mode"],size=x["size"],blob=x["sha"]) for x in blobs]
    dirs={"/".join(p.split("/")[:i]) for p in files for i in range(1,len(p.split("/")))}
    subtrees=[dict(path=p,mode="040000",type="tree",
                   sha=tree_hash([x|{"path":x["path"][len(p)+1:]} for x in entries
                                  if x["path"].startswith(p+"/")])) for p in dirs]
    return dict(sha=tree_hash(entries),truncated=False,tree=blobs+subtrees)


class ProjectDeliveryReviewTests(unittest.TestCase):
    def setUp(self):
        f=fixtures.ProjectWorkBindingTests("test_scope_and_capsule_ci_pins_are_non_authorizing")
        f.setUp()
        path=c.JODATA_REVIEW["test_file"]
        old=b"# old test\n"
        new=old+b"# new test\n"
        files={path:old,"AGENTS.md":b"guard\n"}
        self.before=make_tree(files);self.after=make_tree(files|{path:new})
        f.commit["commit"]["tree"]["sha"]=self.before["sha"]
        binding,head,run=f.run_fixture()
        pull=copy.deepcopy(f.pull);pull["head"]["sha"]=head
        run.update(status="completed",conclusion="success")
        jobs=[]
        for i,(name,steps) in enumerate((
            ("portable-core",["Checkout exact revision","Standard-library tests"]),
            ("portable-application",["Checkout exact revision",
              "Install distribution test dependencies","Run isolated application tests"]))):
            jobs.append(dict(id=100+i,name=name,run_id=run["id"],run_attempt=1,
                        head_sha=head,runner_group_name="GitHub Actions",labels=["ubuntu-24.04"],
                        status="completed",conclusion="success",
                        steps=[dict(name=s,status="completed",conclusion="success") for s in steps]))
        self.binding=binding
        self.args=dict(original=f.binding(),pull_before=pull,pull_after=copy.deepcopy(pull),
            base_before=f.evidence["branch_before"],base_after=f.evidence["branch_after"],
            commit=dict(sha=head,parents=[{"sha":binding["expected_head_sha"]}],
                commit=dict(tree={"sha":self.after["sha"]},
                    message="Add test\n\nJoTasks-Request: "+binding["request_id"]+
                            "\nJoTasks-Scope: "+binding["scope_sha256"]),
                files=[dict(filename=path,status="modified",additions=1,deletions=0,
                            sha=git_hash("blob",new))]),
            tree_before=self.before,tree_after=self.after,old_test=old,new_test=new,
            runs_before={"total_count":1,"workflow_runs":[copy.deepcopy(run)]},
            runs_after={"total_count":1,"workflow_runs":[copy.deepcopy(run)]},
            run=run,jobs={"total_count":2,"jobs":jobs})

    def review(self, **kw):
        return d.review_delivery(self.binding,**(self.args|kw))

    def test_exact_green_observation_not_completion(self):
        r=self.review()
        self.assertEqual(r["ci"],"passed")
        self.assertFalse(r["completion_authorized"])
        self.assertFalse(r["execution_authorized"])
        self.assertEqual(r["native_isolation"],"NOT_VERIFIED")

    def test_pending_and_failed_not_green(self):
        for state,conclusion,expected in (("queued",None,"pending"),
                                           ("completed","failure","failed")):
            run=self.args["run"]|dict(status=state,conclusion=conclusion)
            page={"total_count":1,"workflow_runs":[run]}
            r=self.review(run=run,runs_before=page,runs_after=page,jobs=None)
            self.assertEqual(r["ci"],expected)
        empty={"total_count":0,"workflow_runs":[]}
        self.assertEqual(self.review(run=None,jobs=None,runs_before=empty,runs_after=empty)["ci"],"pending")

    def test_wrong_parent_scope_and_file_refused(self):
        for path,value in (("parents",[{"sha":"a"*40}]),("sha","a"*40)):
            with self.assertRaises(c.ContractRejected):
                self.review(commit=self.args["commit"]|{path:value})
        commit=copy.deepcopy(self.args["commit"]);commit["commit"]["message"]+="\nJoTasks-Scope: forged"
        with self.assertRaises(c.ContractRejected):self.review(commit=commit)
        commit=copy.deepcopy(self.args["commit"]);commit["files"][0]["filename"]="AGENTS.md"
        with self.assertRaises(c.ContractRejected):self.review(commit=commit)

    def test_tree_proves_no_hidden_change_and_bytes(self):
        with self.assertRaises(c.ContractRejected):
            self.review(tree_after=self.after|{"truncated":True})
        changed=make_tree({self.binding["allowed_test_file"]:self.args["new_test"],
                           "AGENTS.md":b"changed guard\n"})
        commit=copy.deepcopy(self.args["commit"]);commit["commit"]["tree"]["sha"]=changed["sha"]
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_DELIVERY_SCOPE_MISMATCH"):
            self.review(tree_after=changed,commit=commit)
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_DELIVERY_BYTES_MISMATCH"):
            self.review(new_test=b"wrong")

    def test_rewritten_old_test_rejected_even_with_matching_hashes(self):
        raw=b"# edited old test\n# new test\n"
        changed=make_tree({self.binding["allowed_test_file"]:raw,"AGENTS.md":b"guard\n"})
        commit=copy.deepcopy(self.args["commit"])
        commit["commit"]["tree"]["sha"]=changed["sha"];commit["files"][0]["sha"]=git_hash("blob",raw)
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_DELIVERY_NOT_ADDITIONS_ONLY"):
            self.review(tree_after=changed,commit=commit,new_test=raw)

    def test_newer_pending_or_new_attempt_never_uses_old_green(self):
        newer=self.args["run"]|dict(id=13,status="queued",conclusion=None)
        page={"total_count":2,"workflow_runs":[self.args["run"],newer]}
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_CI_NOT_LATEST"):
            self.review(runs_before=page,runs_after=page)
        rerun=self.args["run"]|dict(run_attempt=2)
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_CI_SNAPSHOT_CHANGED"):
            self.review(runs_after={"total_count":1,"workflow_runs":[rerun]})

    def test_wrong_job_attempt_self_hosted_and_missing_step(self):
        for change in ({"run_attempt":2},{"head_sha":"0"*40},{"labels":["self-hosted"]},
                       {"steps":[]},{"runner_group_name":"production"}):
            jobs=copy.deepcopy(self.args["jobs"]);jobs["jobs"][0].update(change)
            with self.assertRaises(c.ContractRejected):self.review(jobs=jobs)

    def test_incomplete_listing_foreign_association_and_pr_drift(self):
        with self.assertRaises(c.ContractRejected):
            self.review(runs_before={"total_count":51,"workflow_runs":[]})
        foreign=copy.deepcopy(self.args["run"]);foreign["repository"]["id"]=990000000006
        page={"total_count":1,"workflow_runs":[foreign]}
        with self.assertRaises(c.ContractRejected):self.review(runs_before=page,runs_after=page)
        with self.assertRaises(c.ContractRejected):
            self.review(pull_after=self.args["pull_after"]|{"state":"closed"})


if __name__=="__main__":
    unittest.main()
