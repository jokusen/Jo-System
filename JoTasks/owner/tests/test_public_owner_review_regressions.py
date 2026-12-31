# SPDX-License-Identifier: EUPL-1.2
"""Previously corrected public diagnostics, now checked in the actual owner."""
import io
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import MagicMock, patch

import control
import jocontrol_trends
import organizer_policy
import organizer_risk_gate
import resource_coordination
import run_history


class PublicOwnerReviewRegressions(TestCase):
    def test_jr037_valid_unicode_title_fits_original_worker_wire_limit(self):
        receiver=MagicMock();receiver.makefile.return_value.__enter__.return_value=io.BytesIO(b'{"ok":true,"id":7}\n')
        client=MagicMock();client.__enter__.return_value=receiver
        with patch.object(control.socket,'socket',return_value=client):
            msg=dict(action='queue',kind='system',title='😀'*80,priority=50,repeat_seconds=0,request_id='1'*32)
            self.assertEqual(control.enqueue(msg),7)
        wire=receiver.sendall.call_args.args[0]
        self.assertLessEqual(len(wire),1024)
        self.assertEqual(json.loads(wire),msg)
        self.assertNotIn(b'\\ud83d',wire)

    def test_jr038_closing_variants_require_physical_review(self):
        for verb in ('schließen','schliessen','SCHLIESSEN','SCHLIEẞEN'):
            with self.subTest(verb=verb):
                task='JoHome: Ventile '+verb
                risk=organizer_risk_gate.review_risks(task)
                self.assertTrue(risk.requires_review)
                self.assertFalse(risk.can_authorize)
                self.assertTrue(organizer_policy.hybrid_advice(task).needs_review)

    def test_jr039_dotless_i_is_not_a_project_identity_or_traceback(self):
        a=organizer_policy.hybrid_advice('JoLıght: Beschriftung verbessern')
        self.assertIsNone(a.project_id);self.assertFalse(a.can_dispatch)
        self.assertTrue(a.needs_operator_triage)
        self.assertEqual(organizer_policy.hybrid_advice('JoLight: Beschriftung verbessern').project_id,'jostage')

    def test_jr040_last_long_pytest_summary_controls_outcome(self):
        log='3 passed in 1.00s\n=== 1 failed, 2 passed in 61.00s (0:01:01) ===\n'
        self.assertEqual(run_history.parse_result(log),{'passed':2,'failed':1,'errors':0,'skipped':0,'duration_ms':61000})
        self.assertEqual(run_history.sanitized_pytest_summary(log),'1 failed, 2 passed in 61.00s')
        invalid=log+'no tests ran in 0.01s\n'
        self.assertIsNone(run_history.parse_result(invalid)['passed'])
        self.assertEqual(run_history.sanitized_pytest_summary(invalid),'')

    def test_jr042_unmatched_completed_short_test_cannot_change_priority(self):
        data=[('sha256/fixture','analyse',4,900,'CONTINUE',950)]
        queued=[('queued',900,None,1)]
        before=resource_coordination.plan(data,queued,0,(),1000)
        with_unmatched=resource_coordination.plan(data,queued+[('done',900,960,0)],0,(),1000)
        self.assertEqual(before['preference'],'SHORT_CHECK_WINDOW')
        self.assertEqual(with_unmatched,before)
        self.assertFalse(with_unmatched['authorizes_execution'])

    def test_jr042_read_distinguishes_current_and_stale_completed_checks(self):
        import project_regression as regression
        import project_resource_gate as gate
        with tempfile.TemporaryDirectory() as tmp:
            data_path=Path(tmp)/'data.db';tasks_path=Path(tmp)/'tasks.db'
            with sqlite3.connect(data_path) as db:
                db.execute('CREATE TABLE jobs (name,group_name,priority,due,state,last_finished)')
                db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?)',('sha256/fixture','analyse',4,900,'CONTINUE',950))
            with sqlite3.connect(tasks_path) as db:
                db.execute('CREATE TABLE jobs (id,status,due,finished,attempts,kind,origin,source_ref)')
                db.execute('CREATE TABLE project_development_jobs (job_id,project,generation,policy,case_name,input_value)')
                db.execute('CREATE TABLE project_development_permissions (project,active,revoke_pending,generation,policy)')
                db.execute("INSERT INTO project_development_permissions VALUES ('fixture',1,0,2,'current')")
                for jid,status,finished,attempts in ((1,'queued',None,0),(2,'done',960,1)):
                    db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?)',(jid,status,900,finished,attempts,'project_development_check_v1','project_development','project-schedule-v1:'+str(jid)))
                    db.execute('INSERT INTO project_development_jobs VALUES (?,?,?,?,?,?)',(jid,'fixture',2 if jid==1 else 1,'current' if jid==1 else 'old',regression.CASE,None))
            with patch.object(resource_coordination,'DATA_DB',data_path), patch.object(resource_coordination,'TASK_DB',tasks_path), patch.object(gate,'reasons',return_value=()), patch.object(resource_coordination.time,'time',return_value=1000):
                self.assertEqual(resource_coordination.read()['preference'],'SHORT_CHECK_WINDOW')
                with sqlite3.connect(tasks_path) as db:
                    db.execute("UPDATE project_development_jobs SET generation=2,policy='current' WHERE job_id=2")
                self.assertEqual(resource_coordination.read()['preference'],'DATA_TICK_WINDOW')

    def test_jr035_all_skipped_never_counts_as_recovery(self):
        failed=dict(id=1,provenance='measured',git_revision='a'*40,suite_signature='b'*64,passed=0,failed=1,errors=0,skipped=31,status='failed',duration_ms=1000)
        skipped=failed|dict(id=2,status='done',failed=0,skipped=32)
        self.assertEqual(jocontrol_trends.summarize([skipped,failed])['state'],'incomparable')
        healthy=skipped|dict(passed=1,skipped=31)
        self.assertEqual(jocontrol_trends.summarize([healthy,failed])['state'],'recovered')
