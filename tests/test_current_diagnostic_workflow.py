"""Existing JoTasks workflow via a synthetic sole-owner SQLite transaction."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from JoTasks import jocontrol_workflow as wf


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"test.sqlite"
        self.calls=[]
        self.at=0
        with self.db() as c:
            c.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY,kind TEXT,status TEXT,
                       attempts INTEGER,repeat_seconds INTEGER,source_ref TEXT,
                       last_outcome TEXT,finished TEXT,result TEXT,github_synced INTEGER)""")
            wf.create_schema(c)

    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def now(self):
        self.at+=1
        return str(self.at)

    def start(self,kind=wf.KIND,*,attempts=1,repeat=0,prepare=True):
        with self.db() as c:
            c.execute("INSERT INTO jobs VALUES (1,?,'running',?,?,?,NULL,NULL,NULL,0)",
                      (kind,attempts,repeat,"github:1"))
            if prepare:
                wf.prepare(c,1,self.now())

    def good(self,argv,**kwargs):
        self.assertEqual(kwargs,{"timeout":6,"required_success":True})
        self.calls.append(tuple(argv))
        outputs={"uptime":"up 1 day","free":"total used free\nMem: 10Gi 1Gi 9Gi",
                 "uname":"6.1.0-generic","systemctl":"active",
                 "ss":"State Recv-Q Send-Q Local Address:Port Peer Address:Port\nLISTEN 0 128 127.0.0.1:1234",
                 "df":"Filesystem Size Used Avail Use% Mounted on\n/dev/test 1G 1M 990M 1% /"}
        return "$ "+" ".join(argv)+"\nExit 0\n"+outputs[argv[0]]+"\n"

    def states(self):
        with self.db() as c:
            return (c.execute("SELECT state FROM jocontrol_runs WHERE job_id=1").fetchone()[0],
                    [r[0] for r in c.execute("SELECT state FROM jocontrol_steps ORDER BY step_index")])

    def execute(self,fn=None):
        return json.loads(wf.execute(self.db,1,fn or self.good,self.now))

    def finalize(self):
        with self.db() as c:
            wf.finalize(c,1,self.now())
            c.execute("UPDATE jobs SET status='done' WHERE id=1")

    def test_legacy_preflight_reuses_fixed_checks_and_redacts_raw(self):
        from JoTasks import autopilot_v1 as ap, control
        report=json.loads(ap.run_preflight(self.good))
        self.assertEqual(self.calls,[a for _,commands in wf.STEPS[:2] for a in commands])
        self.assertEqual(control.WORKFLOW_KINDS,frozenset(wf.WORKFLOW_KINDS))
        self.assertEqual(report["summary"],{"verified":7,"total":7})
        self.assertNotIn("127.0.0.1",json.dumps(report))
        self.assertNotIn("6.1.0-generic",json.dumps(report))
        self.assertEqual(report["hardware_action"],"NONE")

    def test_legacy_preflight_bad_service_is_not_success(self):
        from JoTasks import autopilot_v1 as ap
        def bad(argv,**kwargs):
            result=self.good(argv,**kwargs)
            return result.replace("Exit 0\nactive","Exit 0\ninactive") if argv[0]=="systemctl" else result
        with self.assertRaises(ap.PreflightFailure):
            ap.run_preflight(bad)
        self.assertEqual(len(self.calls),4)

    def test_exact_three_plans_and_no_private_raw_output(self):
        self.assertEqual(set(wf.WORKFLOW_KINDS),{"safe_system_overview_v1","safe_service_health_v1","safe_root_capacity_v1"})
        self.start()
        report=self.execute()
        self.assertEqual(self.calls,[a for _,commands in wf.STEPS for a in commands])
        self.assertEqual(report["summary"],{"verified":3,"total":3})
        self.assertEqual(report["hardware_action"],"NONE")
        self.assertNotIn("127.0.0.1",json.dumps(report))
        self.assertNotIn("/dev/test",json.dumps(report))
        self.assertEqual(self.states(),("verified",["verified"]*3))
        self.finalize()
        self.assertEqual(self.states(),("done",["done"]*3))

    def test_service_plan_exact_commands(self):
        self.start(wf.SERVICE_KIND)
        report=self.execute()
        self.assertEqual(self.calls,list(wf.SERVICE_STEPS[0][1]))
        self.assertEqual(report["summary"],{"verified":1,"total":1})

    def test_capacity_plan_only_system_and_root(self):
        self.start(wf.CAPACITY_KIND)
        self.execute()
        self.assertEqual(self.calls,list(wf.STEPS[0][1])+list(wf.STEPS[2][1]))

    def test_failure_does_not_execute_later_steps(self):
        self.start()
        def bad(argv,**kwargs):
            if argv[0]=="systemctl":
                raise RuntimeError("private message")
            return self.good(argv,**kwargs)
        with self.assertRaises(wf.WorkflowFailure) as ctx:
            self.execute(bad)
        self.assertNotIn("private message",str(ctx.exception))
        self.assertEqual(self.states(),("failed",["verified","failed","blocked"]))

    def test_parent_cancelled_mid_step_stops_later_commands(self):
        self.start()
        def cancel(argv,**kwargs):
            result=self.good(argv,**kwargs)
            with self.db() as c:
                c.execute("UPDATE jobs SET status='cancelled' WHERE id=1")
            return result
        with self.assertRaises(wf.WorkflowFailure):
            self.execute(cancel)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.states(),("blocked",["blocked"]*3))

    def test_replay_never_mutates_completed_history(self):
        self.start()
        self.execute()
        self.finalize()
        before=self.states()
        count=len(self.calls)
        with self.assertRaises(wf.WorkflowFailure):
            self.execute()
        self.assertEqual(self.states(),before)
        self.assertEqual(len(self.calls),count)

    def test_replay_after_verified_but_not_finalized_cannot_mutate(self):
        self.start()
        self.execute()
        before=self.states()
        count=len(self.calls)
        with self.assertRaises(wf.WorkflowFailure):
            self.execute()
        self.assertEqual(self.states(),before)
        self.assertEqual(len(self.calls),count)

    def test_duplicate_execution_inside_callback_refused_without_damage(self):
        self.start()
        tried=False
        def nested(argv,**kwargs):
            nonlocal tried
            if not tried:
                tried=True
                with self.assertRaises(wf.WorkflowFailure):
                    self.execute()
            return self.good(argv,**kwargs)
        self.execute(nested)
        self.assertEqual(len(self.calls),8)
        self.finalize()
        self.assertEqual(self.states(),("done",["done"]*3))

    def test_bad_evidence_cannot_be_finalized(self):
        self.start()
        self.execute()
        with self.db() as c:
            c.execute("UPDATE jocontrol_steps SET evidence_json='{}' WHERE step_index=0")
        with self.assertRaises(wf.WorkflowFailure):
            self.finalize()
        self.assertEqual(self.states(),("verified",["verified"]*3))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT status FROM jobs").fetchone()[0],"running")

    def test_crash_and_recovery_never_replay(self):
        self.start()
        def crash(argv,**kwargs):
            self.good(argv,**kwargs)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.execute(crash)
        with self.db() as c:
            wf.recover_abandoned(c,self.now())
        self.assertEqual(self.states(),("blocked",["blocked"]*3))
        with self.assertRaises(wf.WorkflowFailure):
            self.execute()
        self.assertEqual(len(self.calls),1)

    def test_plan_changed_midrun_rejected(self):
        self.start()
        def change(argv,**kwargs):
            result=self.good(argv,**kwargs)
            with self.db() as c:
                c.execute("UPDATE jocontrol_runs SET plan_sha256='bad'")
            return result
        with self.assertRaises(wf.WorkflowFailure):
            self.execute(change)
        self.assertEqual(len(self.calls),1)

    def test_invalid_claim_repeat_and_attempt(self):
        for attempts,repeat in ((2,0),(1,86400)):
            with self.subTest(attempts=attempts,repeat=repeat),self.assertRaises(wf.WorkflowFailure):
                self.start(attempts=attempts,repeat=repeat)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM jocontrol_runs").fetchone()[0],0)

    def test_sqlite_error_is_not_normal_device_failure(self):
        self.start()
        def err(argv,**kwargs):
            raise sqlite3.OperationalError("uncertain transaction")
        with self.assertRaises(sqlite3.Error):
            self.execute(err)
        self.assertEqual(self.states()[0],"running")

if __name__=="__main__":
    unittest.main()
