"""Actual owner post-reservation tests with isolated SQLite and mock dispatch."""
import unittest
from unittest.mock import patch
import jotasks
import project_development as d
import project_schedule_owner as scheduler
import project_scoped_evidence as e
import test_project_scoped_schedule as fixture

class StartTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ScopedScheduleTests("test_default_no_evidence_no_activation_no_job")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.owner=self.f.owner
        self.f.f.activate()
        self.job=self.owner.schedule_tick()
        self.args=["fixed"]
    def reserve(self):
        with patch.object(d,"sandbox_argv",return_value=self.args):
            return self.owner.claim(self.job)
    def result(self):
        with jotasks.db() as c:
            return tuple(c.execute("select status,attempts,result from jobs where id=?",(self.job,)).fetchone())
    def test_exact_intent_and_fresh_gates(self):
        key,gen,policy,unit,argv=self.reserve()
        with patch.object(d,"sandbox_argv",return_value=self.args):
            self.assertTrue(self.owner._parallel_start_check(self.job,key,gen,policy,unit,argv))
        self.assertEqual(self.result()[:2],("running",1))
    def test_lost_receipt_denies_after_reservation_without_dispatch(self):
        key,gen,policy,unit,argv=self.reserve()
        with patch.object(e,"read",return_value=None),patch.object(d,"stop_unit") as stop:
            self.assertFalse(self.owner._parallel_start_check(self.job,key,gen,policy,unit,argv))
            stop.assert_called_once_with(unit)
        self.assertEqual(self.result(),("cancelled",1,"PARALLEL_START_DENIED"))
        self.assertIsNone(self.owner.schedule_tick())
    def test_argv_drift_denied(self):
        key,gen,policy,unit,argv=self.reserve()
        with patch.object(d,"sandbox_argv",return_value=["different"]),patch.object(d,"stop_unit"):
            self.assertFalse(self.owner._parallel_start_check(self.job,key,gen,policy,unit,argv))
        self.assertEqual(self.result()[:2],("cancelled",1))
    def test_resource_change_denied(self):
        key,gen,policy,unit,argv=self.reserve()
        with patch.object(d.resource_gate,"reasons",return_value=("IO_PRESSURE",)),patch.object(d,"stop_unit"):
            self.assertFalse(self.owner._parallel_start_check(self.job,key,gen,policy,unit,argv))
        self.assertEqual(self.result()[:2],("cancelled",1))
    def test_intent_drift_not_dispatched(self):
        key,gen,policy,unit,argv=self.reserve()
        with self.assertRaises(ValueError):
            self.owner._parallel_start_check(self.job,key,gen,policy,"wrong",argv)
    def test_real_run_path_never_dispatches_after_denial(self):
        started=self.reserve()
        with patch.object(self.owner,"claim",return_value=started),patch.object(e,"read",return_value=None),patch.object(d,"stop_unit"),patch.object(d,"cgroup_command") as launch:
            self.owner.run(self.job)
            launch.assert_not_called()
        self.assertEqual(self.result()[:2],("cancelled",1))
        self.assertEqual(self.owner.active,{})

    def test_resource_loss_during_binding_waits_without_attempt(self):
        state=[]
        def bind(*args,**kwargs):
            state.append("IO_PRESSURE")
            return self.args
        with patch.object(d.resource_gate,"reasons",side_effect=lambda:tuple(state)), \
             patch.object(d,"sandbox_argv",side_effect=bind):
            self.assertIsNone(self.owner.claim(self.job))
        self.assertEqual(self.result()[:2],("queued",0))
        with jotasks.db() as c:
            self.assertIsNone(c.execute("SELECT unit FROM project_development_jobs WHERE job_id=?",(self.job,)).fetchone()[0])
            self.assertEqual(c.execute("SELECT outcome FROM project_development_audit WHERE event='resource_defer' AND job_id=?",(self.job,)).fetchone()[0],"IO_PRESSURE")

    def test_resource_loss_during_final_binding_denies_dispatch(self):
        key,gen,policy,unit,argv=self.reserve()
        state=[]
        def bind(*args,**kwargs):
            state.append("IO_PRESSURE")
            return self.args
        with patch.object(d.resource_gate,"reasons",side_effect=lambda:tuple(state)), \
             patch.object(d,"sandbox_argv",side_effect=bind),patch.object(d,"stop_unit") as stop:
            self.assertFalse(self.owner._parallel_start_check(self.job,key,gen,policy,unit,argv))
        stop.assert_called_once_with(unit)
        self.assertEqual(self.result(),("cancelled",1,"PARALLEL_START_DENIED"))
