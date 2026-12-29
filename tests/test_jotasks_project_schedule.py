"""No scheduler execution: contract tests for the bounded plan."""
from dataclasses import replace
import unittest
from JoTasks import project_schedule as s

class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.p=s.Schedule("jotasks-offline",3,"a"*64,1000000,7)
        self.now=self.p.begins
        self.o=s.Observation(self.p.digest(),3,True,"a"*64,True,"inactive",
                            self.now,(),0,frozenset(),None,True)
    def plan(self,now=None,**kw):
        return s.preview(self.p,replace(self.o,**kw),self.now if now is None else now)
    def test_candidate_not_authority(self):
        v=self.plan()
        self.assertEqual(v["reason"],"candidate")
        self.assertFalse(v["authorizes_execution"])
        self.assertEqual(v["request_id"],self.p.request_id(0))
    def test_no_catchup(self):
        now=self.now+5*s.INTERVAL
        v=self.plan(now,checked_at=now)
        self.assertEqual((v["slot"],v["request_id"]),(5,self.p.request_id(5)))
    def test_same_slot_after_restart(self):
        self.assertEqual(self.plan(),self.plan(self.now+60))
        self.assertEqual(self.plan(consumed_ids=frozenset({self.p.request_id(0)}))["reason"],"slot_consumed")
    def test_one_open_job(self):
        self.assertEqual(self.plan(open_jobs=1)["reason"],"existing_open_job")
    def test_resource_wait(self):
        self.assertEqual(self.plan(resource_denials=("IO_PRESSURE",))["reason"],"resource_wait")
    def test_missing_stale_future_host(self):
        for kw in (dict(host_verified_stable=False),dict(rescue_state="active"),
                   dict(rescue_state="unknown"),dict(checked_at=self.now-301),
                   dict(checked_at=self.now+1)):
            self.assertEqual(self.plan(**kw)["reason"],"host_evidence_missing_or_stale")
    def test_exact_freshness_boundary(self):
        self.assertEqual(self.plan(checked_at=self.now-300)["reason"],"candidate")
    def test_approval_scope(self):
        for kw in (dict(active=False),dict(generation=4),dict(policy="b"*64),
                   dict(schedule_digest="0"*64),dict(audit_available=False)):
            self.assertEqual(self.plan(**kw)["reason"],"approval_missing_or_changed")
    def test_expiry(self):
        self.assertEqual(self.plan(self.now-1)["reason"],"not_started")
        self.assertEqual(self.plan(self.now+7*s.INTERVAL)["reason"],"expired")
    def test_invalid_schedule(self):
        for kw in (dict(slots=0),dict(slots=8),dict(slots=True),dict(generation=0),
                   dict(project="../bad"),dict(begins=s.MAX_EPOCH)):
            self.assertEqual(s.preview(replace(self.p,**kw),self.o,self.now)["reason"],"invalid_schedule")
    def test_invalid_observation(self):
        for kw in (dict(active=1),dict(open_jobs=-1),dict(checked_at=True),
                   dict(consumed_ids=set()),dict(last_observed_slot=7),
                   dict(resource_denials=("x"*65,)),dict(rescue_state="bad")):
            self.assertEqual(self.plan(**kw)["reason"],"invalid_observation")
    def test_history_and_clock_regression(self):
        self.assertEqual(self.plan(last_observed_slot=1)["reason"],"clock_regression")
        self.assertEqual(self.plan(consumed_ids=frozenset({self.p.request_id(2)}))["reason"],"clock_regression")
        self.assertEqual(self.plan(consumed_ids=frozenset({"0"*32}))["reason"],"invalid_history")
    def test_ids_bound_to_generation_policy_and_window(self):
        ids={self.p.request_id(i) for i in range(7)}
        self.assertEqual(len(ids),7)
        for kw in (dict(generation=4),dict(policy="b"*64),dict(begins=self.now+1),dict(slots=6)):
            self.assertNotIn(replace(self.p,**kw).request_id(0),ids)
    def test_invalid_request_slot(self):
        for i in (-1,7,True):
            with self.assertRaises(ValueError):self.p.request_id(i)
