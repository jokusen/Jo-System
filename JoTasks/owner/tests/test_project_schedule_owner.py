"""Existing owner, isolated SQLite and synthetic host evidence only."""
import json
import sqlite3
import unittest
from unittest.mock import patch
import jotasks
import project_development as d
import project_schedule as plan
import project_schedule_owner as scheduler
import project_resource_gate as resources
import test_project_regression as fixture_module

class ScheduleOwnerTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture_module.AdmissionTests("test_queue_is_typed_bounded_and_revocable")
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.f=self.fixture.fixture
        self.f.owner_stack.close()
        cfg=json.loads(self.f.config.read_text())
        self.begins=1000000
        self.clock=self.begins
        cfg["projects"]["alpha"]={"root":str(self.f.root),"routine":scheduler.PROFILE,
                                  "schedule":{"begins":self.begins,"slots":7}}
        self.f.config.write_text(json.dumps(cfg))
        self.f.start_owner()
        self.owner=jotasks._PROJECT_DEVELOPMENT
        for target,name,kwargs in (
            (scheduler,"now_epoch",{"side_effect":lambda:self.clock}),
            (scheduler,"trusted_host_evidence",{"side_effect":lambda:(True,"inactive",self.clock)}),
            (resources,"reasons",{"return_value":()})):
            p=patch.object(target,name,**kwargs);p.start();self.addCleanup(p.stop)

    def state(self):
        with jotasks.db() as c:
            return d.project_state(c,"alpha")

    def jobs(self):
        with jotasks.db() as c:
            return [tuple(x) for x in c.execute("SELECT id,status,attempts,source_ref FROM jobs ORDER BY id")]

    def test_default_no_evidence_no_activation_no_job(self):
        with patch.object(scheduler,"trusted_host_evidence",return_value=None):
            self.assertFalse(self.f.send("activate",self.f.operator,generation=0)["ok"])
            self.assertIsNone(self.owner.schedule_tick())
        self.assertEqual(self.state(),(0,0,""))
        self.assertEqual(self.jobs(),[])

    def test_one_slot_atomic_and_no_manual_bypass(self):
        self.assertIsNone(self.owner.schedule_tick())
        self.f.activate()
        self.assertFalse(self.f.queue()["ok"])
        job=self.owner.schedule_tick()
        self.assertIsInstance(job,int)
        self.assertIsNone(self.owner.schedule_tick())
        self.assertEqual(len(self.jobs()),1)
        self.assertTrue(self.jobs()[0][3].startswith(scheduler.PREFIX))
        self.clock+=plan.INTERVAL
        self.assertIsNone(self.owner.schedule_tick())

    def test_reopen_keeps_slot_consumed(self):
        self.f.activate()
        job=self.owner.schedule_tick()
        with patch.object(d,"sandbox_argv",return_value=["fixed"]):
            self.assertIsNotNone(self.owner.claim(job))
        with jotasks.db() as c:
            c.execute("UPDATE jobs SET status='done' WHERE id=?",(job,))
        self.f.owner_stack.close()
        self.f.start_owner()
        self.owner=jotasks._PROJECT_DEVELOPMENT
        self.assertIsNone(self.owner.schedule_tick())
        self.assertEqual(len(self.jobs()),1)
        self.clock+=3*plan.INTERVAL
        self.assertIsNotNone(self.owner.schedule_tick())
        self.assertEqual(len(self.jobs()),2)

    def test_expired_slot_cannot_claim(self):
        self.f.activate()
        job=self.owner.schedule_tick()
        self.clock+=plan.INTERVAL
        self.assertIsNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("cancelled",0))

    def test_stale_host_at_claim_waits_without_attempt(self):
        self.f.activate()
        job=self.owner.schedule_tick()
        with patch.object(scheduler,"trusted_host_evidence",return_value=(True,"inactive",self.clock-301)):
            self.assertIsNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("queued",0))
        with jotasks.db() as c:
            self.assertIsNone(c.execute("select unit from project_development_jobs").fetchone()[0])

    def test_revoke_cancels_and_prevents_tick(self):
        generation=self.f.activate()
        job=self.owner.schedule_tick()
        self.assertTrue(self.f.send("revoke",self.f.operator,generation=generation)["ok"])
        self.assertIsNone(self.owner.schedule_tick())
        self.assertIsNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("cancelled",0))

    def test_resource_denial_and_clock_regression(self):
        self.f.activate()
        self.clock+=2*plan.INTERVAL
        with patch.object(resources,"reasons",return_value=("IO_PRESSURE",)):
            self.assertIsNone(self.owner.schedule_tick())
        self.clock-=plan.INTERVAL
        self.assertIsNone(self.owner.schedule_tick())
        self.assertEqual(self.jobs(),[])
        self.clock+=plan.INTERVAL
        self.assertIsNotNone(self.owner.schedule_tick())

    def test_expiry_high_water_prevents_backwards_reopening(self):
        self.f.activate()
        self.clock+=7*plan.INTERVAL
        self.assertIsNone(self.owner.schedule_tick())
        self.clock-=plan.INTERVAL
        self.assertIsNone(self.owner.schedule_tick())
        self.assertEqual(self.jobs(),[])

    def test_audit_error_rolls_back_admission(self):
        self.f.activate()
        original=d.audit
        def fail(conn,now,key,generation,policy,event,outcome,job_id=None):
            if outcome=="schedule_allowed":
                raise sqlite3.OperationalError("synthetic")
            return original(conn,now,key,generation,policy,event,outcome,job_id)
        with patch.object(d,"audit",side_effect=fail):
            with self.assertRaises(sqlite3.Error):
                self.owner.schedule_tick()
        self.assertEqual(self.jobs(),[])
        self.assertTrue(self.owner.audit_blocked)
        self.assertIsNone(self.owner.schedule_tick())

    def test_missing_admission_audit_prevents_claim(self):
        self.f.activate()
        job=self.owner.schedule_tick()
        with jotasks.db() as c:
            c.execute("DELETE FROM project_development_audit WHERE job_id=? AND outcome='schedule_allowed'",(job,))
        self.assertIsNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("cancelled",0))
        with self.assertRaises(ValueError):
            self.owner.schedule_tick()

    def test_missing_slot_audit_prevents_claim(self):
        self.f.activate()
        job=self.owner.schedule_tick()
        with jotasks.db() as c:
            c.execute("DELETE FROM project_development_audit WHERE event='schedule_slot'")
        self.assertIsNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("cancelled",0))

    def test_missing_job_with_retained_receipt_never_recreates_slot(self):
        self.f.activate()
        job=self.owner.schedule_tick()
        with jotasks.db() as c:
            c.execute("DELETE FROM jobs WHERE id=?",(job,))
        with self.assertRaises(ValueError):
            self.owner.schedule_tick()
        self.assertEqual(self.jobs(),[])

    def test_config_binding_and_mobile_rejection(self):
        project=self.owner.configuration.projects["alpha"]
        self.assertNotEqual(project.digest(),d.Project.inspect(str(project.root),fixed_test=True,regression_test=True).digest())
        cfg=json.loads(self.f.config.read_text())
        cfg["mobile_operator_sha256"]="f"*64
        cfg["mobile_projects"]=["alpha"]
        self.f.config.write_text(json.dumps(cfg))
        with self.assertRaises(ValueError):
            d.load_config(self.f.config.parent,db_path=jotasks.DB)
