"""Existing owner DB transaction with synthetic project and legacy records."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import jocontrol_handoff as handoff
import jocontrol_work_pilot as legacy
import jotasks
import project_work_binding as project
import software_change_contract as contract
import test_project_work_binding as fixtures


class ProjectOwnerReviewTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        data,cfg=root/"data",root/"config"
        for name,value in dict(DATA=data, CFG=cfg, DB=data/"jobs.sqlite3",
                               CONF=cfg/"config.json", BOOT=cfg/"pairing-code.txt",
                               DEVELOPMENT_QUEUE_ATTEMPTS=[]).items():
            self.enterContext(patch.object(jotasks,name,value))
        jotasks.init()
        f=fixtures.ProjectWorkBindingTests("test_scope_and_capsule_ci_pins_are_non_authorizing")
        f.setUp()
        self.f=f
        self.args=dict(project_evidence=f.evidence,issue=f.issue,pull=f.pull,
                       work_commit=f.commit)
        self.binding=f.binding()

    def register(self, **kw):
        args=self.args|dict(confirmed_scope=self.binding["scope_sha256"],
                            session_check=lambda:True)|kw
        return jotasks.owner_register_project_review(self.f.proposal,**args)

    def rows(self):
        with jotasks.db() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id")]

    def test_existing_owner_registers_paused_exactly_once(self):
        a=self.register();first=self.rows()
        self.assertEqual(a,self.register())
        self.assertEqual(first,self.rows())
        self.assertEqual(len(first),1)
        row=first[0]
        self.assertEqual(row["kind"],handoff.KIND)
        self.assertEqual(row["status"],"paused")
        self.assertEqual(row["attempts"],0)
        self.assertEqual(row["source_ref"],self.binding["source_ref"])
        record=json.loads(row["result"])
        self.assertEqual(record["project_binding"],self.binding)
        self.assertFalse(record["execution_authorized"])
        self.assertNotIn("monitor",record)
        self.assertNotIn("scope",record)

    def test_expired_session_and_wrong_scope_no_insert(self):
        for args in (dict(session_check=lambda:False),dict(confirmed_scope="0"*64)):
            with self.assertRaises(contract.ContractRejected):
                self.register(**args)
            self.assertEqual(self.rows(),[])

    def test_same_issue_pr_numbers_distinct_from_legacy(self):
        req=legacy.issue_request_id(self.f.issue["number"])
        with jotasks.db() as conn:
            conn.execute("""INSERT INTO jobs(kind,title,status,origin,source_ref,created,result)
                         VALUES(?,?,'paused','jocontrol',?,?,?)""",
                         (handoff.KIND,"Legacy fixture",handoff.PREFIX+req,"now",
                          json.dumps({"pr":self.f.pull["number"]})))
        before=self.rows()[0]
        self.register()
        self.assertEqual(len(self.rows()),2)
        self.assertEqual(self.rows()[0],before)
        with jotasks.db() as conn:
            self.assertIsNone(handoff.load(conn,self.binding["request_id"]))
            self.assertEqual(handoff.load(conn,req)["record"]["pr"],self.f.pull["number"])
            self.assertIn(self.f.pull["number"],legacy.bound_work_refs(conn))

    def test_new_project_row_never_monitored_by_legacy(self):
        self.register()
        before=self.rows()
        with patch.object(handoff,"auto_evidence",side_effect=AssertionError("unexpected")) as auto, \
             patch.object(legacy,"monitor_observe",side_effect=AssertionError("unexpected")) as observe:
            handoff.monitor_once(jotasks.db,lambda *a: self.fail("unexpected GET"),"now")
            auto.assert_not_called();observe.assert_not_called()
        self.assertEqual(self.rows(),before)

    def test_consumed_or_modified_record_never_replayed(self):
        a=self.register()
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='done' WHERE id=?",(a["job_id"],))
        before=self.rows()
        with self.assertRaisesRegex(contract.ContractRejected,"PROJECT_REQUEST_ALREADY_BOUND"):
            self.register()
        self.assertEqual(self.rows(),before)

    def test_foreign_pr_binding_rejected_even_with_scope_confirmation(self):
        pull=copy.deepcopy(self.f.pull)
        pull["head"]["repo"]={"id":990000000006,"full_name":"jo-reference-owner/JoTasks"}
        with self.assertRaises(contract.ContractRejected):
            self.register(pull=pull)
        self.assertEqual(self.rows(),[])

    def test_same_project_pr_never_reassigned(self):
        self.register()
        f=self.f
        issue=f.issue|{"number":f.issue["number"]+2}
        pull=copy.deepcopy(f.pull)
        pull["head"]["ref"]="pilot/project-work-issue-"+str(issue["number"])
        commit=copy.deepcopy(f.commit)
        commit["files"][0]["filename"]="docs/work-pilot/issue-"+str(issue["number"])+".md"
        other=f.binding(issue=issue,pull=pull,work_commit=commit)
        with self.assertRaisesRegex(contract.ContractRejected,"PROJECT_WORK_PR_ALREADY_BOUND"):
            self.register(issue=issue,pull=pull,work_commit=commit,confirmed_scope=other["scope_sha256"])
        self.assertEqual(len(self.rows()),1)

    def test_failed_insert_rolls_back(self):
        import sqlite3
        with jotasks.db() as conn:
            conn.execute("""CREATE TRIGGER reject_project BEFORE INSERT ON jobs
                            BEGIN SELECT RAISE(ABORT,'fixture failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.register()
        self.assertEqual(self.rows(),[])


if __name__=="__main__":
    unittest.main()
