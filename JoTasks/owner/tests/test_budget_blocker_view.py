import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import jotasks as j
import codex_jobs as c
import jocontrol_tasks as t
import jocontrol_view as v

class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        p=patch.multiple(j,DATA=root/'data',DB=root/'data/jobs.sqlite3',CFG=root/'cfg',CONF=root/'cfg/config.json',BOOT=root/'cfg/pair')
        p.start();self.addCleanup(p.stop)
        j.init()
    def task(self,reason,phase='BLOCKED'):
        job=j.queue_codex_task(c.Task('d'*32,'a'*40))
        with j.db() as conn:c._finish(conn,job,phase,reason,j.now())
        return job
    def snapshot(self):
        with patch.object(t,'worker_state',return_value={'state':'active'}):
            return t.tasks_snapshot(j.DB)
    def render(self):
        return v.render(self.snapshot(),{'schema':'jocontrol-preview-v1','mode':'read_only_dry_run'},[]).decode()
    def test_rate_limit_paused_and_survives_restart(self):
        job=self.task('RATE_LIMITED')
        j.init(recover_running=True)
        self.assertEqual(j.list_jobs()[0]['status'],'paused')
        self.assertIn('KI-Kontingent / Ratenlimit erreicht',self.render())
        self.assertIn('Zwischenstand behalten',self.render())
        self.assertFalse(j.run_next())
    def test_hard_budget_denial_visible_without_retry(self):
        self.task('APPSERVER_HARD_BUDGET_UNAVAILABLE','BLOCKED')
        self.assertIn('Kein nachgewiesenes hartes KI-Budget',self.render())
        self.assertFalse(j.run_next())
    def test_rate_limited_job_does_not_block_independent_local_job(self):
        self.task('RATE_LIMITED')
        local=j.add_job('system')
        with patch.object(j,'run_job',return_value='local') as run:
            self.assertTrue(j.run_next());run.assert_called_once_with('system')
        self.assertEqual({x['id']:x['status'] for x in j.list_jobs()}[local],'done')
    def test_unmatched_receipt_cannot_claim_budget_failure(self):
        job=self.task('RATE_LIMITED')
        with j.db() as conn:conn.execute("UPDATE jobs SET result='{}' WHERE id=?",(job,))
        self.assertNotIn('provider_blocker',self.snapshot()['jobs'][0])
        self.assertNotIn('KI-Kontingent / Ratenlimit erreicht',self.render())
    def test_unknown_reason_not_exposed_as_blocker(self):
        self.task('<script>secret</script>')
        self.assertNotIn('provider_blocker',self.snapshot()['jobs'][0])
        self.assertNotIn('<script>secret</script>',self.render())
    def test_snapshot_does_not_write(self):
        self.task('RATE_LIMITED')
        with j.db() as conn:before=list(conn.iterdump())
        self.render()
        with j.db() as conn:self.assertEqual(before,list(conn.iterdump()))
    def test_verified_environment_and_permission_reason(self):
        for reason, phrase in (
                ("RESOURCE_LIMITER_UNAVAILABLE","vertrauenswürdige Ressourcenbegrenzung fehlt"),
                ("EXECUTOR_NOT_AUTHORIZED","Ausführungsweg nicht freigegeben"),
                ("TIMED_OUT","Zeitgrenze erreicht")):
            with self.subTest(reason=reason):
                job=j.queue_codex_task(c.Task(__import__("secrets").token_hex(16),'a'*40))
                with j.db() as conn:c._finish(conn,job,'BLOCKED',reason,j.now())
                self.assertIn(phrase,self.render())
                self.assertFalse(j.run_next())
    def test_bound_functional_rejection_and_unbound_evidence(self):
        job=j.queue_codex_task(c.Task('e'*32,'a'*40))
        receipt=dict(schema='jotasks-functional-gate-v1',task_id='e'*32,
                     parent_sha='a'*40,source_sha256='b'*64,verifier_sha256='c'*64,
                     functional_pass=False,error_class='AssertionError')
        def finish():
            with j.db() as conn:c._finish(conn,job,'VALIDATION_REQUIRED',
                'APPSERVER_RESULT_REQUIRES_VALIDATION',j.now(),task_id='e'*32,parent_sha='a'*40,
                functional_tests='FAILED',functional_reason='FUNCTIONAL_TEST_REJECTED',
                functional_receipt=receipt)
        finish()
        self.assertIn('Funktionstest hat den Kandidaten abgelehnt',self.render())
        self.assertIn('Korrekturentwurf vorbereiten',self.render())
        self.assertFalse(j.run_next())
        receipt['parent_sha']='f'*40
        finish()
        self.assertNotIn('provider_blocker',self.snapshot()['jobs'][0])
        self.assertNotIn('Korrekturentwurf vorbereiten',self.render())
        self.assertIn('Ursache zuerst anhand bestätigter Belege klären',self.render())
    def _rejected_candidate(self):
        import ai_software as ai
        import hashlib
        task=c.Task('1'*32,'a'*40,kind=ai.KIND)
        job=j.queue_codex_task(task)
        bound=ai.request(task.request_id,task.parent_sha)
        source='def merge_intervals(intervals): return []'
        candidate=ai.candidate(json.dumps(dict(task_id=task.request_id,
            parent_sha=task.parent_sha,spec_sha256=bound['spec_sha256'],
            path=ai.PATH,content=source)),bound)
        evidence={k:v for k,v in candidate.items() if k not in ('schema','phase','hardware_action')}
        evidence.update(functional_tests='FAILED',functional_reason='FUNCTIONAL_TEST_REJECTED',
            functional_receipt=dict(schema='jotasks-functional-gate-v1',
                task_id=task.request_id,parent_sha=task.parent_sha,
                verifier_sha256=ai.VERIFIER_SHA256,source_sha256=hashlib.sha256(source.encode()).hexdigest(),
                functional_pass=False,error_class='AssertionError'))
        return job,evidence

    def _save_rejection(self,job,evidence):
        with j.db() as conn:c._finish(conn,job,'VALIDATION_REQUIRED',
            'APPSERVER_RESULT_REQUIRES_VALIDATION',j.now(),**evidence)

    def test_correction_draft_is_bound_deterministic_and_read_only(self):
        job,evidence=self._rejected_candidate()
        self._save_rejection(job,evidence)
        with j.db() as conn:before=list(conn.iterdump())
        first=self.snapshot()['jobs'][0]['correction_draft']
        for _ in range(5):
            self.assertEqual(self.snapshot()['jobs'][0]['correction_draft'],first)
        self.assertEqual(first['allowed_files'],['intervals.py'])
        self.assertEqual(first['job_id'],job)
        self.assertEqual(first['parent_sha'],'a'*40)
        self.assertEqual(first['required_tests'],['original_157_case_verifier','exact_head_ci'])
        self.assertFalse(first['execution_authorized'])
        self.assertFalse(first['retry_authorized'])
        self.assertEqual(first['repair_iterations_authorized'],0)
        self.assertNotIn('def merge_intervals',json.dumps(first))
        self.assertNotIn('external_grant_id',json.dumps(first))
        self.assertIn('Korrekturentwurf (nicht freigegeben)',self.render())
        self.assertFalse(j.run_next())
        self.assertEqual(len(j.list_jobs()),1)
        with j.db() as conn:self.assertEqual(before,list(conn.iterdump()))

    def test_correction_draft_rejects_mismatched_evidence(self):
        import copy
        job,evidence=self._rejected_candidate()
        for field,value in (('task_id','2'*32),('parent_sha','b'*40),
                ('spec_sha256','0'*64),('input_sha256','0'*64),('delivery_status','DELIVERED'),
                ('functional_tests','BLOCKED')):
            with self.subTest(field=field):
                self._save_rejection(job,evidence | {field:value})
                self.assertNotIn('correction_draft',self.snapshot()['jobs'][0])
        for field,value in (('verifier_sha256','0'*64),('source_sha256','0'*64),
                            ('error_class','arbitrary'),('functional_pass',True)):
            with self.subTest(field=field):
                self._save_rejection(job,evidence | {'functional_receipt':evidence['functional_receipt'] | {field:value}})
                self.assertNotIn('correction_draft',self.snapshot()['jobs'][0])
        for field,value in (('path','other.py'),('content','changed'),('sha256','0'*64)):
            with self.subTest(field=field):
                self._save_rejection(job,evidence | {'files':[evidence['files'][0] | {field:value}]})
                self.assertNotIn('correction_draft',self.snapshot()['jobs'][0])
        self._save_rejection(job,evidence)
        with j.db() as conn:conn.execute("UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=?",(job,))
        self.assertNotIn('correction_draft',self.snapshot()['jobs'][0])
        with j.db() as conn:
            conn.execute("UPDATE codex_tasks SET cancel_requested=0 WHERE job_id=?",(job,))
            conn.execute("UPDATE jobs SET status='done' WHERE id=?",(job,))
        self.assertNotIn('correction_draft',self.snapshot()['jobs'][0])

    def test_correction_draft_rejects_contract_or_source_ref_mismatch(self):
        job,evidence=self._rejected_candidate()
        self._save_rejection(job,evidence)
        with j.db() as conn:
            old=conn.execute('SELECT contract FROM codex_tasks WHERE job_id=?',(job,)).fetchone()[0]
            contract=json.loads(old)
            conn.execute('UPDATE codex_tasks SET contract=? WHERE job_id=?',(json.dumps(contract | {'kind':'software_smoke'}),job))
        self.assertNotIn('correction_draft',self.snapshot()['jobs'][0])
        with j.db() as conn:
            conn.execute('UPDATE codex_tasks SET contract=? WHERE job_id=?',(old,job))
            conn.execute("UPDATE jobs SET source_ref='other' WHERE id=?",(job,))
        self.assertNotIn('correction_draft',self.snapshot()['jobs'][0])

    def test_registered_correction_projection_and_conflict(self):
        import hashlib
        job,evidence=self._rejected_candidate()
        self._save_rejection(job,evidence)
        self.assertEqual(self.snapshot()['jobs'][0]['correction_registration'],'preview_only')
        with j.db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            first=c.register_correction_draft(conn,job,j.now())
        self.assertIsNotNone(first)
        self.assertEqual(self.snapshot()['jobs'][0]['correction_registration'],'registered_blocked')
        self.assertIn('Dauerhaft registriert',self.render())
        with j.db() as conn:before=list(conn.iterdump())
        self.render()
        with j.db() as conn:self.assertEqual(before,list(conn.iterdump()))
        # A different (otherwise bound) observation must not replace the first.
        source='def merge_intervals(intervals): return intervals'
        digest=hashlib.sha256(source.encode()).hexdigest()
        changed=evidence | {'files':[dict(path='intervals.py',content=source,sha256=digest)],
            'functional_receipt':evidence['functional_receipt'] | {'source_sha256':digest}}
        self._save_rejection(job,changed)
        with j.db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.assertIsNone(c.register_correction_draft(conn,job,j.now()))
            rows=conn.execute('SELECT draft_sha256,attempts FROM codex_correction_drafts').fetchall()
            self.assertEqual([tuple(x) for x in rows],[(first,0)])
        self.assertEqual(self.snapshot()['jobs'][0]['correction_registration'],'conflict_blocked')
        self.assertIn('Gespeicherter Entwurf weicht ab',self.render())
        self.assertFalse(j.run_next())

    def test_registration_requires_owner_transaction_and_rejects_bad_receipt(self):
        job,evidence=self._rejected_candidate()
        self._save_rejection(job,evidence)
        with j.db() as conn:
            with self.assertRaisesRegex(ValueError,'CORRECTION_OWNER_TRANSACTION_REQUIRED'):
                c.register_correction_draft(conn,job,j.now())
            conn.execute("UPDATE jobs SET result='{}' WHERE id=?",(job,))
            self.assertIsNone(c.register_correction_draft(conn,job,j.now()))
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_drafts').fetchone()[0],0)
        self.assertNotIn('correction_draft',self.snapshot()['jobs'][0])

    def test_old_schema_is_read_only_compatible_and_no_historical_backfill(self):
        job,evidence=self._rejected_candidate()
        self._save_rejection(job,evidence)
        with j.db() as conn:conn.execute('DROP TABLE codex_correction_drafts')
        self.assertEqual(self.snapshot()['jobs'][0]['correction_registration'],'preview_only')
        j.init(recover_running=True)
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_drafts').fetchone()[0],0)
        self.assertFalse(j.run_next())

    def test_concurrent_registrations_share_one_durable_record(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        job,evidence=self._rejected_candidate()
        self._save_rejection(job,evidence)
        barrier=Barrier(4)
        def register():
            barrier.wait(timeout=5)
            with j.db() as conn:
                conn.execute('BEGIN IMMEDIATE')
                return c.register_correction_draft(conn,job,j.now())
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(register) for _ in range(4)]
            results=[f.result(timeout=15) for f in futures]
        self.assertIsNotNone(results[0])
        self.assertEqual(len(set(results)),1)
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_drafts').fetchone()[0],1)
        self.assertEqual(len(j.list_jobs()),1)
        self.assertFalse(j.run_next())

    def _consent_fixture(self):
        import hashlib,hmac
        from software_change_approval_b1 import CORRECTION_SCHEMA,CORRECTION_ACTION
        job,evidence=self._rejected_candidate()
        self._save_rejection(job,evidence)
        with j.db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self.assertIsNotNone(c.register_correction_draft(conn,job,j.now()))
        draft=self.snapshot()['jobs'][0]['correction_draft']
        # Synthetic key and server time only; no real operator or host key.
        key=b'x'*32
        receipt=dict(schema=CORRECTION_SCHEMA,action=CORRECTION_ACTION,
            approval_id='f'*32,operator_id='jo-operator-local-operator',
            job_id=job,request_id=draft['request_id'],draft_sha256=draft['draft_sha256'],
            base_sha=draft['parent_sha'],max_attempts=1,issued_at=100,expires_at=400)
        def sign(data):
            data={k:v for k,v in data.items() if k!='mac_sha256'}
            data['mac_sha256']=hmac.new(key,json.dumps(data,sort_keys=True,
                separators=(',',':'),ensure_ascii=True).encode('ascii'),hashlib.sha256).hexdigest()
            return data
        def consume(data=None,**changes):
            kwargs=dict(job_id=job,private_receipt=sign(receipt) if data is None else data,
                trusted_parent_sha='a'*40,trusted_operator_id='jo-operator-local-operator',
                trusted_now=200,trusted_key=key)
            kwargs.update(changes)
            with j.db() as conn:return c.consume_correction_consent(conn,**kwargs)
        return job,receipt,sign,consume

    def test_correction_consent_is_atomic_nonexecuting_and_restart_safe(self):
        job,receipt,sign,consume=self._consent_fixture()
        with j.db() as conn:
            before=tuple(conn.execute('SELECT status,attempts,result FROM jobs WHERE id=?',(job,)).fetchone())
            grants=conn.execute('SELECT count(*) FROM codex_external_grants').fetchone()[0]
        audit=consume()
        self.assertEqual(audit['decision'],'CONSENT_RECORDED_EXECUTION_BLOCKED')
        self.assertFalse(audit['execution_authorized'])
        self.assertEqual(audit['repair_iterations_authorized'],0)
        self.assertEqual(audit['requested_max_attempts'],1)
        for _ in range(3):
            j.init(recover_running=True)
            with self.assertRaisesRegex(ValueError,'CORRECTION_CONSENT_REPLAY'):consume()
            self.assertFalse(j.run_next())
        with self.assertRaisesRegex(ValueError,'CORRECTION_CONSENT_REPLAY'):
            consume(sign(receipt | {'approval_id':'e'*32}))
        with j.db() as conn:
            row=dict(conn.execute('SELECT * FROM codex_correction_consents').fetchone())
            self.assertEqual(row['state'],'CONSENT_RECORDED_EXECUTION_BLOCKED')
            self.assertNotIn(receipt['approval_id'],json.dumps(row))
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_external_grants').fetchone()[0],grants)
            self.assertEqual(tuple(conn.execute('SELECT status,attempts,result FROM jobs WHERE id=?',(job,)).fetchone()),before)
            self.assertEqual(conn.execute('SELECT attempts FROM codex_correction_drafts').fetchone()[0],0)
        self.assertEqual(len(j.list_jobs()),1)

    def test_correction_consent_rejects_scope_expiry_and_mac(self):
        job,receipt,sign,consume=self._consent_fixture()
        for field,value in (('action','prepare-isolated-development-only'),
                ('schema','jocontrol-local-approval-receipt-v1'),('job_id',job+1),
                ('request_id','2'*32),('draft_sha256','0'*64),('base_sha','b'*40),
                ('max_attempts',2),('max_attempts',True),('operator_id','other'),
                ('expires_at',200),('expires_at',701),('issued_at',201)):
            with self.subTest(field=field,value=value):
                with self.assertRaisesRegex(ValueError,'CORRECTION_CONSENT_UNVERIFIED'):
                    consume(sign(receipt | {field:value}))
        for changes in (dict(trusted_parent_sha='b'*40),dict(trusted_now=400),
                        dict(trusted_key=b'y'*32),dict(trusted_operator_id='other')):
            with self.assertRaisesRegex(ValueError,'CORRECTION_CONSENT_UNVERIFIED'):consume(**changes)
        with self.assertRaisesRegex(ValueError,'CORRECTION_CONSENT_UNVERIFIED'):
            consume(sign(receipt) | {'mac_sha256':'0'*64})
        with j.db() as conn:self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_consents').fetchone()[0],0)
        self.assertFalse(j.run_next())

    def test_consent_rejects_changed_or_cancelled_original(self):
        job,receipt,sign,consume=self._consent_fixture()
        with j.db() as conn:conn.execute('UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=?',(job,))
        with self.assertRaisesRegex(ValueError,'CORRECTION_DRAFT_CHANGED'):consume()
        with j.db() as conn:
            conn.execute('UPDATE codex_tasks SET cancel_requested=0 WHERE job_id=?',(job,))
            conn.execute("UPDATE jobs SET result='{}' WHERE id=?",(job,))
        with self.assertRaisesRegex(ValueError,'CORRECTION_DRAFT_CHANGED'):consume()
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_consents').fetchone()[0],0)

    def test_concurrent_consent_consumes_once_and_storage_failure_is_atomic(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        import sqlite3
        job,receipt,sign,consume=self._consent_fixture()
        with j.db() as conn:
            conn.execute("""CREATE TRIGGER reject_consent BEFORE INSERT ON codex_correction_consents
                BEGIN SELECT RAISE(ABORT,'synthetic storage failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):consume()
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_consents').fetchone()[0],0)
            conn.execute('DROP TRIGGER reject_consent')
        barrier=Barrier(4)
        def attempt():
            barrier.wait(timeout=5)
            try:return consume()['decision']
            except ValueError as exc:return str(exc)
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(attempt) for _ in range(4)]
            results=[f.result(timeout=15) for f in futures]
        self.assertEqual(results.count('CONSENT_RECORDED_EXECUTION_BLOCKED'),1)
        self.assertEqual(results.count('CORRECTION_CONSENT_REPLAY'),3)
        self.assertFalse(j.run_next())

    def test_consent_does_not_backfill_unregistered_draft(self):
        job,receipt,sign,consume=self._consent_fixture()
        with j.db() as conn:conn.execute('DELETE FROM codex_correction_drafts WHERE job_id=?',(job,))
        with self.assertRaisesRegex(ValueError,'CORRECTION_DRAFT_UNAVAILABLE'):consume()
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_drafts').fetchone()[0],0)
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_consents').fetchone()[0],0)

    def _manual_candidate_fixture(self):
        job,receipt,sign,consume=self._consent_fixture()
        consume()
        with j.db() as conn:
            plan=c.prepare_correction_plan(conn,job_id=job,trusted_parent_sha='a'*40,trusted_now=200)
        reply=dict(plan_sha256=plan['plan_sha256'],task_id=plan['candidate_request_id'],
            parent_sha=plan['parent_sha'],spec_sha256=plan['spec_sha256'],
            path='intervals.py',content='def merge_intervals(intervals): return intervals')
        def store(data=None,**changes):
            kwargs=dict(job_id=job,raw=json.dumps(reply if data is None else data),
                trusted_parent_sha='a'*40,trusted_now=200)
            kwargs.update(changes)
            with j.db() as conn:return c.store_manual_correction_candidate(conn,**kwargs)
        return job,plan,reply,store

    def test_manual_candidate_plan_and_single_slot_survive_restart(self):
        job,plan,reply,store=self._manual_candidate_fixture()
        self.assertEqual(plan['allowed_files'],['intervals.py'])
        self.assertEqual(plan['manual_candidate_slots'],1)
        self.assertEqual(plan['execution_attempts_authorized'],0)
        self.assertNotEqual(plan['candidate_request_id'],plan['original_request_id'])
        with j.db() as conn:
            before=list(conn.iterdump())
            self.assertEqual(c.prepare_correction_plan(conn,job_id=job,
                trusted_parent_sha='a'*40,trusted_now=201),plan)
            self.assertEqual(before,list(conn.iterdump()))
            original=tuple(conn.execute('SELECT status,attempts,result FROM jobs WHERE id=?',(job,)).fetchone())
        result=store()
        self.assertFalse(result['execution_authorized'])
        self.assertEqual(result['decision'],'STORED_PENDING_SEPARATE_VALIDATION')
        self.assertNotIn('content',json.dumps(result))
        j.init(recover_running=True)
        with self.assertRaisesRegex(ValueError,'CORRECTION_MANUAL_SLOT_CONSUMED'):store()
        with j.db() as conn:
            row=dict(conn.execute('SELECT * FROM codex_correction_candidates').fetchone())
            candidate=json.loads(row['candidate_json'])['candidate']
            self.assertEqual(candidate['functional_tests'],'NOT_RUN')
            self.assertFalse(candidate['model_call_verified'])
            self.assertEqual(candidate['delivery_status'],'NOT_DELIVERED')
            self.assertEqual(tuple(conn.execute('SELECT status,attempts,result FROM jobs WHERE id=?',(job,)).fetchone()),original)
            self.assertEqual(conn.execute('SELECT attempts FROM codex_correction_drafts').fetchone()[0],0)
        self.assertFalse(j.run_next())
        self.assertEqual(len(j.list_jobs()),1)

    def test_manual_candidate_rejects_stale_or_unbound_response(self):
        job,plan,reply,store=self._manual_candidate_fixture()
        for field,value in (('task_id',plan['original_request_id']),('plan_sha256','0'*64),
                            ('parent_sha','b'*40),('spec_sha256','0'*64),
                            ('path','other.py'),('content','def merge_intervals(intervals): return []'),
                            ('content','import os\ndef merge_intervals(intervals): return []'),
                            ('model','fake')):
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):
                store(reply | {field:value})
        for change in (dict(trusted_now=400),dict(trusted_parent_sha='b'*40)):
            with self.assertRaises(ValueError):store(**change)
        with j.db() as conn:
            conn.execute('UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=?',(job,))
        with self.assertRaises(ValueError):store()
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_candidates').fetchone()[0],0)
        self.assertFalse(j.run_next())

    def test_manual_candidate_storage_failure_and_concurrent_intake(self):
        import sqlite3
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        job,plan,reply,store=self._manual_candidate_fixture()
        with j.db() as conn:
            conn.execute("""CREATE TRIGGER reject_candidate BEFORE INSERT ON codex_correction_candidates
                BEGIN SELECT RAISE(ABORT,'synthetic storage failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):store()
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_candidates').fetchone()[0],0)
            conn.execute('DROP TRIGGER reject_candidate')
        barrier=Barrier(4)
        def attempt():
            barrier.wait(timeout=5)
            try:return store()['decision']
            except ValueError as exc:return str(exc)
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(attempt) for _ in range(4)]
            results=[f.result(timeout=15) for f in futures]
        self.assertEqual(results.count('STORED_PENDING_SEPARATE_VALIDATION'),1)
        self.assertEqual(results.count('CORRECTION_MANUAL_SLOT_CONSUMED'),3)
        self.assertFalse(j.run_next())

    def _validation_fixture(self):
        import hashlib
        job,plan,reply,store=self._manual_candidate_fixture()
        store()
        receipt=dict(schema='jotasks-functional-gate-v1',task_id=plan['candidate_request_id'],
            parent_sha=plan['parent_sha'],verifier_sha256=plan['verifier_sha256'],
            source_sha256=hashlib.sha256(reply['content'].encode()).hexdigest(),
            functional_pass=True,cases=157)
        observed=dict(functional_tests='PASSED',functional_reason='FUNCTIONAL_157_CASES',
            functional_receipt=receipt)
        def run(**changes):
            kwargs=dict(job_id=job,trusted_parent_sha='a'*40,clock=lambda:201,scratch_root=None)
            kwargs.update(changes)
            return c.validate_manual_correction(j.db,**kwargs)
        return job,plan,observed,run

    def test_manual_validation_claim_commits_before_verifier_and_persists_result(self):
        from unittest.mock import patch
        job,plan,observed,run=self._validation_fixture()
        with j.db() as conn:
            before=tuple(conn.execute('SELECT status,attempts,result FROM jobs WHERE id=?',(job,)).fetchone())
        def check(candidate,**kwargs):
            with j.db() as conn:
                self.assertEqual(conn.execute('SELECT state FROM codex_correction_validation').fetchone()[0],'RUNNING')
            self.assertEqual(kwargs['task_id'],plan['candidate_request_id'])
            self.assertEqual(candidate['task_id'],plan['candidate_request_id'])
            return observed
        with patch.object(c.intervals_functional,'run',side_effect=check) as gate:
            result=run()
            self.assertEqual(result['state'],'PASSED')
            self.assertEqual(result['exact_head_ci'],'NOT_RUN')
            self.assertEqual(result['delivery_status'],'NOT_DELIVERED')
            self.assertFalse(result['execution_authorized'])
            j.init(recover_running=True)
            with self.assertRaisesRegex(ValueError,'CORRECTION_VALIDATION_ALREADY_CLAIMED'):run()
            gate.assert_called_once()
        with j.db() as conn:
            self.assertEqual(json.loads(conn.execute('SELECT receipt FROM codex_correction_validation').fetchone()[0]),result)
            self.assertEqual(tuple(conn.execute('SELECT status,attempts,result FROM jobs WHERE id=?',(job,)).fetchone()),before)
            self.assertEqual(conn.execute('SELECT attempts FROM codex_correction_drafts').fetchone()[0],0)
        self.assertFalse(j.run_next())

    def test_manual_validation_failure_and_mismatched_receipt(self):
        from unittest.mock import patch
        job,plan,observed,run=self._validation_fixture()
        observed['functional_receipt']['source_sha256']='0'*64
        with patch.object(c.intervals_functional,'run',return_value=observed):
            self.assertEqual(run()['state'],'BLOCKED')
        self.assertFalse(j.run_next())

    def test_manual_validation_rejects_tampered_or_expired_candidate(self):
        from unittest.mock import patch
        job,plan,observed,run=self._validation_fixture()
        with patch.object(c.intervals_functional,'run',side_effect=AssertionError('no launch')):
            with self.assertRaises(ValueError):run(clock=lambda:400)
            with j.db() as conn:
                row=json.loads(conn.execute('SELECT candidate_json FROM codex_correction_candidates').fetchone()[0])
                row['raw_submission']='{}'
                conn.execute('UPDATE codex_correction_candidates SET candidate_json=?',(json.dumps(row),))
            with self.assertRaisesRegex(ValueError,'CORRECTION_STORED_CANDIDATE_INVALID'):run()
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_validation').fetchone()[0],0)

    def test_manual_validation_interrupted_claim_no_replay_after_restart(self):
        from unittest.mock import patch
        job,plan,observed,run=self._validation_fixture()
        with patch.object(c.intervals_functional,'run',side_effect=RuntimeError('synthetic interruption')):
            with self.assertRaises(RuntimeError):run()
        j.init(recover_running=True)
        with j.db() as conn:
            self.assertEqual(conn.execute('SELECT state FROM codex_correction_validation').fetchone()[0],'UNCERTAIN')
        with patch.object(c.intervals_functional,'run',side_effect=AssertionError('no replay')):
            with self.assertRaisesRegex(ValueError,'CORRECTION_VALIDATION_ALREADY_CLAIMED'):run()
        self.assertFalse(j.run_next())

    def test_manual_validation_concurrent_claim_and_context_change(self):
        from unittest.mock import patch
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        job,plan,observed,run=self._validation_fixture()
        started,release=Event(),Event()
        def verify(*args,**kwargs):
            started.set()
            self.assertTrue(release.wait(5))
            return observed
        with patch.object(c.intervals_functional,'run',side_effect=verify) as gate:
            with ThreadPoolExecutor(max_workers=2) as pool:
                future=pool.submit(run)
                try:
                    self.assertTrue(started.wait(5))
                    with self.assertRaisesRegex(ValueError,'CORRECTION_VALIDATION_ALREADY_CLAIMED'):run()
                    with j.db() as conn:
                        conn.execute('UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=?',(job,))
                finally:
                    release.set()
                result=future.result(timeout=10)
            gate.assert_called_once()
        self.assertEqual(result['state'],'BLOCKED')
        self.assertEqual(result['functional_receipt']['reason'],'CORRECTION_CONTEXT_CHANGED')

    def test_delivery_preview_preserves_real_writer_gate(self):
        from unittest.mock import patch
        import intervals_ci_contract as contract
        job,plan,observed,run=self._validation_fixture()
        with patch.object(c.intervals_functional,'run',return_value=observed):
            self.assertEqual(run()['state'],'PASSED')
        with j.db() as conn:
            before=list(conn.iterdump())
            with patch.object(contract,'BASELINE_SHA','a'*40):
                preview=c.correction_delivery_preview(conn,job_id=job,
                    trusted_parent_sha='a'*40,trusted_now=201)
            self.assertEqual(preview['repository'],contract.REPOSITORY)
            self.assertEqual(preview['functional_cases'],157)
            self.assertFalse(preview['delivery_authorized'])
            self.assertEqual(preview['exact_head_ci'],'NOT_RUN')
            self.assertNotIn('content',json.dumps(preview))
            self.assertEqual(before,list(conn.iterdump()))
            with self.assertRaisesRegex(ValueError,'CORRECTION_DELIVERY_BASE_MISMATCH'):
                c.correction_delivery_preview(conn,job_id=job,
                    trusted_parent_sha='a'*40,trusted_now=201)
            conn.execute("UPDATE codex_correction_validation SET receipt='{}'")
            with self.assertRaises(ValueError):
                c.correction_delivery_preview(conn,job_id=job,
                    trusted_parent_sha='a'*40,trusted_now=201)
        self.assertFalse(j.run_next())

if __name__=='__main__':unittest.main()
