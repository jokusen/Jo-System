"""Pure planning and bounded read-only queue fixtures."""
import unittest
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch
import resource_coordination as c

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
    def test_readonly_query_and_missing_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"queue.db"
            with sqlite3.connect(p) as db:db.execute("create table jobs (value integer)")
            self.assertEqual(c.query(p,[("select * from jobs",())]),[[]])
            with self.assertRaises(sqlite3.Error):c.query(p,[("insert into jobs values (1)",())])
            with patch.object(c,"DATA_DB",p.with_name("missing")):
                self.assertEqual(c.read(),c.unknown())


class CoordinationStoredCompletionTests(unittest.TestCase):
    def test_actual_owner_completion_timestamp_is_normalized_at_read_boundary(self):
        import project_development as owner
        import project_regression as regression
        import project_resource_gate as gate
        with tempfile.TemporaryDirectory() as tmp:
            data_path, tasks_path = Path(tmp)/'data.db', Path(tmp)/'tasks.db'
            with sqlite3.connect(data_path) as db:
                db.execute('CREATE TABLE jobs (name,group_name,priority,due,state,last_finished)')
                db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?)',data())
            with sqlite3.connect(tasks_path) as db:
                db.execute('CREATE TABLE jobs (id INTEGER PRIMARY KEY,status,due,finished TEXT,attempts,kind,origin,source_ref,last_outcome,result)')
                db.execute('CREATE TABLE project_development_jobs (job_id,project,generation,policy,case_name,input_value)')
                db.execute('CREATE TABLE project_development_permissions (project,active,revoke_pending,generation,policy)')
                db.execute("INSERT INTO project_development_permissions VALUES ('fixture',1,0,1,'policy')")
                for jid in range(1,5):
                    db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (jid,'queued',900,None,int(jid!=1),owner.KIND,owner.ORIGIN,'project-schedule-v1:'+str(jid),None,None))
                    db.execute('INSERT INTO project_development_jobs VALUES (?,?,?,?,?,?)',
                        (jid,'fixture',1,'policy',regression.CASE,None))
                for jid,status,stamp in ((2,'done','1970-01-01T00:16:00+00:00'),
                        (3,'failed','1970-01-01T00:16:10+00:00'),
                        (4,'cancelled','1970-01-01T00:16:20+00:00')):
                    owner.finish(db,lambda stamp=stamp:stamp,jid,status,'FIXTURE')
            raw_before=tasks_path.read_bytes()
            with patch.object(c,'DATA_DB',data_path), patch.object(c,'TASK_DB',tasks_path), \
                    patch.object(gate,'reasons',return_value=()), patch.object(c.time,'time',return_value=NOW):
                report=c.read()
                self.assertEqual(report['preference'],'DATA_TICK_WINDOW')
                self.assertEqual(report['short_due'],1)
                self.assertFalse(report['authorizes_execution'])
                self.assertEqual(tasks_path.read_bytes(),raw_before)
                for invalid in ('1970-01-01T00:16:00','garbage','1970-01-01T00:17:00+00:00'):
                    with sqlite3.connect(tasks_path) as db:
                        db.execute('UPDATE jobs SET finished=? WHERE id=2',(invalid,))
                    self.assertEqual(c.read(),c.unknown())
