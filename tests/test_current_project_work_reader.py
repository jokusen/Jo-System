"""Authenticated GET acquisition tested entirely with synthetic API responses."""
import base64
import copy
import json
import sqlite3
import unittest
from types import SimpleNamespace

from JoControl.software_change_contract import ContractRejected
from JoTasks import project_work_reader as reader, project_owner_review as owner
import test_current_project_delivery as delivery_fixtures


class ReaderTests(unittest.TestCase):
    def setUp(self):
        d=delivery_fixtures.ProjectDeliveryReviewTests("test_exact_green_observation_not_completion")
        d.setUp()
        self.d=d; self.f=d.fixture
        p=self.f.pins; ev=self.f.evidence
        self.responses={
            "":ev["repository"],"/branches/main":ev["branch_before"],
            "/commits/"+p["base_sha"]:ev["commit"],
            "/git/trees/"+p["tree_sha"]+"?recursive=1":ev["tree"],
            "/actions/runs/100":ev["ci"],
            "/actions/runs/100/attempts/1/jobs?per_page=100&page=1":{"total_count":2,"jobs":ev["jobs"]},
            "/issues/6":self.f.issue,"/pulls/7":self.f.pull,
            "/commits/"+self.f.pull["head"]["sha"]:self.f.commit,
        }
        self.calls=[]
        self.conn=sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT,
          kind TEXT,title TEXT,status TEXT,origin TEXT,source_ref TEXT UNIQUE,
          created TEXT,result TEXT,attempts INTEGER NOT NULL DEFAULT 0)""")
        self.conn.commit()

    def transport(self, argv, **kwargs):
        self.assertEqual(argv[:-1], ["gh","api","--hostname","github.com","--method","GET"])
        self.assertEqual(kwargs,dict(text=True,capture_output=True,timeout=6,check=False))
        prefix="repos/example/project"
        self.assertTrue(argv[-1].startswith(prefix))
        endpoint=argv[-1][len(prefix):];self.calls.append(endpoint)
        data=self.responses[endpoint]
        return SimpleNamespace(returncode=0,stdout=json.dumps(data))

    def test_initial_review_matches_original_and_all_get(self):
        proposal,args,b=reader.read_review(6,7,pins=self.f.pins,baseline_run=100,
                                             transport=self.transport)
        self.assertEqual(proposal,self.f.proposal)
        self.assertEqual(b,self.f.bind())
        self.assertEqual(self.calls.count("/pulls/7"),2)
        self.assertEqual(self.calls.count(""),2)
        self.assertTrue(args["work_files_complete"])

    def test_foreign_or_private_repository_stops_before_reading_contents(self):
        for change in ({"private":True},{"id":43},{"owner":{"id":7,"login":"other"}}):
            self.calls.clear()
            self.responses[""]=self.f.evidence["repository"]|change
            with self.assertRaises(ContractRejected):
                reader.read_review(6,7,pins=self.f.pins,baseline_run=100,transport=self.transport)
            self.assertEqual(self.calls,[""])

    def test_invalid_form_and_pins_never_read(self):
        with self.assertRaises(ContractRejected):
            reader.read_review(6,6,pins=self.f.pins,baseline_run=100,transport=self.transport)
        with self.assertRaises(ContractRejected):
            reader.read_review(6,7,pins=self.f.pins|{"repository":"../other"},
                               baseline_run=100,transport=self.transport)
        self.assertEqual(self.calls,[])

    def test_malformed_json_is_not_accepted(self):
        for raw in ('{"id":42,"id":43}','{"value":NaN}'):
            with self.assertRaises(OSError):
                reader.read_review(6,7,pins=self.f.pins,baseline_run=100,
                    transport=lambda *a,**k:SimpleNamespace(returncode=0,stdout=raw))

    def register(self):
        p,args,b=reader.read_review(6,7,pins=self.f.pins,baseline_run=100,transport=self.transport)
        record=owner.register_review(self.conn,p,**args,confirmed_scope=b["scope_sha256"],
                                     at="2026-01-01T00:00:00+00:00")
        self.conn.commit()
        return record["job_id"]

    def row(self):
        return self.conn.execute("SELECT * FROM jobs").fetchall()

    def test_no_delivery_no_mutation(self):
        job=self.register(); before=self.row()
        result=reader.read_registered_delivery(self.conn,job,pins=self.f.pins,transport=self.transport)
        self.assertEqual(result["decision"],"NO_DELIVERY_OBSERVED")
        self.assertFalse(result["completion_authorized"])
        self.assertEqual(self.row(),before)
        self.assertFalse(self.conn.in_transaction)

    def delivered(self):
        a=self.d.args
        self.responses["/pulls/7"]=a["pull_before"]
        self.responses["/commits/"+a["commit"]["sha"]]=a["commit"]
        for tree in (a["tree_before"],a["tree_after"]):
            self.responses["/git/trees/"+tree["sha"]+"?recursive=1"]=tree
        for raw in (a["old_test"],a["new_test"]):
            from JoTasks.work_source_preflight import git_hash
            digest=git_hash("blob",raw)
            self.responses["/git/blobs/"+digest]=dict(sha=digest,size=len(raw),encoding="base64",
                content=base64.b64encode(raw).decode("ascii"))
        path="/actions/workflows/99/runs?head_sha="+a["commit"]["sha"]+"&event=pull_request&per_page=50&page=1"
        self.responses[path]=a["runs_before"]
        self.responses["/actions/runs/200"]=a["run"]
        self.responses["/actions/runs/200/attempts/1/jobs?per_page=100&page=1"]=a["jobs"]

    def test_delivered_exact_tree_and_ci_read_only(self):
        job=self.register(); self.delivered(); before=self.row()
        r=reader.read_registered_delivery(self.conn,job,pins=self.f.pins,transport=self.transport)
        self.assertEqual(r["ci"],"passed")
        self.assertFalse(r["execution_authorized"])
        self.assertFalse(r["completion_authorized"])
        self.assertEqual(self.row(),before)

    def test_drift_in_local_row_never_returns_evidence(self):
        job=self.register(); self.delivered()
        def changed(argv,**kwargs):
            result=self.transport(argv,**kwargs)
            if argv[-1].endswith("/actions/runs/200"):
                self.conn.execute("UPDATE jobs SET status='done' WHERE id=?",(job,))
                self.conn.commit()
            return result
        with self.assertRaisesRegex(ContractRejected,"PROJECT_OWNER_RECORD_CHANGED"):
            reader.read_registered_delivery(self.conn,job,pins=self.f.pins,transport=changed)


if __name__=="__main__":
    unittest.main()
