"""Existing paused project registration and scope-only audit on a fake owner."""
import copy
import json
import sqlite3
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from JoControl.software_change_contract import ContractRejected
from JoTasks import project_work_binding as binding
from test_current_project_binding import fixture

try:
    from JoTasks import project_owner_review as owner, project_scope_audit as audit
except ImportError:
    owner=audit=None

KEY=b"x"*32
OPERATOR="synthetic-local-operator"


class OwnerReviewTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(owner,"public existing owner review missing")
        self.pins,self.proposal,self.evidence=fixture()
        self.c=sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT,
          kind TEXT,title TEXT,status TEXT,origin TEXT,source_ref TEXT UNIQUE,
          created TEXT,result TEXT,attempts INTEGER NOT NULL DEFAULT 0)""")
        self.c.commit()

    def inputs(self,issue_number=6,pr=7,*,head="d"*40,tree="e"*40):
        p=self.pins;repo={"id":p["repository_id"],"full_name":p["repository"]}
        actor={"id":p["owner_id"],"login":p["owner_login"]}
        issue={"number":issue_number,"state":"open","user":actor,
               "repository_url":"https://api.github.com/repos/"+p["repository"],
               "body":binding.PROPOSAL_MARKER+binding.canonical(self.proposal).decode("ascii")}
        pull={"number":pr,"state":"open","draft":True,"user":actor,
              "head":{"repo":repo,"ref":"pilot/project-work-issue-"+str(issue_number),"sha":head},
              "base":{"repo":repo,"ref":p["branch"],"sha":p["base_sha"]}}
        commit={"sha":head,"parents":[{"sha":p["base_sha"]}],"commit":{"tree":{"sha":tree}},
                "files":[{"filename":"docs/work-pilot/issue-"+str(issue_number)+".md","status":"added",
                          "additions":1,"deletions":0,"patch":"@@ -0,0 +1 @@\n+inert test marker"}]}
        return {"proposal":self.proposal,"pins":p,"project_evidence":self.evidence,
                "issue":issue,"pull":pull,"work_commit":commit,"work_files_complete":True}

    def register(self,inputs=None,*,confirmed=None,commit=True):
        args=self.inputs() if inputs is None else inputs
        b=binding.review_binding(**args)
        result=owner.register_review(self.c,**args,confirmed_scope=b["scope_sha256"] if confirmed is None else confirmed,
                                     at="2026-01-01T00:00:00+00:00")
        self.assertTrue(result["transaction_pending"])
        self.assertTrue(self.c.in_transaction)
        self.assertFalse(result["execution_authorized"])
        if commit:self.c.commit()
        return result,b

    def row(self,job):
        return self.c.execute("SELECT id,kind,title,status,origin,attempts,source_ref,result FROM jobs WHERE id=?",
                              (job,)).fetchone()

    def test_existing_owner_registers_paused_exactly_once(self):
        first,b=self.register()
        second,_=self.register()
        self.assertEqual(first["job_id"],second["job_id"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],1)
        row=self.row(first["job_id"])
        self.assertEqual((row[1],row[3],row[4],row[5]),(owner.KIND,"paused","jocontrol",0))
        self.assertEqual(row[6],b["source_ref"])
        record=json.loads(row[7])
        self.assertEqual(owner.original_review(record,pins=self.pins),b)
        self.assertFalse(record["execution_authorized"])
        self.assertEqual(owner.stored_review_summary(row[7],row[6],status=row[3],
            attempts=row[5],origin=row[4],job_id=row[0],pins=self.pins)["scope_audit"],"available")

    def test_wrong_scope_no_transaction_or_job(self):
        with self.assertRaises(ContractRejected):
            self.register(confirmed="0"*64)
        self.assertFalse(self.c.in_transaction)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],0)

    def test_replay_changed_source_and_same_pr_rejected_without_new_rows(self):
        first,_=self.register()
        before=self.row(first["job_id"])
        for args in (self.inputs(head="f"*40,tree="f"*40),self.inputs(issue_number=8,pr=7)):
            with self.assertRaises(ContractRejected):
                self.register(args)
            self.assertFalse(self.c.in_transaction)
            self.assertEqual(self.row(first["job_id"]),before)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],1)

    def test_legacy_v1_occupancy_preserved_without_blocking_unrelated_draft(self):
        first,_=self.register()
        row=self.row(first["job_id"]);old=json.loads(row[7])
        old.pop("initial_evidence");old.pop("initial_evidence_sha256")
        old["schema"]="jocontrol-project-owner-review-v1"
        raw=binding.canonical(old).decode("ascii")
        self.c.execute("UPDATE jobs SET result=? WHERE id=?",(raw,row[0]));self.c.commit()
        self.assertIsNone(owner.stored_review_summary(raw,row[6],status="paused",attempts=0,
                 origin="jocontrol",job_id=row[0],pins=self.pins))
        second,_=self.register(self.inputs(issue_number=8,pr=9,head="f"*40))
        self.assertNotEqual(first["job_id"],second["job_id"])
        with self.assertRaises(ContractRejected):
            self.register(self.inputs(issue_number=10,pr=7,head="c"*40))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],2)

    def test_same_issue_and_pr_numbers_in_other_repository_are_independent(self):
        first,_=self.register()
        self.pins=copy.deepcopy(self.pins);self.proposal=copy.deepcopy(self.proposal);self.evidence=copy.deepcopy(self.evidence)
        self.pins.update(repository="example/other",repository_id=43)
        self.proposal.update(repository="example/other",repository_id=43)
        self.evidence["repository"].update(full_name="example/other",id=43)
        self.evidence["ci"]["repository"]["id"]=43
        self.evidence["ci"]["head_repository"]["id"]=43
        second,_=self.register()
        self.assertNotEqual(first["job_id"],second["job_id"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],2)

    def test_owner_controlled_rollback_does_not_create_permanent_receipt(self):
        result,_=self.register(commit=False)
        self.assertIsNotNone(self.row(result["job_id"]))
        self.c.rollback()
        self.assertIsNone(self.row(result["job_id"]))

    def test_malformed_occupied_ref_blocks_new_registration(self):
        self.c.execute("INSERT INTO jobs(kind,title,status,origin,source_ref,result) VALUES(?,?,?,?,?,?)",
                       (owner.KIND,"broken","paused","jocontrol","manual-work-v2:42:bad","not JSON"))
        self.c.commit()
        with self.assertRaises(ContractRejected):
            self.register()
        self.assertFalse(self.c.in_transaction)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],1)

    def test_stored_summary_refuses_tamper_and_unknown_legacy(self):
        first,_=self.register()
        row=self.row(first["job_id"]);record=json.loads(row[7])
        for bad in (record|{"execution_authorized":True},
                    record|{"initial_evidence_sha256":"0"*64},
                    record|{"schema":"jocontrol-project-owner-review-v1"}):
            self.assertIsNone(owner.stored_review_summary(binding.canonical(bad).decode(),row[6],
                           status="paused",attempts=0,origin="jocontrol",job_id=row[0],pins=self.pins))
        self.assertIsNone(owner.stored_review_summary(row[7],row[6],status="done",
                          attempts=0,origin="jocontrol",job_id=row[0],pins=self.pins))

    def receipt_inputs(self,job,b,now=100):
        row,record,original=audit.verified_inputs(self.c,job,lambda issue,pr:b,pins=self.pins)
        challenge=audit.draft(job,record,original)
        receipt=audit.sign_receipt(challenge,key=KEY,now=now,operator=OPERATOR)
        return row,original,receipt

    def consume(self,job,row,b,base_receipt,**changes):
        args={"expected_row":row,"current_binding":b,"receipt":base_receipt,
              "key":KEY,"now":101,"operator":OPERATOR,"pins":self.pins}|changes
        result=audit.consume(self.c,job,**args)
        self.assertTrue(result["transaction_pending"])
        self.assertFalse(result["execution_authorized"])
        self.c.commit()
        return result

    def test_scope_receipt_records_only_audit_never_execution(self):
        first,b=self.register();job=first["job_id"]
        row,original,receipt=self.receipt_inputs(job,b)
        result=self.consume(job,row,original,receipt)
        self.assertEqual(result["decision"],audit.DECISION)
        stored=self.row(job);record=json.loads(stored[7])
        self.assertEqual((stored[3],stored[5]),("paused",0))
        self.assertEqual(owner.original_review(record,pins=self.pins),b)
        self.assertFalse(record["local_scope_audit"]["execution_authorized"])
        self.assertNotIn(receipt["mac_sha256"],stored[7])
        self.assertEqual(owner.stored_review_summary(stored[7],stored[6],status="paused",attempts=0,
                     origin="jocontrol",job_id=job,pins=self.pins)["scope_audit"],"recorded")
        self.assertIsNone(owner.stored_review_summary(stored[7],stored[6],status="paused",attempts=0,
                     origin="jocontrol",job_id=job+1,pins=self.pins))
        replay,_=self.register()
        self.assertEqual(replay["job_id"],job)
        self.assertEqual(self.row(job),stored)
        with self.assertRaises(ContractRejected):
            self.consume(job,row,original,receipt)
        self.assertFalse(self.c.in_transaction)

    def test_receipt_wrong_mac_operator_expiry_and_stale_binding_roll_back(self):
        first,b=self.register();job=first["job_id"]
        row,original,receipt=self.receipt_inputs(job,b)
        before=self.row(job)
        for changes in ({"key":b"y"*32},{"operator":"other-local-operator"},{"now":220},
                        {"receipt":receipt|{"mac_sha256":"0"*64}},
                        {"current_binding":original|{"scope_sha256":"0"*64}},
                        {"current_binding":{"not_json":object()}},
                        {"expected_row":row[:-1]+("other",)}):
            with self.subTest(changes=changes),self.assertRaises(ContractRejected):
                self.consume(job,row,original,receipt,**changes)
            self.assertFalse(self.c.in_transaction)
            self.assertEqual(self.row(job),before)

    def test_approval_id_fingerprint_cannot_replay_across_project_jobs(self):
        first,b1=self.register();second,b2=self.register(self.inputs(issue_number=8,pr=9,head="f"*40))
        with patch.object(audit.secrets,"token_hex",return_value="a"*32):
            row,b,receipt=self.receipt_inputs(first["job_id"],b1)
            self.consume(first["job_id"],row,b,receipt)
            row,b,receipt=self.receipt_inputs(second["job_id"],b2)
            before=self.row(second["job_id"])
            with self.assertRaises(ContractRejected):
                self.consume(second["job_id"],row,b,receipt)
            self.assertFalse(self.c.in_transaction)
            self.assertEqual(self.row(second["job_id"]),before)

    def test_existing_status_view_shows_verified_summary_only_on_explicit_pins(self):
        from JoTasks import jocontrol_tasks, jocontrol_view
        first,b=self.register()
        job=first["job_id"]
        row,original,receipt=self.receipt_inputs(job,b)
        self.consume(job,row,original,receipt)
        for column,kind in (("priority","INTEGER DEFAULT 50"),("started","TEXT"),
                            ("finished","TEXT"),("due","REAL DEFAULT 0"),
                            ("repeat_seconds","INTEGER DEFAULT 0"),("last_outcome","TEXT DEFAULT ''")):
            self.c.execute("ALTER TABLE jobs ADD COLUMN "+column+" "+kind)
        self.c.commit()
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"copy.sqlite"
            target=sqlite3.connect(path)
            self.c.backup(target);target.close()
            default=jocontrol_tasks.tasks_snapshot(path)
            self.assertNotIn("project_review",default["jobs"][0])
            result=jocontrol_tasks.tasks_snapshot(path,project_pins={42:self.pins})
            self.assertEqual(result["jobs"][0]["project_review"]["scope_audit"],"recorded")
            self.assertNotIn("source_ref",json.dumps(result))
            self.assertNotIn("scope_sha256",json.dumps(result))
            report=jocontrol_view.render(result)
            self.assertIn("kein Startrecht",report)
            self.assertIn("Umfangsnachweis gespeichert",report)

    def test_stale_fresh_review_refused(self):
        first,b=self.register()
        with self.assertRaises(ContractRejected):
            audit.verified_inputs(self.c,first["job_id"],lambda issue,pr:b|{"work_pr":99},pins=self.pins)
        self.assertFalse(self.c.in_transaction)

if __name__=="__main__":
    unittest.main()
