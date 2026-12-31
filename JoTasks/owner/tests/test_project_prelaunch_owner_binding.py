"""Real owner reservation and private SQLite/lock fixture; no dispatch."""
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
import sqlite3
import os
import json
import project_prelaunch_decision as decision
import tempfile
import time
import unittest
from unittest.mock import patch

import jotasks
import project_development as d
import project_prelaunch_contract as c
import project_prelaunch_journal as j
import project_prelaunch_owner_binding as b
import project_regression as regression
import project_scoped_evidence as evidence
import resource_tick_lock as w
import test_project_scoped_schedule as fixture


@unittest.skipUnless(w.fcntl is not None,"Linux flock fixture")
class OwnerBindingTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ScopedScheduleTests("test_default_no_evidence_no_activation_no_job")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.owner=self.f.owner
        self.f.f.activate()
        self.job=self.owner.schedule_tick()
        self.assertIsInstance(self.job,int)
        # Existing regression fixture binds a tiny private source tree.
        digest=patch.object(c,"SOURCE_DIGEST",regression.SOURCE_DIGEST)
        digest.start();self.addCleanup(digest.stop)
        argv=patch.object(d,"sandbox_argv",return_value=["fixed","fixture"])
        self.argv=argv.start();self.addCleanup(argv.stop)
        forbidden=patch.object(d,"cgroup_command",side_effect=AssertionError("NO_DISPATCH"))
        self.launch=forbidden.start();self.addCleanup(forbidden.stop)
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name).resolve()
        lock=root/"dauerbetrieb.lock";lock.touch(mode=0o600)
        queue=root/"queue.sqlite3"
        with closing(sqlite3.connect(queue)) as db,db:
            db.execute("CREATE TABLE jobs(name text,priority int,due int,state text)")
            db.executemany("INSERT INTO jobs VALUES (?,?,?,?)",
                [(name,0,int(time.time())+3600,"DONE") for name in w.REQUIRED_PRIORITY])
        self.window=w.TickWindow(_lock=lock,_queue=queue,_residual=lambda:None)
        self.addCleanup(self.window.close)
        with jotasks.db() as conn:conn.execute(j.FIXTURE_SCHEMA)
        self.assertIsNotNone(self.owner.claim(self.job,coordination=self.window))
        self.assertTrue(self.window.ready())
        self.clock=dict(now=self.f.clock,boot_now=5000)

    @contextmanager
    def transaction(self):
        with self.owner.lock,d.transaction(jotasks.db) as conn:yield conn

    def snapshot(self):
        with jotasks.db() as conn:
            return [conn.execute("SELECT * FROM "+name+" ORDER BY rowid").fetchall()
                    for name in ("jobs","project_development_jobs",
                    "project_development_permissions","project_development_audit")]

    def reserve(self):
        with self.transaction() as conn:
            self.intent=b.reserve(conn,self.owner,self.job,self.window,**self.clock)
        self.sample=c.Observation(self.intent,
            c.Process("5"*32,42,1234,17,99,(10,11,12,13)),
            "exact_held_bootstrap",self.clock["now"],self.clock["boot_now"],
            True,True,True,True,True,True)

    def observe(self):
        with self.transaction() as conn:
            return b.observe(conn,self.owner,self.intent,self.window,self.sample,**self.clock)

    def retire(self):
        with self.transaction() as conn:
            result=b.retire(conn,self.owner,self.intent,self.window,self.sample,**self.clock)
        self.assertFalse(result["authorizes_execution"])
        self.assertFalse(result["receipt_created"])
        return result

    def test_owner_binding_and_review_never_mutate_owner_rows(self):
        before=self.snapshot()
        self.reserve()
        self.assertEqual(self.intent.job,self.job)
        self.assertEqual(self.intent.unit,self.owner_unit())
        self.assertEqual(self.observe()["phase"],"OBSERVED")
        self.assertEqual(self.retire()["result"],"MATCH_REVIEW_ONLY")
        self.assertEqual(self.snapshot(),before)
        self.launch.assert_not_called()

    def owner_unit(self):
        with jotasks.db() as conn:
            return conn.execute("SELECT unit FROM project_development_jobs WHERE job_id=?",
                                (self.job,)).fetchone()[0]

    def test_missing_receipt_denies_reservation(self):
        with patch.object(evidence,"read",return_value=None):
            with self.assertRaisesRegex(ValueError,"SCHEDULE_OR_EVIDENCE"):self.reserve()
        with jotasks.db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM prelaunch_review_fixture").fetchone()[0],0)

    def test_revocation_after_observation_retires(self):
        self.reserve();self.observe()
        with self.transaction() as conn:
            conn.execute("UPDATE project_development_permissions SET revoke_pending=1")
        self.assertEqual(self.retire()["owner_result"],"OWNER_RECHECK_DENIED")

    def test_missing_start_audit_denies(self):
        with self.transaction() as conn:
            conn.execute("DELETE FROM project_development_audit WHERE event='start'")
        with self.assertRaisesRegex(ValueError,"RESERVATION_AUDIT"):self.reserve()

    def test_argv_change_retires(self):
        self.reserve();self.observe()
        self.argv.return_value=["fixed","changed"]
        self.assertEqual(self.retire()["owner_result"],"OWNER_RECHECK_DENIED")

    def test_resource_window_loss_retires(self):
        self.reserve();self.observe();self.window.close()
        self.assertEqual(self.retire()["owner_result"],"OWNER_RECHECK_DENIED")

    def test_resource_pressure_retires(self):
        self.reserve();self.observe()
        with patch.object(d.resource_gate,"reasons",return_value=("IO_PRESSURE",)):
            self.assertEqual(self.retire()["owner_result"],"OWNER_RECHECK_DENIED")

    def test_expired_review_not_renewed(self):
        self.reserve();self.observe()
        self.f.clock+=30
        self.clock=dict(now=self.f.clock,boot_now=5030)
        self.assertEqual(self.retire()["owner_result"],"OWNER_RECHECK_DENIED")

    def test_wrong_job_state_denies(self):
        with self.transaction() as conn:
            conn.execute("UPDATE jobs SET status='paused' WHERE id=?",(self.job,))
        with self.assertRaisesRegex(ValueError,"RESERVATION_INVALID"):self.reserve()

    def test_unrelated_intent_not_retired(self):
        self.reserve()
        wrong=replace(self.intent,argv="a"*64)
        with self.assertRaises(ValueError),self.transaction() as conn:
            b.observe(conn,self.owner,wrong,self.window,self.sample,**self.clock)
        self.assertEqual(self.observe()["phase"],"OBSERVED")

    def protected_record(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        parent=root/decision.DIRECTORY
        parent.mkdir(mode=0o700)
        path=parent/decision.FILENAME
        path.write_text(json.dumps(dict(schema=decision.SCHEMA,decision_id="a"*32,
            intent_digest=decision.digest(self.intent),observation_digest=decision.digest(self.sample),
            checked_at=self.clock["now"],checked_boot=self.clock["boot_now"],
            expires_at=self.intent.expires_at,expires_boot=self.intent.expires_boot,
            mode="review_only")))
        path.chmod(0o444)
        return root

    def test_protected_decision_with_existing_owner(self):
        before=self.snapshot()
        self.reserve();self.observe()
        root=self.protected_record()
        with self.transaction() as conn:
            result=b.retire_protected_fixture(conn,self.owner,self.intent,self.window,self.sample,
                                            run=root,uid=os.getuid(),**self.clock)
        self.assertEqual(result["result"],"MATCH_PROTECTED_REVIEW_ONLY")
        self.assertFalse(result["authorizes_execution"])
        self.assertEqual(self.snapshot(),before)
        self.launch.assert_not_called()

    def test_protected_decision_does_not_override_revocation(self):
        self.reserve();self.observe()
        root=self.protected_record()
        with self.transaction() as conn:
            conn.execute("UPDATE project_development_permissions SET revoke_pending=1")
            result=b.retire_protected_fixture(conn,self.owner,self.intent,self.window,self.sample,
                                            run=root,uid=os.getuid(),**self.clock)
        self.assertEqual(result["owner_result"],"OWNER_RECHECK_DENIED")
        self.assertFalse(result["authorizes_execution"])
        self.launch.assert_not_called()

    def test_existing_owner_and_journal_recovery_without_launch(self):
        self.reserve();self.observe()
        with self.transaction() as conn:
            self.assertEqual(j.recover(conn),1)
        with self.assertRaises(ValueError):self.retire()
        # Existing recovery would stop an exact unit; here no unit was started.
        with patch.object(d,"stop_unit") as stop:
            self.owner.recover()
            stop.assert_called_once_with(self.intent.unit)
        with jotasks.db() as conn:
            row=conn.execute("SELECT status,attempts,result FROM jobs WHERE id=?",
                             (self.job,)).fetchone()
            self.assertEqual(tuple(row),("cancelled",1,"RECOVERY_NO_REPLAY"))
        self.launch.assert_not_called()

    def signed_fixture(self):
        import subprocess
        import project_signed_review as signed
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name);key=root/"fixture.key"
        subprocess.run([signed.OPENSSL,"genpkey","-algorithm","ED25519","-out",str(key)],
                       check=True,capture_output=True,timeout=5)
        public=subprocess.check_output([signed.OPENSSL,"pkey","-in",str(key),"-pubout","-outform","DER"],timeout=5)
        gate=signed.FixtureChallenge(self.intent,self.sample,key=public,pin=signed.digest(public),
            boot=self.intent.boot,revoked=False,**self.clock)
        with self.transaction() as conn:
            b.register_signed_fixture(conn,self.owner,self.intent,self.window,gate,**self.clock)
        record=dict(schema=decision.SCHEMA,decision_id="a"*32,
            intent_digest=decision.digest(self.intent),observation_digest=decision.digest(self.sample),
            checked_at=self.clock["now"],checked_boot=self.clock["boot_now"],
            expires_at=self.intent.expires_at,expires_boot=self.intent.expires_boot,mode="review_only")
        value=dict(schema=signed.SCHEMA,challenge_sha256=signed.digest(gate.challenge),decision=record)
        msg=root/"message";msg.write_bytes(signed.DOMAIN+signed.encode(value))
        sig=subprocess.check_output([signed.OPENSSL,"pkeyutl","-sign","-inkey",str(key),
                                    "-rawin","-in",str(msg)],timeout=5)
        return gate,signed.encode({**value,"signature":sig.hex()})

    def test_signed_review_with_existing_owner(self):
        before=self.snapshot();self.reserve();self.observe()
        gate,raw=self.signed_fixture()
        with self.transaction() as conn:
            result=b.retire_signed_fixture(conn,self.owner,self.intent,self.window,self.sample,
                                            challenge=gate,raw=raw,**self.clock)
        self.assertEqual(result["result"],"MATCH_PROTECTED_REVIEW_ONLY")
        self.assertFalse(result["authorizes_execution"])
        self.assertEqual(self.snapshot(),before)
        self.launch.assert_not_called()

    def test_signed_review_never_overrides_owner_denial(self):
        self.reserve();self.observe();gate,raw=self.signed_fixture()
        with self.transaction() as conn:
            conn.execute("UPDATE project_development_permissions SET revoke_pending=1")
            result=b.retire_signed_fixture(conn,self.owner,self.intent,self.window,self.sample,
                                            challenge=gate,raw=raw,**self.clock)
        self.assertEqual(result["owner_result"],"OWNER_RECHECK_DENIED")
        self.assertFalse(result["authorizes_execution"])
        self.launch.assert_not_called()


if __name__=="__main__":
    unittest.main()
