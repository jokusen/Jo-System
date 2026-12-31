"""Persistent owner tests, explicitly simulated remote (not live GitHub)."""
import hashlib
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import jotasks
import codex_jobs
import acceptance_workflow
try:
    import github_delivery as delivery
except ImportError:
    delivery = None


class Remote:
    def __init__(self, lose='', apply=True):
        self.base = 'b'*40
        self.head = None
        self.pr = None
        self.ci = False
        self.writes = []
        self.lose, self.apply = lose, apply

    def inspect(self, runtime, artifact):
        return dict(base_sha=self.base, head_sha=self.head,
                    file_verified=self.head == 'c'*40, pr=self.pr, ci_passed=self.ci)

    def write(self, operation, runtime, artifact, *, allow_write):
        if not allow_write(): raise ValueError('cancelled')
        self.writes.append(operation)
        if self.apply:
            if operation == 'branch': self.head = 'b'*40
            if operation == 'file': self.head = 'c'*40
            if operation == 'pr': self.pr = 7
        if operation == self.lose:
            raise TimeoutError('SECRET raw provider error')


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        p = patch.multiple(jotasks, DATA=root/'data', DB=root/'data/jobs.sqlite3',
            CFG=root/'cfg', CONF=root/'cfg/config.json', BOOT=root/'cfg/pair')
        p.start(); self.addCleanup(p.stop)
        jotasks.init()
        self.task = codex_jobs.Task('a'*32, 'b'*40)
        self.job = jotasks.queue_codex_task(self.task)
        self.artifact = dict(task_id=self.task.request_id, parent_sha=self.task.parent_sha,
            branch='feature/codex-smoke-'+self.task.request_id,
            files=[dict(path='smoke.py', content='def answer():\n    return 42\n',
                sha256=hashlib.sha256(b'def answer():\n    return 42\n').hexdigest())],
            tests={'answer_returns_42': True}, delivery_status='NOT_DELIVERED')
        self.save()

    def save(self):
        with jotasks.db() as conn:
            codex_jobs._finish(conn, self.job, 'DELIVERY_READY', 'VERIFIED_LOCAL',
                               jotasks.now(), **self.artifact)

    def runtime(self, remote):
        self.assertIsNotNone(delivery, 'Missing integrated GitHub delivery')
        return delivery.Runtime('jo-reference-owner/acceptance', 'main', 'b'*40, (acceptance_workflow.NAME,), remote)

    def row(self):
        return jotasks.list_jobs()[0]

    def test_task_bound_delivery_does_not_touch_other_waiting_task(self):
        second=jotasks.queue_codex_task(codex_jobs.Task('d'*32,'b'*40))
        artifact=self.artifact|{'task_id':'d'*32,'branch':'feature/codex-smoke-'+'d'*32}
        with jotasks.db() as c:codex_jobs._finish(c,second,'DELIVERY_READY','VERIFIED_LOCAL',jotasks.now(),**artifact)
        remote=Remote();runtime=self.runtime(remote)
        delivery.tick(jotasks.db,runtime,jotasks.now,job_id=self.job)
        delivery.tick(jotasks.db,runtime,jotasks.now,job_id=self.job)
        with jotasks.db() as c:
            self.assertEqual(c.execute('SELECT last_outcome FROM jobs WHERE id=?',(second,)).fetchone()[0],'delivery_pending')
            self.assertIsNone(c.execute('SELECT * FROM github_deliveries WHERE job_id=?',(second,)).fetchone())

    def test_exact_head_ci_and_duplicate(self):
        remote = Remote(); runtime = self.runtime(remote)
        delivery.tick(jotasks.db, runtime, jotasks.now)
        self.assertEqual(self.row()['last_outcome'], 'waiting_ci')
        self.assertEqual(remote.writes, ['branch', 'file', 'pr'])
        remote.ci = True
        delivery.tick(jotasks.db, runtime, jotasks.now)
        self.assertEqual(self.row()['status'], 'done')
        result = json.loads(self.row()['result'])
        self.assertEqual(result['commit_sha'], 'c'*40)
        self.assertEqual(result['task_id'], self.task.request_id)
        self.assertEqual(result['pr_number'], 7)
        self.assertFalse(delivery.tick(jotasks.db, runtime, jotasks.now))
        self.assertEqual(remote.writes, ['branch', 'file', 'pr'])

    def test_restart_reconciles_applied_timeout_without_repeating_write(self):
        remote = Remote(lose='branch'); runtime = self.runtime(remote)
        delivery.tick(jotasks.db, runtime, jotasks.now)
        self.assertEqual(self.row()['last_outcome'], 'delivery_uncertain')
        jotasks.init(recover_running=True)
        remote.lose = ''
        delivery.tick(jotasks.db, runtime, jotasks.now)
        self.assertEqual(remote.writes, ['branch', 'file', 'pr'])
        self.assertEqual(self.row()['last_outcome'], 'waiting_ci')

    def test_unknown_absent_write_never_retries(self):
        remote = Remote(lose='branch', apply=False); runtime = self.runtime(remote)
        delivery.tick(jotasks.db, runtime, jotasks.now)
        remote.lose = ''
        for _ in range(3): delivery.tick(jotasks.db, runtime, jotasks.now)
        self.assertEqual(remote.writes, ['branch'])
        self.assertEqual(self.row()['last_outcome'], 'delivery_uncertain')
        self.assertNotIn('SECRET', self.row()['result'])

    def test_intervals_never_inherits_smoke_delivery_authority(self):
        # A fully shaped 157-case receipt is still not the fixed answer42 grant.
        source = 'def merge_intervals(intervals):\\n    return []\\n'
        self.artifact['files'] = [dict(
            path='intervals.py', content=source,
            sha256=hashlib.sha256(source.encode()).hexdigest())]
        self.artifact['tests'] = {'intervals_157_cases': True}
        self.artifact['functional_tests'] = 'PASSED'
        self.artifact['independent_review'] = 'APPROVED'
        self.save()
        remote = Remote()
        self.assertTrue(delivery.tick(jotasks.db, self.runtime(remote), jotasks.now))
        self.assertEqual(remote.writes, [])
        self.assertEqual(self.row()['last_outcome'], 'delivery_blocked')

    def test_wrong_hash_rejected_before_write(self):
        self.artifact['files'][0]['sha256'] = '0'*64
        self.save()
        remote = Remote(); runtime = self.runtime(remote)
        delivery.tick(jotasks.db, runtime, jotasks.now)
        self.assertEqual(remote.writes, [])
        self.assertEqual(self.row()['last_outcome'], 'delivery_blocked')

    def test_stale_base_rejected(self):
        remote = Remote(); remote.base = 'e'*40
        runtime = self.runtime(remote)
        delivery.tick(jotasks.db, runtime, jotasks.now)
        self.assertEqual(self.row()['status'], 'paused')
        self.assertEqual(remote.writes, [])

    def test_completed_delivery_cannot_revert_to_pending_on_manual_requeue(self):
        remote = Remote(); remote.ci = True
        runtime = self.runtime(remote)
        delivery.tick(jotasks.db, runtime, jotasks.now)
        before = self.row()['result']
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='queued' WHERE id=?", (self.job,))
        with patch.object(codex_jobs.provider, 'run_software_smoke',
                          side_effect=AssertionError('model must not replay')):
            jotasks.run_next()
        self.assertEqual(self.row()['status'], 'done')
        self.assertEqual(self.row()['result'], before)

    def test_existing_owner_process_polls_delivery_without_relaunching_executor(self):
        remote = Remote(); remote.ci = True
        runtime = self.runtime(remote)
        with patch.object(jotasks, 'DELIVERY_RUNTIME', runtime, create=True), \
             patch.object(jotasks, '_DELIVERY_NEXT_POLL', 0):
            self.assertTrue(jotasks.run_next())
        self.assertEqual(self.row()['status'], 'done')

    def test_git_transport_pins_parent_and_uses_only_nonforced_ref_update(self):
        self.runtime(Remote())
        adapter = object.__new__(delivery.GitHubCLI)
        runtime = self.runtime(adapter)
        calls = []
        def api(rt, path, payload=None, **kwargs):
            calls.append((path, payload, kwargs))
            if path == 'git/commits/'+runtime.parent_sha:
                return {'tree': {'sha': '1'*40}}
            if path == 'git/trees/'+'1'*40:
                return {'tree': [dict(path='README.md',mode='100644',type='blob',size=20)]}
            if path == 'git/trees/'+'1'*40+'?recursive=1':
                return {'tree': [dict(path=p,mode='100644',sha='2'*40,size=20)
                    for p in ('README.md','.github','.github/workflows',acceptance_workflow.PATH)]}
            if path == 'git/blobs/'+'2'*40:
                import base64
                return {'content':base64.b64encode(acceptance_workflow.CONTENT.encode()).decode()}
            if path.startswith('git/ref/'):
                return {'object': {'sha': runtime.parent_sha}}
            return {'sha': 'c'*40}
        with patch.object(adapter, '_api', side_effect=api):
            adapter.write('file', runtime, self.artifact,allow_write=lambda:True)
        commits = [p for path,p,k in calls if path == 'git/commits']
        self.assertEqual(commits[0]['parents'], [runtime.parent_sha])
        self.assertEqual(calls[-1][1], dict(sha='c'*40, force=False))
        self.assertEqual(calls[-1][2], dict(method='PATCH'))
        # A cancel acknowledged after the blob POST forbids tree/commit/ref.
        calls.clear()
        allowed=[True]
        def cancel_after_blob(rt,path,payload=None,**kwargs):
            result=api(rt,path,payload,**kwargs)
            if path=='git/blobs': allowed[0]=False
            return result
        with patch.object(adapter,'_api',side_effect=cancel_after_blob),self.assertRaises(ValueError):
            adapter.write('file',runtime,self.artifact,allow_write=lambda:allowed[0])
        self.assertEqual([path for path,p,k in calls if p is not None],['git/blobs'])

    def test_cancellation_during_transport_prevents_following_write(self):
        remote = Remote(); runtime = self.runtime(remote)
        write = remote.write
        def cancel(*args,**kwargs):
            write(*args,**kwargs)
            with jotasks.db() as conn:
                conn.execute("UPDATE jobs SET status='cancelled' WHERE id=?", (self.job,))
        remote.write = cancel
        delivery.tick(jotasks.db, runtime, jotasks.now)
        self.assertEqual(remote.writes, ['branch'])
        self.assertEqual(self.row()['status'], 'cancelled')

    def test_uncertain_job_does_not_starve_later_delivery(self):
        remote = Remote(lose='branch',apply=False); runtime = self.runtime(remote)
        delivery.tick(jotasks.db,runtime,jotasks.now)
        task=codex_jobs.Task('d'*32,'b'*40)
        second=jotasks.queue_codex_task(task)
        artifact={**self.artifact,'task_id':task.request_id,
                  'branch':'feature/codex-smoke-'+task.request_id}
        with jotasks.db() as conn:
            codex_jobs._finish(conn,second,'DELIVERY_READY','VERIFIED_LOCAL',jotasks.now(),**artifact)
        remote.lose=''; remote.apply=True
        delivery.tick(jotasks.db,runtime,jotasks.now)
        rows={r['id']:r for r in jotasks.list_jobs()}
        self.assertEqual(rows[self.job]['last_outcome'],'delivery_uncertain')
        self.assertEqual(rows[second]['last_outcome'],'waiting_ci')

class PinnedExecutableTests(unittest.TestCase):
    def test_unmapped_owner_needs_exact_trusted_digest_and_safe_modes(self):
        import os
        with tempfile.TemporaryDirectory() as temp:
            file=Path(temp)/'gh';file.write_bytes(b'# trusted fixture\n');file.chmod(0o755)
            digest=hashlib.sha256(file.read_bytes()).hexdigest()
            with patch('os.getuid',return_value=os.getuid()+100):
                with self.assertRaises(ValueError):delivery.GitHubCLI(file)
                self.assertEqual(delivery.GitHubCLI(file,expected_sha256=digest).executable,str(file))
                file.write_bytes(b'# replaced fixture\n')
                with self.assertRaises(ValueError):delivery.GitHubCLI(file,expected_sha256=digest)
                file.write_bytes(b'# trusted fixture\n');file.chmod(0o777)
                with self.assertRaises(ValueError):delivery.GitHubCLI(file,expected_sha256=digest)
