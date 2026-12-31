"""Offline exact GitHub response fixtures; no network or installation."""
import base64
import copy
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

RUNNER=Path(__file__).resolve().parents[1]/"ops/runner"
with patch.object(sys,"path",[str(RUNNER),*sys.path]):
    import review_managed_release as r


class ReleaseEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.head="b"*40; self.previous="a"*40; self.run_id=71
        self.repo=dict(id=r.REPOSITORY_ID,full_name=r.REPO)
        self.pr=dict(number=r.PR,state="open",draft=True,
                     head=dict(sha=self.head,ref=r.BRANCH,repo=self.repo),
                     base=dict(sha=r.BASE,repo=self.repo))
        self.raw={"chatgpt_plan_responses.py":b"new",r.WORKFLOW:b"fixture workflow"}
        self.hashes={k:r.review.digest(v) for k,v in self.raw.items()}
        self.blobs={k:r.blob_digest(v) for k,v in self.raw.items()}
        self.report=dict(status="PROVIDER_PATCH_CANDIDATE",target_pr_number=r.PR,
            target_pr_base_sha=r.BASE,target_head=self.head,previous_head=self.previous,
            transaction_matches=True,install_authorized=False,changed_root_files=[],
            changed_owner_files=["chatgpt_plan_responses.py"],owner_blob_ids=self.blobs,
            owner_sha256=self.hashes,package_content_sha256="d"*64)
        self.commit=dict(sha=self.head,parents=[dict(sha=self.previous)],tree=dict(sha="c"*40))
        self.tree=dict(sha="c"*40,truncated=False,tree=[
            dict(path=k,type="blob",mode="100644",sha=v) for k,v in self.blobs.items()])
        self.run=dict(id=self.run_id,workflow_id=r.WORKFLOW_ID,path=r.WORKFLOW,
            name="JoTasks regression",event="pull_request",head_sha=self.head,
            head_branch=r.BRANCH,repository=self.repo,head_repository=self.repo,
            status="completed",conclusion="success",run_attempt=1,
            pull_requests=[dict(number=r.PR)],updated_at="fixture")
        self.jobs=dict(total_count=2,jobs=[
            dict(id=90+i,name=name,run_id=self.run_id,run_attempt=1,head_sha=self.head,
                 status="completed",conclusion="success",labels=["ubuntu-24.04"],
                 steps=[dict(name=s,status="completed",conclusion="success") for s in r.STEPS])
            for i,name in enumerate(sorted(r.JOBS))])
        self.prefix="repos/"+r.REPO
        self.run_path=self.prefix+"/actions/runs/"+str(self.run_id)
        self.calls=[]
        self.responses={
            self.prefix+"/pulls/"+str(r.PR):self.pr,
            self.prefix+"/git/commits/"+self.head:self.commit,
            self.prefix+"/git/trees/"+"c"*40+"?recursive=1":self.tree,
            self.run_path:self.run,
            self.run_path+"/attempts/1/jobs?per_page=100":self.jobs,
        }
        for k,b in self.raw.items():
            oid=self.blobs[k]
            self.responses[self.prefix+"/git/blobs/"+oid]=dict(
                sha=oid,encoding="base64",size=len(b),content=base64.b64encode(b).decode())
        p=patch.object(r,"WORKFLOW_SHA256",self.hashes[r.WORKFLOW])
        p.start(); self.addCleanup(p.stop)

    def get(self,path):
        self.calls.append(path)
        return copy.deepcopy(self.responses[path])

    def logs(self, job):
        return ("2026-12-22T16:21:23.3403799Z [command]/usr/bin/git log -1 --format=%H\n"
                "2026-12-22T16:21:23.3416269Z "+self.head+"\n")

    def check(self,get=None,logs=None):
        return r.check_remote(self.report,self.run_id,get or self.get,logs or self.logs)

    def current_fixture(self):
        number=237; branch="review/next-version"
        self.responses.pop(self.prefix+"/pulls/"+str(r.PR))
        self.pr["number"]=number
        self.pr["head"]["ref"]=branch
        self.pr["base"]["sha"]=self.previous
        self.responses[self.prefix+"/pulls/"+str(number)]=self.pr
        self.report.update(status="WIDER_APPLICATION_REVIEW",target_pr_number=number,
                           target_pr_base_sha=self.previous)
        self.run.update(head_branch=branch,pull_requests=[dict(number=number,
            head=dict(ref=branch,sha=self.head,repo=dict(id=r.REPOSITORY_ID)),
            base=dict(sha=self.previous,repo=dict(id=r.REPOSITORY_ID)))])
        return lambda:r.check_current_release(self.report,self.run_id,self.get,self.logs)

    def test_current_successor_is_reusable_but_not_authorized(self):
        check=self.current_fixture()
        result=check()
        self.assertEqual(result["pr"],237)
        self.assertEqual(result["base"],self.previous)
        self.assertEqual(result["schema"],"jotasks-current-release-evidence-v1")
        self.assertEqual(result["release_decision"],"ATTENDED_REVIEW_REQUIRED")
        self.assertFalse(result["install_authorized"])
        with self.assertRaises(ValueError):self.check()

    def test_current_successor_rejects_foreign_base_head_or_privileged_delta(self):
        check=self.current_fixture()
        associated=self.run["pull_requests"][0]
        for obj,key,bad in ((associated["base"],"sha","e"*40),
                            (associated["head"],"sha","e"*40),
                            (associated["head"]["repo"],"id",1),
                            (self.report,"target_pr_base_sha","e"*40),
                            (self.report,"changed_root_files",["daemon.py"]),
                            (self.report,"transaction_matches",False)):
            saved=obj[key];obj[key]=bad
            with self.subTest(key=key),self.assertRaises(ValueError):check()
            obj[key]=saved

    def test_exact_package_and_two_jobs_evidence_only(self):
        e=self.check()
        self.assertEqual(e["package_content_sha256"],"d"*64)
        self.assertEqual(e["ci"]["job_ids"],[90,91])
        self.assertFalse(e["install_authorized"])
        self.assertFalse(e["root_private_claims_verified"])
        self.assertEqual(self.calls.count(self.prefix+"/pulls/"+str(r.PR)),2)

    def test_forged_pr_and_parent(self):
        for obj,key,value in ((self.pr,"draft",False),
            (self.pr["head"],"sha","e"*40),(self.pr["head"]["repo"],"id",1),
            (self.commit,"parents",[dict(sha="e"*40)]),
            (self.commit,"parents",[dict(sha=self.previous),dict(sha="f"*40)])):
            old=obj[key];obj[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):self.check()
            obj[key]=old

    def test_remote_tree_truncated_changed_extra_or_mode(self):
        self.tree["truncated"]=True
        with self.assertRaises(ValueError):self.check()
        self.tree["truncated"]=False
        row=self.tree["tree"][0]; original=dict(row)
        for changes in (dict(sha="e"*40),dict(mode="120000"),dict(mode="100755"),
                        dict(type="commit"),dict(path="../x")):
            row.update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.check()
            row.clear();row.update(original)
        self.tree["tree"].append(dict(row))
        with self.assertRaises(ValueError):self.check()

    def test_rehashed_payload_and_workflow_changes_rejected(self):
        path="chatgpt_plan_responses.py"; oid=self.blobs[path]
        b=self.responses[self.prefix+"/git/blobs/"+oid]
        b["content"]=base64.b64encode(b"bad").decode()
        with self.assertRaises(ValueError):self.check()
        b["content"]=base64.b64encode(b"new").decode()
        self.report["owner_sha256"]=self.hashes|{path:"e"*64}
        with self.assertRaises(ValueError):self.check()
        self.report["owner_sha256"]=self.hashes|{r.WORKFLOW:"e"*64}
        with self.assertRaises(ValueError):self.check()

    def test_run_not_exact_or_completed(self):
        for key,value in (("id",99),("head_sha","e"*40),("event","push"),
                          ("conclusion","failure"),("workflow_id",1),("pull_requests",[]),
                          ("run_attempt",True)):
            old=self.run[key];self.run[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):self.check()
            self.run[key]=old

    def test_skipped_test_rerun_or_wrong_runner_denied(self):
        j=self.jobs["jobs"][0]
        for key,value in (("head_sha","e"*40),("run_attempt",2),
                          ("labels",["self-hosted"]),("steps",[]),("name","other")):
            old=j[key];j[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):self.check()
            j[key]=old
        j["steps"][3]["conclusion"]="skipped"
        with self.assertRaises(ValueError):self.check()

    def test_late_remote_drift(self):
        def changed(path):
            v=self.get(path)
            if path==self.run_path and self.calls.count(path)==2:
                v["run_attempt"]=2
            return v
        with self.assertRaises(ValueError):self.check(changed)

    def test_wide_scope_never_queries_github(self):
        self.report["changed_owner_files"]=["ops/runner/upgrade.py"]
        with self.assertRaises(ValueError):self.check()
        self.assertEqual(self.calls,[])

    def test_merge_checkout_tree_must_equal_release_tree(self):
        merge="f"*40
        self.responses[self.prefix+"/git/commits/"+merge]=dict(
            sha=merge,parents=[dict(sha=r.BASE),dict(sha=self.head)],tree=dict(sha="c"*40))
        def logs(job):
            return self.logs(job).replace(self.head,merge)
        self.assertEqual(self.check(logs=logs)["ci"]["tested_commit"],merge)
        self.responses[self.prefix+"/git/commits/"+merge]["tree"]["sha"]="e"*40
        with self.assertRaises(ValueError):self.check(logs=logs)

    def test_missing_ambiguous_or_different_checkout_denied(self):
        for raw in ("", "unrelated", self.logs(90)+self.logs(90),
                    self.logs(90).replace(self.head,"short")):
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                self.check(logs=lambda job:raw)
        with self.assertRaises(ValueError):
            self.check(logs=lambda job:self.logs(job) if job==90 else
                       self.logs(job).replace(self.head,"f"*40))
