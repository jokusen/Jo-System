"""Pure planning and bounded read-only queue fixtures."""
import unittest
from pathlib import Path
import tempfile
from JoTasks import resource_coordination as c

NOW=1000
def data(name="sha256/fixture",group="analyse",priority=4,due=900,state="CONTINUE",finished=950):
    return (name,group,priority,due,state,finished)
def short(status="queued",due=900,finished=None,matched=1):
    return (status,due,finished,matched)
class CoordinationTests(unittest.TestCase):
    def plan(self,d=(),t=(),running=0,reasons=()):
        out=c.plan(d,t,running,reasons,NOW)
        self.assertIs(out["authorizes_execution"],False)
        return out
    def test_running_work_never_interrupted(self):
        for d,r in (([data(state="RUNNING")],0),([],1)):
            self.assertEqual(self.plan(d,[short()],r,("IO_PRESSURE",))["preference"],"FINISH_CURRENT_TICK")
    def test_critical_due_not_delayed_by_optional_work(self):
        self.assertEqual(self.plan([data("nvme-reserve","nvme",0)],[short()],reasons=("LOW_DISK",))["preference"],"DATA_PRIORITY_CHECK")
    def test_pressure_delays_optional_recommendation(self):
        self.assertEqual(self.plan([data()],[short()],reasons=("IO_PRESSURE",))["preference"],"WAIT_FOR_RESOURCES")
    def test_alternate_after_completed_work(self):
        self.assertEqual(self.plan([data()],[short()])["preference"],"SHORT_CHECK_WINDOW")
        self.assertEqual(self.plan([data()],[short(),short("done",finished=960)])["preference"],"DATA_TICK_WINDOW")
        self.assertEqual(self.plan([data(finished=970)],[short(),short("done",finished=960)])["preference"],"SHORT_CHECK_WINDOW")
    def test_unmatched_completion_does_not_change_preference(self):
        r=self.plan([data()],[short(),short("done",finished=960,matched=0)])
        self.assertEqual(r["preference"],"SHORT_CHECK_WINDOW")
        r=self.plan([data()],[short(),short("done",finished=960,matched=1)])
        self.assertEqual(r["preference"],"DATA_TICK_WINDOW")
    def test_unmatched_and_waiting_not_ready(self):
        r=self.plan([data(state="WAIT_APPROVAL"),data("inhalt/fixture",state="WAIT_RESOURCES")],[short(matched=0)])
        self.assertEqual((r["data_due"],r["short_due"],r["data_wait_resources"]),(0,0,1))
        self.assertEqual(r["preference"],"NO_READY_WORK_OBSERVED")
    def test_non_analysis_data_not_relabelled(self):
        r=self.plan([data("dubletten-ausfuehrung","none",3)],[])
        self.assertEqual(r["analysis_due"],0)
        self.assertEqual(r["preference"],"DATA_TICK_WINDOW")
    def test_invalid_or_future_observation_rejected(self):
        for rows in ([data(),data()],[data(finished=NOW+1)],[data(state="unknown")],[data(priority=True)]):
            with self.assertRaises(ValueError):self.plan(rows)
        with self.assertRaises(ValueError):self.plan(t=[short(matched=2)])
        with self.assertRaises(ValueError):self.plan(d=[data()]*257)
    def test_invalid_shapes_and_huge_numbers_fail_closed(self):
        for d,t,r in [
            ([data(state=[])], [], 0),
            ([data(due=10**400)], [], 0),
            ([['short']], [], 0),
            ([], [short(status={})], 0),
            ([], [short(status='running')], 0),
            (None, [], 0),
        ]:
            with self.subTest(d=d,t=t,r=r):
                with self.assertRaises(ValueError):
                    self.plan(d,t,r)

    def test_cli_uses_explicit_snapshot_without_mutation(self):
        import json
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"queue.json"
            payload=dict(data=[data()],tasks=[short()],tasks_running=0,
                         reasons=[],now=NOW)
            p.write_text(json.dumps(payload))
            before=p.read_bytes()
            result=subprocess.run([sys.executable,'-B','-m','JoTasks.resource_coordination',
                                   str(p)],capture_output=True,text=True,check=True)
            out=json.loads(result.stdout)
            self.assertEqual(out['preference'],'SHORT_CHECK_WINDOW')
            self.assertIs(out['authorizes_execution'],False)
            self.assertNotIn('sha256/fixture',result.stdout)
            self.assertEqual(p.read_bytes(),before)
            self.assertEqual(list(Path(tmp).iterdir()),[p])

    def test_cli_invalid_or_oversized_is_unknown(self):
        import json
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"queue.json"
            for value in ('{}','{'*300000,'{"now": NaN}'):
                p.write_text(value)
                result=subprocess.run([sys.executable,'-B','-m','JoTasks.resource_coordination',
                                      str(p)],capture_output=True,text=True)
                self.assertEqual(result.returncode,2)
                self.assertEqual(json.loads(result.stdout),c.unknown())
