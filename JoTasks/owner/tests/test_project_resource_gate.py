"""Restrictive gate and actual owner/queue tests with disposable databases."""
import unittest
from unittest.mock import patch
import project_resource_gate as gate
import host_observation as obs
import project_development as development
import project_regression as reg
import jotasks
import test_project_regression as fixture_module


class GateTests(unittest.TestCase):
    def observation(self, **kw):
        fields=dict(ram=8192, free=40000, memory=0.1, io=0.2, swap=100,
                    archive="archive_work_pending")
        fields.update(kw)
        return obs.observation(**fields)

    def test_quiet_is_no_additional_denial_not_authority(self):
        with patch.object(gate,"read_linux_snapshot"),patch.object(obs,"read_observation",return_value=self.observation()):
            self.assertEqual(gate.reasons(),())

    def test_resource_reasons(self):
        for fields, reason in (({"free":0},"LOW_DISK"),({"ram":0},"LOW_RAM"),
            ({"memory":2},"MEMORY_PRESSURE"),({"io":6},"IO_PRESSURE"),
            ({"archive":"archive_running"},"ARCHIVE_RUNNING"),
            ({"archive":"unknown"},"JODATA_UNKNOWN"),({"free":None},"MEASUREMENTS_UNKNOWN")):
            with self.subTest(reason=reason),patch.object(gate,"read_linux_snapshot"),patch.object(obs,"read_observation",return_value=self.observation(**fields)):
                self.assertIn(reason,gate.reasons())

    def test_failed_or_invalid_observation_fails_closed(self):
        with patch.object(gate,"read_linux_snapshot",side_effect=OSError):
            self.assertEqual(gate.reasons(),(gate.UNKNOWN,))
        with patch.object(gate,"read_linux_snapshot"),patch.object(obs,"read_observation",return_value={"advice":"local"}):
            self.assertEqual(gate.reasons(),(gate.UNKNOWN,))


class OwnerGateTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture_module.AdmissionTests("test_queue_is_typed_bounded_and_revocable")
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.f=self.fixture.fixture
        self.owner=jotasks._PROJECT_DEVELOPMENT
        self.f.activate()

    def queue(self):
        return self.f.queue()["result"]["job_id"]

    def row(self,jid):
        with jotasks.db() as c:
            return tuple(c.execute("select j.status,j.attempts,j.due,p.unit,p.retry_id from jobs j join project_development_jobs p on p.job_id=j.id where j.id=?",(jid,)).fetchone())

    def test_defer_preserves_unconsumed_job_and_allows_later_claim(self):
        jid=self.queue()
        with patch.object(development.time,"time",return_value=1000),patch.object(gate,"reasons",return_value=("LOW_DISK",)),patch.object(development,"sandbox_argv") as argv:
            self.assertTrue(jotasks.run_next())
            argv.assert_not_called()
        self.assertEqual(self.row(jid),("queued",0,1060,None,None))
        with patch.object(development.time,"time",return_value=1020),patch.object(gate,"reasons") as read:
            self.assertIsNone(self.owner.claim(jid))
            read.assert_not_called()
        with patch.object(development.time,"time",return_value=1060),patch.object(gate,"reasons",return_value=()),patch.object(development,"sandbox_argv",return_value=["fixed"]):
            self.assertIsNotNone(self.owner.claim(jid))
        self.assertEqual(self.row(jid)[:2],("running",1))

    def test_repeated_wait_is_not_repeated_audit_or_attempt(self):
        jid=self.queue()
        for clock in (1000,1060,1120):
            with patch.object(development.time,"time",return_value=clock),patch.object(gate,"reasons",return_value=("IO_PRESSURE",)):
                self.assertIsNone(self.owner.claim(jid))
        self.assertEqual(self.row(jid),("queued",0,1180,None,None))
        self.assertEqual([(r["event"],r["outcome"]) for r in self.f.entries() if r["event"]=="resource_defer"],[("resource_defer","IO_PRESSURE")])

    def test_changed_reason_recorded_and_other_job_can_be_selected(self):
        first=self.queue(); second=self.queue()
        with patch.object(development.time,"time",return_value=1000),patch.object(gate,"reasons",return_value=("LOW_RAM",)):
            self.assertTrue(jotasks.run_next())
            self.assertTrue(jotasks.run_next())
            self.assertFalse(jotasks.run_next())
        self.assertEqual(self.row(first)[:3],("queued",0,1060))
        self.assertEqual(self.row(second)[:3],("queued",0,1060))
        with patch.object(development.time,"time",return_value=1060),patch.object(gate,"reasons",return_value=("IO_PRESSURE",)):
            self.assertIsNone(self.owner.claim(first))
        self.assertEqual([r["outcome"] for r in self.f.entries() if r["job_id"]==first and r["event"]=="resource_defer"],["LOW_RAM","IO_PRESSURE"])

    def test_revoke_cancels_waiting_job_even_when_resources_unavailable(self):
        jid=self.queue()
        with patch.object(development.time,"time",return_value=1000),patch.object(gate,"reasons",return_value=("JODATA_UNKNOWN",)):
            self.assertIsNone(self.owner.claim(jid))
        self.assertTrue(self.f.send("revoke",self.f.operator,generation=1)["ok"])
        self.assertEqual(self.row(jid)[:2],("cancelled",0))
        with patch.object(gate,"reasons",return_value=()),patch.object(development,"sandbox_argv") as argv:
            self.assertIsNone(self.owner.claim(jid))
            argv.assert_not_called()

    def test_source_denial_precedes_resource_wait(self):
        jid=self.queue()
        (self.f.root/"sample.py").write_text("changed")
        with patch.object(gate,"reasons") as resource:
            self.assertIsNone(self.owner.claim(jid))
            resource.assert_not_called()
        self.assertEqual(self.row(jid)[:2],("cancelled",0))

    def test_gate_version_changes_scope_binding(self):
        p=self.owner.configuration.projects["alpha"]
        before=p.digest()
        with patch.object(gate,"WAIT_SECONDS",61):
            self.assertNotEqual(p.digest(),before)
