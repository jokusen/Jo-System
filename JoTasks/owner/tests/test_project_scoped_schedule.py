"""Actual owner integration against isolated DB; root receipts are fixtures."""
import json
import unittest
from unittest.mock import patch
import jotasks
import project_development as d
import project_schedule as plan
import project_schedule_owner as scheduler
import project_scoped_evidence as e
import test_project_schedule_owner as legacy

class ScopedScheduleTests(legacy.ScheduleOwnerTests):
    def setUp(self):
        super().setUp()
        self.f.owner_stack.close()
        cfg=json.loads(self.f.config.read_text())
        cfg["projects"]["alpha"]["routine"]=e.PROFILE
        self.f.config.write_text(json.dumps(cfg))
        self.f.start_owner()
        self.owner=jotasks._PROJECT_DEVELOPMENT
        p=patch.object(e,"read",side_effect=lambda key,generation,policy:self.clock)
        self.scoped_read=p.start()
        self.addCleanup(p.stop)
        pin=patch.object(scheduler.pinned_launcher,"available",return_value=True)
        pin.start();self.addCleanup(pin.stop)

    def test_missing_pinned_launcher_blocks_even_positive_receipt(self):
        with patch.object(scheduler.pinned_launcher,"available",return_value=False):
            self.assertFalse(self.f.send("activate",self.f.operator,generation=0)["ok"])
            self.assertIsNone(self.owner.schedule_tick())
        self.f.activate()
        job=self.owner.schedule_tick()
        with patch.object(scheduler.pinned_launcher,"available",return_value=False):
            self.assertIsNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("queued",0))


    def test_default_no_evidence_no_activation_no_job(self):
        # Even a green legacy host receipt cannot authorize a scoped schedule.
        with patch.object(e,"read",return_value=None):
            self.assertFalse(self.f.send("activate",self.f.operator,generation=0)["ok"])
            self.assertIsNone(self.owner.schedule_tick())
        self.assertEqual(self.state(),(0,0,""))
        self.assertEqual(self.jobs(),[])

    def test_stale_host_at_claim_waits_without_attempt(self):
        self.f.activate()
        job=self.owner.schedule_tick()
        with patch.object(e,"read",return_value=self.clock-61):
            self.assertIsNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("queued",0))
        with jotasks.db() as c:
            self.assertIsNone(c.execute("select unit from project_development_jobs").fetchone()[0])

    def test_scoped_profile_is_separate_and_legacy_reader_not_used(self):
        project=self.owner.configuration.projects["alpha"]
        self.assertTrue(project.parallel)
        old=d.Project.inspect(str(project.root),fixed_test=True,regression_test=True,schedule=project.schedule)
        self.assertNotEqual(project.digest(),old.digest())
        with patch.object(scheduler,"trusted_host_evidence",side_effect=AssertionError("LEGACY_READ")):
            generation=self.f.activate()
            self.assertEqual(self.scoped_read.call_args.args,("alpha",generation,project.digest()))
            self.assertIsNotNone(self.owner.schedule_tick())

    def test_expired_evidence_after_sandbox_binding_defers_zero_attempt(self):
        self.f.activate()
        job=self.owner.schedule_tick()
        with patch.object(e,"read",side_effect=[self.clock,None]),patch.object(d,"sandbox_argv",return_value=["fixed"]):
            self.assertIsNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("queued",0))
        with jotasks.db() as c:
            self.assertIsNone(c.execute("select unit from project_development_jobs").fetchone()[0])
            c.execute("UPDATE jobs SET due=0 WHERE id=?",(job,))
        with patch.object(d,"sandbox_argv",return_value=["fixed"]):
            self.assertIsNotNone(self.owner.claim(job))
        self.assertEqual(self.jobs()[0][1:3],("running",1))

    def test_scope_config_not_available_for_manual_work(self):
        cfg=json.loads(self.f.config.read_text())
        del cfg["projects"]["alpha"]["schedule"]
        self.f.config.write_text(json.dumps(cfg))
        with self.assertRaises(ValueError):d.load_config(self.f.config.parent,db_path=jotasks.DB)

    def test_legacy_scope_cannot_consume_scoped_evidence(self):
        project=self.owner.configuration.projects["alpha"]
        old=d.Project.inspect(str(project.root),fixed_test=True,regression_test=True,schedule=project.schedule)
        with patch.object(scheduler,"trusted_host_evidence",return_value=None),patch.object(e,"read",return_value=self.clock) as read:
            self.assertIsNone(scheduler.admission_evidence("alpha",old,1,old.digest(),self.clock))
            read.assert_not_called()
