"""Real SQLite transactions on disposable fixtures, no real owner or workload."""
from contextlib import contextmanager, closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import project_prelaunch_contract as c
import project_prelaunch_journal as j


class JournalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite3"
        self.intent = c.Intent(7,"1"*32,"alpha",2,"2"*64,
            "01234567-0123-4567-89ab-0123456789ab",
            "jotasks-project-"+"3"*32+".service",c.SOURCE_DIGEST,c.SHA256,
            "4"*64,1030,5030)
        process = c.Process("5"*32,42,1234,17,99,(10,11,12,13))
        self.measured = c.Observation(self.intent,process,"exact_held_bootstrap",
            999,4999,True,True,True,True,True,True)
        self.current = replace(self.measured,checked_at=1000,checked_boot=5000)
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute(j.FIXTURE_SCHEMA)
        self.clock = dict(now=1000,boot_now=5000,boot=self.intent.boot,revoked=False)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def rows(self):
        with closing(sqlite3.connect(self.path)) as conn:
            return conn.execute(
                "SELECT job,phase,outcome,observation FROM prelaunch_review_fixture ORDER BY job"
            ).fetchall()

    def reserve(self):
        with self.transaction() as conn:
            self.assertFalse(j.reserve(conn,self.intent)["authorizes_execution"])

    def observe(self):
        with self.transaction() as conn:
            self.assertEqual(j.observe(conn,self.intent,self.measured,**self.clock)["phase"],"OBSERVED")

    def retire(self, current=None, **clock):
        with self.transaction() as conn:
            result = j.retire_review(conn,self.intent,current or self.current,**(self.clock|clock))
        self.assertFalse(result["authorizes_execution"])
        self.assertFalse(result["receipt_created"])
        return result["result"]

    def test_exact_review_is_retired_and_never_reusable(self):
        self.reserve()
        self.observe()
        self.assertEqual(self.retire(),"MATCH_REVIEW_ONLY")
        self.assertEqual(self.rows()[0][:3],(7,"CLEANUP_PENDING","MATCH_REVIEW_ONLY"))
        with self.assertRaises(ValueError):
            self.retire()
        with self.assertRaises(sqlite3.IntegrityError):
            self.reserve()

    def test_wrong_intent_never_mutates_reserved_row(self):
        self.reserve()
        before = self.rows()
        with self.assertRaises(ValueError), self.transaction() as conn:
            j.observe(conn,replace(self.intent,policy="a"*64),self.measured,**self.clock)
        self.assertEqual(self.rows(),before)

    def test_duplicate_request_or_unit_rejected(self):
        self.reserve()
        for intent in (replace(self.intent,job=8,unit="jotasks-project-"+"a"*32+".service"),
                       replace(self.intent,job=8,request="b"*32)):
            with self.assertRaises(sqlite3.IntegrityError), self.transaction() as conn:
                j.reserve(conn,intent)
        self.assertEqual(len(self.rows()),1)

    def test_process_drift_retires(self):
        self.reserve()
        self.observe()
        self.assertEqual(self.retire(replace(self.current,
            process=replace(self.current.process,pid=44))),"PROCESS_IDENTITY_CHANGED")

    def test_first_sample_must_be_exact(self):
        self.reserve()
        with self.transaction() as conn:
            result = j.observe(conn,self.intent,replace(self.measured,mode="held_inert_probe"),**self.clock)
        self.assertEqual(result["phase"],"CLEANUP_PENDING")
        self.assertEqual(result["result"],"NOT_EXACT_HELD_QUALIFICATION")

    def test_revocation_retires(self):
        self.reserve()
        self.observe()
        self.assertEqual(self.retire(revoked=True),"RETIRED_OR_REVOKED")

    def test_expiry_retires(self):
        self.reserve()
        self.observe()
        self.assertEqual(self.retire(now=1030,boot_now=5030),"INTENT_EXPIRED_OR_CLOCK_CHANGED")

    def test_corrupt_observation_retires(self):
        self.reserve()
        self.observe()
        with self.transaction() as conn:
            conn.execute("UPDATE prelaunch_review_fixture SET observation='{}'")
        self.assertEqual(self.retire(),"OBSERVATION_STORAGE_INVALID")

    def test_cancellation_persists_across_reopen(self):
        self.reserve()
        with self.transaction() as conn:
            result=j.cancel(conn,self.intent,"HANDOFF_UNCERTAIN")
        self.assertFalse(result["authorizes_execution"])
        self.assertEqual(self.rows()[0][2],"HANDOFF_UNCERTAIN")
        with self.assertRaises(ValueError):
            self.observe()

    def test_recovery_retires_both_open_phases_and_preserves_terminal(self):
        self.reserve()
        self.observe()
        reserved=replace(self.intent,job=8,request="a"*32,unit="jotasks-project-"+"a"*32+".service")
        terminal=replace(self.intent,job=9,request="b"*32,unit="jotasks-project-"+"b"*32+".service")
        with self.transaction() as conn:
            j.reserve(conn,reserved)
            j.reserve(conn,terminal)
            j.cancel(conn,terminal,"CANCELLED")
        with self.transaction() as conn:
            self.assertEqual(j.recover(conn),2)
        with self.transaction() as conn:
            self.assertEqual(j.recover(conn),0)
        self.assertEqual([r[2] for r in self.rows()],
                         ["RECOVERY_NO_REPLAY","RECOVERY_NO_REPLAY","CANCELLED"])
        self.assertIsNotNone(self.rows()[0][3])
        with self.assertRaises(ValueError):
            self.retire()

    def test_transaction_required(self):
        with closing(sqlite3.connect(self.path)) as conn:
            with self.assertRaisesRegex(ValueError,"CALLER_TRANSACTION_REQUIRED"):
                j.reserve(conn,self.intent)
        self.assertEqual(self.rows(),[])

    def test_rollback_leaves_no_committed_transition(self):
        self.reserve()
        with self.assertRaises(RuntimeError), self.transaction() as conn:
            j.observe(conn,self.intent,self.measured,**self.clock)
            raise RuntimeError("fixture fault")
        self.assertEqual(self.rows()[0][1],"RESERVED")
        with self.transaction() as conn:
            self.assertEqual(j.recover(conn),1)

    def test_process_exit_rolls_back_uncommitted_fixture(self):
        self.reserve()
        # A child touches only the private temporary database and exits
        # without commit. No production process, service or work is launched.
        code=("import os,sqlite3,sys; c=sqlite3.connect(sys.argv[1]);"
              "c.execute('BEGIN IMMEDIATE');"
              "c.execute(\"UPDATE prelaunch_review_fixture SET phase='CLEANUP_PENDING',outcome='UNCOMMITTED'\");"
              "os._exit(0)")
        subprocess.run([sys.executable,"-I","-B","-c",code,str(self.path)],
                       check=True,timeout=5)
        self.assertEqual(self.rows()[0][1:3],("RESERVED",None))
        with self.transaction() as conn:
            self.assertEqual(j.recover(conn),1)
        self.assertEqual(self.rows()[0][2],"RECOVERY_NO_REPLAY")


if __name__ == "__main__":
    unittest.main()
