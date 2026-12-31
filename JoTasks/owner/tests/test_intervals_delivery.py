"""Offline intervals delivery tests: one SQLite owner, fake GitHub, no network."""
import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

import ai_software
import intervals_ci_contract as ci
import intervals_delivery as delivery
import intervals_functional


class Remote:
    def __init__(self):
        self.base = dict(
            repository=ci.REPOSITORY, repository_id=ci.REPOSITORY_ID,
            visibility='private', archived=False, base='main',
            base_sha=ci.BASELINE_SHA, readme_present=True,
            smoke_workflow_present=True, intervals_workflow_present=True,
            intervals_source_present=False, smoke_workflow_blob=ci.SMOKE_WORKFLOW_BLOB,
            intervals_workflow_blob=ci.INTERVALS_WORKFLOW_BLOB)
        self.head = None
        self.file_verified = False
        self.pr = None
        self.ci = None
        self.writes = []
        self.fail = False

    def observe(self, artifact):
        return dict(baseline=dict(self.base), branch_sha=self.head,
                    file_verified=self.file_verified, pr=self.pr,
                    ci=self.ci)

    def write(self, operation, artifact, *, expected_branch, allow_write):
        if not allow_write():
            raise ValueError('cancelled')
        self.writes.append(operation)
        if self.fail:
            raise TimeoutError('unconfirmed write outcome')
        if operation == 'branch':
            assert expected_branch is None
            self.head = ci.BASELINE_SHA
        elif operation == 'file':
            assert expected_branch == ci.BASELINE_SHA
            self.head = 'c'*40
            self.file_verified = True
        elif operation == 'pr':
            assert expected_branch == 'c'*40
            self.pr = dict(number=17, draft=True, head=self.head, base='main',
                           base_sha=ci.BASELINE_SHA,
                           body='<!-- jotasks-intervals:'+artifact['task_id']+' -->')
        else:
            raise AssertionError('unexpected write')


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'owner.sqlite3'
        self.task = 'a'*32
        self.parent = 'b'*40
        request = ai_software.request(self.task, self.parent)
        source = 'def merge_intervals(intervals):\n    return []\n'
        candidate = ai_software.candidate(
            json.dumps(dict(task_id=self.task, parent_sha=self.parent,
                            spec_sha256=request['spec_sha256'],
                            path='intervals.py', content=source)), request)
        candidate.update(phase='VALIDATION_REQUIRED', executor='codex_appserver_v1',
                         model_identity_verified=True, model_call_verified=True,
                         cost_cents=0, token_limit_policy='HARD_ENFORCED',
                         functional_tests='PASSED')
        sha = candidate['files'][0]['sha256']
        candidate['functional_receipt'] = dict(
            schema='jotasks-functional-gate-v1', task_id=self.task,
            parent_sha=self.parent, source_sha256=sha,
            verifier_sha256=intervals_functional.VERIFIER_SHA256,
            functional_pass=True, cases=157)
        self.candidate = candidate
        self.remote = Remote()
        validated = delivery._artifact(json.dumps(self.candidate))
        self.grant = dict(grant_id='d'*32, task_id=self.task, parent_sha=self.parent,
                          source_sha256=sha,
                          validation_sha256=delivery._validation_digest(validated),
                          expires_epoch=int(time.time())+600,
                          repository_id=ci.REPOSITORY_ID, base_sha=ci.BASELINE_SHA,
                          scope='intervals.py:draft-pr:once')
        self.runtime = delivery.Runtime(self.remote, self.grant, True)
        with self.db() as conn:
            conn.execute("""CREATE TABLE jobs(id INTEGER PRIMARY KEY,
                status TEXT,last_outcome TEXT,result TEXT,priority INTEGER,
                finished REAL,github_synced INTEGER DEFAULT 0)""")
            conn.execute("""CREATE TABLE codex_tasks(job_id INTEGER,
                request_id TEXT, contract TEXT, phase TEXT, receipt TEXT,
                cancel_requested INTEGER DEFAULT 0)""")
            conn.execute("INSERT INTO jobs(id,status,last_outcome,priority) VALUES(1,'paused','validation_pending',50)")
            conn.execute("INSERT INTO codex_tasks(job_id,request_id,contract,phase,receipt) VALUES(?,?,?,?,?)",
                         (1,self.task,json.dumps(dict(kind=ai_software.KIND,parent_sha=self.parent)),
                          'VALIDATION_REQUIRED',json.dumps(self.candidate)))

    @contextmanager
    def db(self):
        with sqlite3.connect(self.path) as conn:
            conn.row_factory=sqlite3.Row
            yield conn

    def tick(self, runtime=None):
        return delivery.tick(self.db, runtime or self.runtime)

    def status(self):
        with self.db() as conn:
            return dict(conn.execute('SELECT * FROM jobs WHERE id=1').fetchone())

    def test_existing_single_owner_scheduler_polls_dormant_delivery_only_when_configured(self):
        # Integration with production run_next selection, but with a private
        # SQLite connection and remote stub. No new worker or real GitHub access.
        import jotasks
        with patch.multiple(jotasks, db=self.db, RUNNER_OWNER=None,
                            DELIVERY_RUNTIME=None,
                            INTERVALS_DELIVERY_RUNTIME=None,
                            _DELIVERY_NEXT_POLL=0):
            # No runtime means no GitHub transport or intervals selection.
            # Directly assert the dormant default without consuming any task.
            self.assertIsNone(jotasks.INTERVALS_DELIVERY_RUNTIME)
            jotasks.INTERVALS_DELIVERY_RUNTIME=self.runtime
            self.assertTrue(jotasks.run_next())
            self.assertEqual(self.remote.writes, ['branch'])
            self.assertEqual(self.status()['status'], 'paused')
            # A second owner poll may reconcile the already observed branch,
            # but never write again at the same phase on its own schedule.
            jotasks._DELIVERY_NEXT_POLL=0
            self.assertTrue(jotasks.run_next())
            self.assertEqual(self.remote.writes, ['branch','file'])

    def test_actual_owner_staged_delivery_ci_and_no_replay(self):
        self.assertTrue(self.tick())
        self.assertEqual(self.remote.writes, ['branch'])
        self.assertEqual(self.status()['status'], 'paused')
        self.tick()
        self.assertEqual(self.remote.writes, ['branch','file'])
        self.tick()
        self.assertEqual(self.remote.writes, ['branch','file','pr'])
        self.tick()
        self.assertEqual(self.status()['last_outcome'], 'waiting_ci')
        sha=self.candidate['files'][0]['sha256']
        self.remote.ci=dict(
            repository=ci.REPOSITORY, repository_id=ci.REPOSITORY_ID,
            base='main', base_sha=ci.BASELINE_SHA,
            branch='feature/jotasks-intervals-'+self.task,
            draft=True, head='c'*40, path='intervals.py',
            source_sha256=sha, workflow_path=ci.WORKFLOW_PATH,
            workflow_sha256=ci.WORKFLOW_SHA256, ci_head='c'*40,
            ci_run_attempt=1, ci_status='success', pr_number=17,
            changed_files=['A:intervals.py'], test_kind='static_only')
        self.tick()
        self.assertEqual(self.status()['last_outcome'], 'delivered')
        self.assertEqual(self.status()['status'], 'done')
        self.assertFalse(self.tick())
        self.assertEqual(self.remote.writes, ['branch','file','pr'])
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT phase FROM intervals_deliveries").fetchone()[0], 'VERIFIED')
            self.assertEqual(conn.execute("SELECT phase FROM codex_tasks").fetchone()[0], 'DELIVERED')

    def _complete_with_exact_ci(self):
        for _ in range(4):
            self.tick()
        self.remote.ci = self._positive_ci()
        self.tick()
        self.assertEqual(self.status()['status'], 'done')

    def test_owner_replay_restores_exact_interval_receipt_without_model_or_write(self):
        import codex_jobs
        self._complete_with_exact_ci()
        before = self.status()['result']
        with self.db() as conn:
            proof = conn.execute(
                'SELECT receipt,phase,commit_sha,pr_number FROM intervals_deliveries'
            ).fetchone()
            self.assertEqual(proof['phase'], 'VERIFIED')
            self.assertEqual(proof['receipt'], before)
            conn.execute("UPDATE jobs SET status='running' WHERE id=1")
        restored = codex_jobs.execute(self.db,1,None,time.time)
        self.assertEqual(restored,before)
        self.assertEqual(self.status()['status'],'done')
        self.assertEqual(self.status()['result'],before)
        self.assertEqual(self.remote.writes,['branch','file','pr'])
        with self.db() as conn:
            self.assertEqual(conn.execute(
                'SELECT phase FROM codex_tasks').fetchone()[0], 'DELIVERED')

    def test_owner_replay_blocks_tampered_interval_receipt_without_remote_write(self):
        import codex_jobs
        self._complete_with_exact_ci()
        with self.db() as conn:
            original = json.loads(conn.execute(
                'SELECT receipt FROM intervals_deliveries').fetchone()[0])
            original['pr_number'] = 99  # signed-up proof no longer matches journal
            conn.execute('UPDATE intervals_deliveries SET receipt=?',
                         (json.dumps(original),))
            conn.execute("UPDATE jobs SET status='running' WHERE id=1")
        restored = codex_jobs.execute(self.db,1,None,time.time)
        self.assertEqual(json.loads(restored)['reason'],
                         'INTERVALS_DELIVERY_RECEIPT_MISSING')
        self.assertEqual(self.status()['status'],'failed')
        self.assertEqual(self.remote.writes,['branch','file','pr'])

    def test_owner_replay_blocks_late_cancel_of_verified_delivery(self):
        import codex_jobs
        self._complete_with_exact_ci()
        with self.db() as conn:
            conn.execute("UPDATE jobs SET status='running' WHERE id=1")
            conn.execute('UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=1')
        restored = codex_jobs.execute(self.db,1,None,time.time)
        self.assertEqual(json.loads(restored)['reason'],
                         'INTERVALS_DELIVERY_RECEIPT_MISSING')
        self.assertEqual(self.status()['status'],'failed')
        self.assertEqual(self.remote.writes,['branch','file','pr'])

    def test_uncertain_first_write_never_replays_even_after_restart(self):
        self.remote.fail = True
        self.tick()
        self.assertEqual(self.status()['last_outcome'], 'delivery_uncertain')
        self.remote.fail = False
        self.tick()
        self.assertEqual(self.remote.writes, ['branch'])
        self.assertEqual(self.status()['last_outcome'], 'delivery_uncertain')

    def test_unauthorized_fresh_grant_validation_budget_source_and_verifier_rejected(self):
        cases=[
            replace(self.runtime, hard_budget_verified=False),
            replace(self.runtime, grant={**self.grant, 'validation_sha256':'0'*64}),
            replace(self.runtime, grant={**self.grant, 'review_sha256':'0'*64}),
            replace(self.runtime, grant={**self.grant, 'base_sha':'0'*40}),
            replace(self.runtime, grant={**self.grant, 'repository_id':True}),
            replace(self.runtime, grant={**self.grant, 'expires_epoch':1}),
        ]
        for bad in cases:
            with self.subTest(case=repr(bad)[:100]):
                self.tick(bad)
                self.assertEqual(self.remote.writes,[])
        self.assertEqual(self.status()['status'], 'paused')

    def test_legacy_human_review_claim_cannot_reenable_writes(self):
        grant = {k: v for k, v in self.grant.items() if k != 'validation_sha256'}
        grant['review_sha256'] = self.grant['validation_sha256']
        self.tick(replace(self.runtime, grant=grant))
        self.assertEqual(self.remote.writes, [])
        self.assertEqual(self.status()['last_outcome'], 'delivery_blocked')

    def test_automatic_validation_is_bound_to_exact_receipt(self):
        baseline = delivery._artifact(json.dumps(self.candidate))
        modified = {**baseline, 'functional_receipt': {
            **baseline['functional_receipt'], 'cases': 156}}
        self.assertNotEqual(delivery._validation_digest(baseline),
                            delivery._validation_digest(modified))
        grant = {**self.grant, 'validation_sha256': delivery._validation_digest(modified)}
        self.tick(replace(self.runtime, grant=grant))
        self.assertEqual(self.remote.writes, [])
        self.assertEqual(self.status()['last_outcome'], 'delivery_blocked')

    def test_saved_local_checkpoint_does_not_consume_delivery_authority(self):
        for reason in ('APPSERVER_CANDIDATE_SAVED','APPSERVER_VALIDATION_RETRY_CLAIMED'):
            with self.subTest(reason=reason):
                candidate = {**self.candidate,'schema':'jotasks-codex-v1',
                             'reason':reason,'functional_tests':'NOT_RUN'}
                candidate.pop('functional_receipt')
                raw = json.dumps(candidate)
                with self.db() as conn:
                    conn.execute('UPDATE codex_tasks SET receipt=?',(raw,))
                    conn.execute('UPDATE jobs SET result=?',(raw,))
                with patch.object(self.remote,'observe') as observe:
                    self.assertFalse(self.tick())
                    observe.assert_not_called()
                self.assertEqual(self.status()['result'],raw)
                self.assertEqual(self.remote.writes,[])

    def test_unverified_functionality_or_cost_blocks_without_write(self):
        for change in ({'cost_cents':None}, {'cost_cents':False},
                       {'token_limit_policy':'AFTER_THE_FACT'},
                       {'functional_receipt':{**self.candidate['functional_receipt'],
                                              'verifier_sha256':'0'*64}},
                       {'files':[dict(self.candidate['files'][0], sha256='0'*64)]},
                       {'model_call_verified':False}):
            with self.subTest(change=list(change)):
                with self.db() as conn:
                    conn.execute('UPDATE codex_tasks SET receipt=?',
                        (json.dumps({**self.candidate,**change}),))
                self.tick()
                self.assertEqual(self.remote.writes, [])
        self.assertEqual(self.status()['status'],'paused')

    def test_stale_or_modified_baseline_blocks(self):
        self.remote.base['base_sha']='0'*40
        self.tick()
        self.assertEqual(self.remote.writes,[])
        self.assertEqual(self.status()['last_outcome'],'delivery_blocked')

    def test_cancellation_between_claim_and_write_blocks(self):
        original=self.remote.write
        def cancel_before_write(*args,**kwargs):
            with self.db() as conn:
                conn.execute('UPDATE codex_tasks SET cancel_requested=1')
            return original(*args,**kwargs)
        self.remote.write=cancel_before_write
        self.tick()
        self.assertEqual(self.remote.writes, [])
        self.assertEqual(self.status()['last_outcome'], 'delivery_blocked')

    def test_unrelated_high_priority_job_is_not_blocked_by_this_grant(self):
        # An owner may hold several paused candidates, but a grant belongs
        # only to its own exact request ID.
        with self.db() as conn:
            conn.execute("INSERT INTO jobs(id,status,last_outcome,priority) VALUES(2,'paused','validation_pending',70)")
            conn.execute("INSERT INTO codex_tasks(job_id,request_id,contract,phase,receipt) VALUES(?,?,?,?,?)",
                         (2,'e'*32,'{}','VALIDATION_REQUIRED',json.dumps(self.candidate)))
        self.assertTrue(self.tick())
        self.assertEqual(self.remote.writes, ['branch'])
        with self.db() as conn:
            row = conn.execute('SELECT last_outcome FROM jobs WHERE id=2').fetchone()
        self.assertEqual(row[0], 'validation_pending')

    def test_reusing_grant_id_for_second_task_fails_closed(self):
        self.tick()  # consumes the grant id in the existing owner database
        other = 'e'*32
        alternate = {**self.candidate, 'task_id':other,
                     'functional_receipt':{**self.candidate['functional_receipt'],
                                           'task_id':other}}
        validated = delivery._artifact(json.dumps(alternate))
        grant = {**self.grant,'task_id':other,
                 'validation_sha256':delivery._validation_digest(validated)}
        with self.db() as conn:
            conn.execute("INSERT INTO jobs(id,status,last_outcome,priority) VALUES(2,'paused','validation_pending',70)")
            conn.execute("INSERT INTO codex_tasks(job_id,request_id,contract,phase,receipt) VALUES(?,?,?,?,?)",
                         (2,other,'{}','VALIDATION_REQUIRED',json.dumps(alternate)))
        result = delivery.tick(self.db,
            delivery.Runtime(self.remote, grant, True),job_id=2)
        self.assertTrue(result)
        with self.db() as conn:
            outcome = conn.execute('SELECT last_outcome FROM jobs WHERE id=2').fetchone()[0]
            count = conn.execute('SELECT COUNT(*) FROM intervals_deliveries').fetchone()[0]
        self.assertEqual(outcome, 'delivery_blocked')
        self.assertEqual(count, 1)
        self.assertEqual(self.remote.writes, ['branch'])

    def _positive_ci(self):
        return dict(
            repository=ci.REPOSITORY,repository_id=ci.REPOSITORY_ID,
            base='main',base_sha=ci.BASELINE_SHA,
            branch='feature/jotasks-intervals-'+self.task,
            draft=True,head='c'*40,path='intervals.py',
            source_sha256=self.candidate['files'][0]['sha256'],
            workflow_path=ci.WORKFLOW_PATH,
            workflow_sha256=ci.WORKFLOW_SHA256,ci_head='c'*40,
            ci_run_attempt=1,ci_status='success',pr_number=17,
            changed_files=['A:intervals.py'],test_kind='static_only')

    def test_wrong_ci_pr_number_never_marks_delivered(self):
        for _ in range(4):
            self.tick()
        self.remote.ci = {**self._positive_ci(), 'pr_number':18}
        self.tick()
        self.assertEqual(self.status()['last_outcome'], 'delivery_blocked')
        self.assertEqual(self.status()['status'], 'paused')
        with self.db() as conn:
            self.assertNotEqual(conn.execute(
                'SELECT phase FROM codex_tasks').fetchone()[0], 'DELIVERED')

    def test_cancel_after_pr_and_before_ci_never_marks_delivered(self):
        for _ in range(4):
            self.tick()
        self.remote.ci = self._positive_ci()
        with self.db() as conn:
            conn.execute('UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=1')
        self.tick()
        self.assertEqual(self.status()['last_outcome'], 'delivery_blocked')
        self.assertEqual(self.status()['status'], 'paused')
        with self.db() as conn:
            self.assertEqual(conn.execute(
                'SELECT phase FROM intervals_deliveries').fetchone()[0], 'CI_PENDING')
            self.assertEqual(conn.execute(
                'SELECT phase FROM codex_tasks').fetchone()[0], 'VALIDATION_REQUIRED')

    def test_no_legacy_smoke_authority_exposed(self):
        import github_delivery
        with self.assertRaises(ValueError):
            github_delivery._artifact(json.dumps(self.candidate), object())
        self.assertFalse(hasattr(delivery, 'GitHubCLI'))


if __name__ == '__main__':
    unittest.main()
