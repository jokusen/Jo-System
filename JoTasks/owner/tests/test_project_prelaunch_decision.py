"""Protected decision and one-use transaction tests; no production reader."""
from dataclasses import replace
from pathlib import Path
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing,contextmanager
from unittest.mock import patch

import project_prelaunch_contract as c
import project_prelaunch_decision as d
import project_prelaunch_journal as j


class DecisionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.parent=self.root/d.DIRECTORY
        self.parent.mkdir(mode=0o700)
        self.path=self.parent/d.FILENAME
        self.db=self.root/"journal.sqlite3"
        self.intent=c.Intent(7,"1"*32,"alpha",2,"2"*64,
            "01234567-0123-4567-89ab-0123456789ab",
            "jotasks-project-"+"3"*32+".service",c.SOURCE_DIGEST,c.SHA256,
            "4"*64,1030,5030)
        self.measured=c.Observation(self.intent,c.Process("5"*32,42,1234,17,99,(10,11,12,13)),
            "exact_held_bootstrap",999,4999,True,True,True,True,True,True)
        self.current=replace(self.measured,checked_at=1000,checked_boot=5000)
        self.clock=dict(now=1000,boot_now=5000,boot=self.intent.boot,revoked=False)
        with closing(sqlite3.connect(self.db)) as conn:conn.execute(j.FIXTURE_SCHEMA)
        self.prepare()

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.db)) as conn,conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def prepare(self):
        with self.transaction() as conn:
            j.reserve(conn,self.intent)
            j.observe(conn,self.intent,self.measured,**self.clock)

    def record(self,**changes):
        return dict(schema=d.SCHEMA,decision_id="a"*32,
            intent_digest=d.digest(self.intent),observation_digest=d.digest(self.measured),
            checked_at=999,checked_boot=4999,expires_at=1020,expires_boot=5020,
            mode="review_only")|changes

    def write(self,record=None):
        if self.path.exists():self.path.chmod(0o600)
        self.path.write_text(json.dumps(self.record() if record is None else record))
        self.path.chmod(0o444)

    def consume(self,current=None,**changes):
        with self.transaction() as conn:
            result=j.retire_protected_fixture(conn,self.intent,current or self.current,
                run=self.root,uid=os.getuid(),**(self.clock|changes))
        self.assertFalse(result["authorizes_execution"])
        self.assertFalse(result["receipt_created"])
        return result["result"]

    def row(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute("SELECT phase,outcome,decision_id,decision_digest FROM prelaunch_review_fixture WHERE job=?",(self.intent.job,)).fetchone()

    def test_exact_record_retires_and_survives_reopen(self):
        self.write()
        self.assertEqual(self.consume(),"MATCH_PROTECTED_REVIEW_ONLY")
        self.assertEqual(self.row()[:3],("CLEANUP_PENDING","MATCH_PROTECTED_REVIEW_ONLY","a"*32))
        self.assertEqual(len(self.row()[3]),64)
        with self.assertRaises(ValueError):self.consume()

    def test_missing_record_retires(self):
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")
        self.assertIsNone(self.row()[2])

    def test_other_job_cannot_reuse_decision_id(self):
        self.write();self.consume()
        self.intent=replace(self.intent,job=8,request="b"*32,unit="jotasks-project-"+"b"*32+".service")
        self.measured=replace(self.measured,intent=self.intent)
        self.current=replace(self.current,intent=self.intent)
        self.prepare();self.write()
        self.assertEqual(self.consume(),"PROTECTED_DECISION_REUSED")

    def test_expired_decision_retires(self):
        self.write(self.record(expires_at=1000,expires_boot=5000))
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")

    def test_revocation_retires(self):
        self.write()
        self.assertEqual(self.consume(revoked=True),"PROTECTED_DECISION_DENIED")

    def test_changed_process_retires(self):
        self.write()
        self.assertEqual(self.consume(replace(self.current,process=replace(self.current.process,pid=43))),"PROTECTED_DECISION_DENIED")

    def test_inert_not_workload(self):
        self.write()
        self.assertEqual(self.consume(replace(self.current,mode="held_inert_probe")),"PROTECTED_DECISION_DENIED")

    def test_wrong_digest_retires(self):
        self.write(self.record(intent_digest="b"*64))
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")

    def test_v2_scope_receipt_not_accepted(self):
        self.write(dict(schema="jotasks-scoped-evidence-v2"))
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")

    def test_symlink_rejected(self):
        other=self.root/"other"
        other.write_text(json.dumps(self.record()));other.chmod(0o444)
        self.path.symlink_to(other)
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")

    def test_hardlink_rejected(self):
        self.write();os.link(self.path,self.root/"other")
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")

    def test_writable_record_rejected(self):
        self.write();self.path.chmod(0o666)
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")

    def test_parent_permissions_rejected(self):
        self.write();self.parent.chmod(0o777)
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")

    def test_duplicate_keys_denied(self):
        self.path.write_text(json.dumps(self.record())[:-1]+',"mode":"review_only"}')
        self.path.chmod(0o444)
        self.assertEqual(self.consume(),"PROTECTED_DECISION_DENIED")

    def test_rollback_then_recovery_never_replays(self):
        self.write()
        with self.assertRaises(RuntimeError),self.transaction() as conn:
            j.retire_protected_fixture(conn,self.intent,self.current,
                      run=self.root,uid=os.getuid(),**self.clock)
            raise RuntimeError("fixture failure before commit")
        self.assertEqual(self.row()[0],"OBSERVED")
        with self.transaction() as conn:j.recover(conn)
        with self.assertRaises(ValueError):self.consume()


if __name__=="__main__":
    unittest.main()
