import os
import tempfile
import unittest
from pathlib import Path

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        os.environ['JOTASKS_DATA']=cls.tmp.name
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import jotasks
        cls.mod=jotasks
        jotasks.DATA=Path(cls.tmp.name)
        jotasks.DB=jotasks.DATA/'jobs.sqlite3'
        jotasks.CFG=Path(cls.tmp.name)/'config'
        jotasks.CONF=jotasks.CFG/'config.json'
        jotasks.BOOT=jotasks.CFG/'pairing-code.txt'
        jotasks.init()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_01_insert_and_execute(self):
        mod=self.mod
        job=mod.add_job('system','Testsystem',90)
        self.assertIsInstance(job,int)
        self.assertTrue(mod.run_next())
        row=[x for x in mod.list_jobs() if x['id']==job][0]
        self.assertEqual(row['status'],'done')
        self.assertIn('uptime',row['result'])

    def test_02_no_shell(self):
        with self.assertRaises(ValueError):
            self.mod.add_job('shell','touch /tmp/should-not-exist')

    def test_03_unique_github(self):
        mod=self.mod
        first=mod.add_job('gpu',origin='github',source_ref='github:123')
        second=mod.add_job('gpu',origin='github',source_ref='github:123')
        self.assertEqual(first,second)

    def test_04_repeat(self):
        mod=self.mod
        x=mod.add_job('disks',repeat_seconds=3600)
        while True:
            self.assertTrue(mod.run_next())
            r=[j for j in mod.list_jobs() if j['id']==x][0]
            if r['due'] > 0: break
        self.assertEqual(r['status'],'queued')
        self.assertGreater(r['due'],0)

    def test_05_invalid_priority(self):
        for v in (-1,101,'high',True):
            with self.assertRaises(ValueError):self.mod.add_job('gpu',priority=v)

    def test_06_jolight_smoke_is_allowlisted_and_static(self):
        from unittest.mock import patch
        mod=self.mod
        self.assertIn('jolight_cpu_smoke',mod.KINDS)
        with patch.object(mod,'cmd',return_value='119 passed') as check:
            self.assertEqual(mod.run_job('jolight_cpu_smoke'),'119 passed')
        args,kwargs=check.call_args
        self.assertEqual(args[0][0:3],['nice','-n','15'])
        self.assertEqual(kwargs['cwd'],'/home/jo-operator/JoStage/JoLightAI')
        self.assertTrue(kwargs['required_success'])
        self.assertEqual([v for v in args[0] if v.startswith('tests/')], ['tests/test_camera_observation.py', 'tests/test_vision_fusion.py', 'tests/test_vision_cpu_profiles.py'])

    def test_07_jolight_failure_is_reported_failed(self):
        from unittest.mock import patch
        mod=self.mod
        job=mod.add_job('jolight_cpu_smoke','Failure scenario test')
        with patch.object(mod,'run_job',side_effect=RuntimeError('CI test failed')):
            self.assertTrue(mod.run_next())
        row=next(r for r in mod.list_jobs() if r['id']==job)
        self.assertEqual(row['status'],'failed')
        self.assertIn('CI test failed',row['result'])

    def test_08_failed_recurring_job_stays_scheduled_and_visible(self):
        from unittest.mock import patch
        mod=self.mod
        job=mod.add_job('jolight_cpu_smoke','Recurring failure',repeat_seconds=86400)
        with patch.object(mod,'run_job',side_effect=RuntimeError('broken check')):
            self.assertTrue(mod.run_next())
        row=next(r for r in mod.list_jobs() if r['id']==job)
        self.assertEqual(row['status'],'queued')
        self.assertEqual(row['last_outcome'],'failed')
        self.assertEqual(row['repeat_seconds'],86400)
        self.assertGreater(row['due'],0)
        self.assertIn('broken check',row['result'])

    def test_09_sqlite_connections_close_after_context(self):
        mod=self.mod
        for _ in range(40):
            with mod.db() as conn:
                self.assertIsNotNone(conn.execute("SELECT COUNT(*) FROM jobs").fetchone())
            with self.assertRaises(self.mod.sqlite3.ProgrammingError):
                conn.execute("SELECT 1")

    def test_10_sqlite_connections_close_and_rollback_on_failure(self):
        mod=self.mod
        with self.assertRaisesRegex(RuntimeError, "stop"):
            with mod.db() as conn:
                conn.execute("INSERT INTO jobs(kind,title,priority,created) VALUES(?,?,?,?)",
                             ('system','rollback probe',5,mod.now()))
                raise RuntimeError("stop")
        with mod.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs WHERE title='rollback probe'").fetchone()[0],0)


    def test_11_recurring_history_keeps_two_distinct_runs(self):
        from unittest.mock import patch
        mod=self.mod
        job=mod.add_job('jolight_cpu_smoke','History integration',100,repeat_seconds=3600)
        with patch.object(mod,'run_job',return_value='32 passed in 1.33s'):
            self.assertTrue(mod.run_next())
            with mod.db() as conn:
                conn.execute("UPDATE jobs SET due=0 WHERE id=?", (job,))
            self.assertTrue(mod.run_next())
        with mod.db() as conn:
            rows=conn.execute("SELECT attempt,status,passed,duration_ms,provenance FROM job_runs WHERE job_id=? ORDER BY attempt",(job,)).fetchall()
        self.assertEqual([(r["attempt"],r["status"],r["passed"],r["duration_ms"]) for r in rows],
                         [(1,'done',32,1330),(2,'done',32,1330)])
        self.assertEqual([r["provenance"] for r in rows],['measured','measured'])

if __name__=='__main__':unittest.main()
