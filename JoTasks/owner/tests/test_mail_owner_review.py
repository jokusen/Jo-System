"""Review fixes checked only with synthetic requests, clocks and SQLite."""
import json,os,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
import control,jocontrol_tasks,jocontrol_trends,organizer_policy,organizer_risk_gate,run_history,resource_coordination

class MailOwnerReviewTests(unittest.TestCase):
    def test_skip_only_run_is_not_recovered(self):
        base={'provenance':'measured','git_revision':'a'*40,'suite_signature':'b'*64,'duration_ms':1000,'errors':0,'skipped':0,'passed':31,'failed':1,'status':'failed','id':1}
        latest=base|{'id':2,'status':'done','passed':0,'failed':0,'skipped':32}
        self.assertNotEqual(jocontrol_trends.summarize([latest,base])['state'],'recovered')
        self.assertEqual(jocontrol_trends.summarize([latest|{'passed':32,'skipped':0},base])['state'],'recovered')
    def test_null_origin_excluded_consistently(self):
        with sqlite3.connect(':memory:') as c:
            c.execute('CREATE TABLE jobs (origin,status,source_ref,github_synced)')
            c.executemany('INSERT INTO jobs VALUES (?,?,?,?)',[(None,'done','github:1',0),('local','done','github:2',0),('github','done','github:3',0)])
            self.assertEqual(c.execute('SELECT '+jocontrol_tasks.LEGACY_SYNC_STATE_SQL+' FROM jobs j').fetchall(),[(None,),(None,),('unsent',)])
    def test_eighty_emoji_forward_under_wire_limit(self):
        sock=MagicMock();conn=sock.return_value.__enter__.return_value
        conn.makefile.return_value.__enter__.return_value.readline.return_value=b'{"ok":true,"id":1}\n'
        with patch.object(control.socket,'socket',sock):
            self.assertEqual(control.forward('system','😀'*80,50,0,origin='jocontrol',source_ref='jocontrol:'+'a'*32),1)
        wire=conn.sendall.call_args.args[0];self.assertLessEqual(len(wire),1024);self.assertEqual(json.loads(wire)['title'],'😀'*80)
    def test_close_variants_require_physical_review(self):
        for variant in ('Ventil schließen','Ventil schliessen','VENTIL SCHLIESSEN','Ventil SCHLIEẞEN'):
            with self.subTest(variant=variant):
                self.assertIn('PHYSICAL_DEVICE_OR_ENERGY_CONTROL',organizer_risk_gate.review_risks(variant).categories)
    def test_dotless_project_name_returns_structured_advice(self):
        result=organizer_policy.hybrid_advice('Jolıght: Testcode prüfen')
        self.assertFalse(result.can_dispatch)
    def test_long_pytest_duration_is_not_replaced_by_earlier_success(self):
        result=run_history.parse_result('32 passed in 1.00s\n1 failed, 31 passed in 61.00s (0:01:01)\n')
        self.assertEqual((result['passed'],result['failed'],result['duration_ms']),(31,1,61000))
    def test_unmatched_completed_job_cannot_bias_scheduling(self):
        data=[('sha256/fixture','analyse',4,900,'CONTINUE',950)]
        tasks=[('queued',900,None,1),('done',900,960,0)]
        result=resource_coordination.plan(data,tasks,0,(),1000)
        self.assertEqual(result['preference'],'SHORT_CHECK_WINDOW')
        self.assertFalse(result['authorizes_execution'])
    def test_preview_selects_configured_owner_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            env={**os.environ,'HOME':tmp,'JOTASKS_DATA':str(Path(tmp)/'selected'),'PYTHONDONTWRITEBYTECODE':'1'}
            out=subprocess.check_output([sys.executable,'-B','-c','import control,planner_preview; assert planner_preview.DEFAULT_DB==control.DB; print(planner_preview.DEFAULT_DB.name)'],env=env,text=True)
            self.assertEqual(out.strip(),'jobs.sqlite3')
