"""Existing owner DB retains initial evidence; fixed synthetic GETs for delivery."""
import base64
import copy
import json
from types import SimpleNamespace
import unittest

import jotasks
import project_work_binding as b
import project_work_reader as reader
import software_change_contract as c
import test_project_owner_review as owner
import test_project_delivery_review as delivery


class InitialEvidenceTests(unittest.TestCase):
    def setUp(self):
        f=owner.ProjectOwnerReviewTests("test_existing_owner_registers_paused_exactly_once")
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.owner=f

    def test_exact_record_reconstructs_original_after_restart(self):
        f=self.owner
        f.f.issue["unneeded"]="ignore"
        f.f.pull["body"]="ignore"
        f.f.evidence["repository"]["unneeded"]="ignore"
        r=f.register()
        row=f.rows()[0]
        record=json.loads(row["result"])
        self.assertEqual(record["schema"],b.REVIEW_V2)
        self.assertEqual(b.original_review(record),f.binding)
        self.assertNotIn("ignore",row["result"])
        self.assertEqual(f.register(),r)
        self.assertEqual(f.rows()[0],row)

    def test_changed_evidence_even_rehashed_does_not_change_bound_scope(self):
        self.owner.register()
        record=json.loads(self.owner.rows()[0]["result"])
        changed=copy.deepcopy(record)
        changed["initial_evidence"]["pull"]["head"]["sha"]="a"*40
        changed["initial_evidence_sha256"]=b.sha(changed["initial_evidence"])
        with self.assertRaises(c.ContractRejected):b.original_review(changed)
        record["initial_evidence_sha256"]="a"*64
        with self.assertRaises(c.ContractRejected):b.original_review(record)

    def test_legacy_record_visible_but_no_delivery_read(self):
        self.owner.register()
        row=self.owner.rows()[0];record=json.loads(row["result"])
        record.pop("initial_evidence");record.pop("initial_evidence_sha256")
        record["schema"]=b.REVIEW_V1
        self.assertIsNotNone(b.stored_review_summary(b.canonical(record).decode(),row["source_ref"],
                            status="paused",attempts=0,origin="jocontrol"))
        with self.assertRaisesRegex(c.ContractRejected,"PROJECT_INITIAL_EVIDENCE_REQUIRED"):
            b.original_review(record)

    def test_changed_non_authority_fields_refused(self):
        self.owner.register()
        record=json.loads(self.owner.rows()[0]["result"])
        for field,value in (("execution_authorized",True),("provider_dispatch","WORK"),
                            ("confirmed_scope_sha256","f"*64)):
            with self.assertRaises(c.ContractRejected):b.original_review(record|{field:value})

    def test_registered_head_unchanged_no_completion_and_no_write(self):
        f=self.owner;job=f.register()["job_id"];before=f.rows()
        responses={"":f.f.evidence["repository"],"/branches/main":f.f.evidence["branch_before"],
                   "/pulls/187":f.f.pull}
        calls=[]
        def transport(argv,**kw):
            self.assertEqual(argv[:6],["gh","api","--hostname","github.com","--method","GET"])
            endpoint=argv[-1].removeprefix("repos/jo-reference-owner/JoData")
            calls.append(endpoint)
            return SimpleNamespace(returncode=0,stdout=json.dumps(responses[endpoint]))
        with jotasks.db() as conn:r=reader.read_registered_delivery(conn,job,transport=transport)
        self.assertEqual(r["decision"],"NO_DELIVERY_OBSERVED")
        self.assertFalse(r["completion_authorized"])
        self.assertEqual(len(calls),5)
        self.assertEqual(f.rows(),before)

    def test_owner_change_during_remote_observation_is_rejected(self):
        f=self.owner;job=f.register()["job_id"]
        responses={"":f.f.evidence["repository"],"/branches/main":f.f.evidence["branch_before"],
                   "/pulls/187":f.f.pull}
        calls=[]
        def transport(argv,**kw):
            endpoint=argv[-1].removeprefix("repos/jo-reference-owner/JoData")
            calls.append(endpoint)
            if len(calls)==5:
                with jotasks.db() as writer:
                    writer.execute("UPDATE jobs SET result='{}' WHERE id=?",(job,))
            return SimpleNamespace(returncode=0,stdout=json.dumps(responses[endpoint]))
        with jotasks.db() as conn:
            with self.assertRaisesRegex(c.ContractRejected,"PROJECT_OWNER_RECORD_CHANGED"):
                reader.read_registered_delivery(conn,job,transport=transport)
        self.assertEqual(f.rows()[0]["status"],"paused")
        self.assertEqual(f.rows()[0]["result"],"{}")

    def test_exact_delivery_reader_with_synthetic_owner_record(self):
        f=self.owner
        d=delivery.ProjectDeliveryReviewTests("test_exact_green_observation_not_completion")
        d.setUp()
        f.f.commit["commit"]["tree"]["sha"]=d.before["sha"]
        f.binding=f.f.binding()
        job=f.register()["job_id"];before=f.rows()
        self.assertEqual(f.binding,d.binding)
        a=d.args
        rid=a["run"]["id"];head=a["commit"]["sha"]
        path="/actions/workflows/"+str(f.binding["ci_expectation"]["workflow_id"])+"/runs?head_sha="+head+"&event=pull_request&per_page=50&page=1"
        responses={"":f.f.evidence["repository"],"/branches/main":a["base_before"],
            "/pulls/187":a["pull_before"],"/commits/"+head:a["commit"],
            "/git/trees/"+d.before["sha"]+"?recursive=1":d.before,
            "/git/trees/"+d.after["sha"]+"?recursive=1":d.after,
            path:a["runs_before"],"/actions/runs/"+str(rid):a["run"],
            "/actions/runs/"+str(rid)+"/attempts/1/jobs?per_page=100&page=1":a["jobs"]}
        for raw in (a["old_test"],a["new_test"]):
            digest=delivery.git_hash("blob",raw)
            responses["/git/blobs/"+digest]=dict(sha=digest,size=len(raw),encoding="base64",
                                                 content=base64.b64encode(raw).decode())
        calls=[]
        def transport(argv,**kw):
            self.assertEqual(argv[:6],["gh","api","--hostname","github.com","--method","GET"])
            endpoint=argv[-1].removeprefix("repos/jo-reference-owner/JoData")
            calls.append(endpoint)
            return SimpleNamespace(returncode=0,stdout=json.dumps(responses[endpoint]))
        with jotasks.db() as conn:r=reader.read_registered_delivery(conn,job,transport=transport)
        self.assertEqual(r["ci"],"passed")
        self.assertFalse(r["completion_authorized"])
        self.assertEqual(calls.count(path),2)
        self.assertEqual(calls.count("/pulls/187"),2)
        self.assertEqual(f.rows(),before)
        blob_path="/git/blobs/"+delivery.git_hash("blob",a["new_test"])
        saved=responses[blob_path]
        responses[blob_path]=saved|{"content":"invalid!"}
        with jotasks.db() as conn:
            with self.assertRaisesRegex(c.ContractRejected,"PROJECT_DELIVERY_BYTES_MISMATCH"):
                reader.read_registered_delivery(conn,job,transport=transport)
        responses[blob_path]=saved
        responses[path]={"total_count":51,"workflow_runs":[]}
        with jotasks.db() as conn:
            with self.assertRaises(c.ContractRejected):reader.read_registered_delivery(conn,job,transport=transport)
        self.assertEqual(f.rows(),before)


if __name__=="__main__":
    unittest.main()
