"""Real temporary owner SQLite; root/GitHub are simulated, no live actions."""
import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import codex_jobs,jotasks,runner_owner,runner_start

class OwnerTests(unittest.TestCase):
    def setUp(self):
        # Only the binary-transport boundary is inert. SQLite and intent/recovery
        # logic remain real; accidental GitHub operations on this object fail.
        gh=patch.object(runner_owner,'gh_transport',return_value=object())
        gh.start();self.addCleanup(gh.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        p=patch.multiple(jotasks,DATA=root/'data',DB=root/'data/jobs.sqlite3',CFG=root/'cfg',CONF=root/'cfg/config.json',BOOT=root/'cfg/pair')
        p.start();self.addCleanup(p.stop);jotasks.init()
        self.job=jotasks.queue_codex_task(codex_jobs.Task('a'*32,runner_start.PARENT,kind='local_software_smoke'))
        artifact=dict(task_id='a'*32,parent_sha=runner_start.PARENT,branch='feature/codex-smoke-'+'a'*32,
            files=[{'path':'smoke.py','content':'def answer():\n    return 42\n','sha256':hashlib.sha256(b'def answer():\n    return 42\n').hexdigest()}],
            tests={'answer_returns_42':True},delivery_status='NOT_DELIVERED')
        with jotasks.db() as c:codex_jobs._finish(c,self.job,'DELIVERY_READY','VERIFIED_LOCAL',jotasks.now(),**artifact)
        self.calls=[]
        def transport(operation,binding):
            self.calls.append(operation)
            with jotasks.db() as c:
                row=c.execute('SELECT * FROM runner_stages').fetchone()
                self.assertEqual(json.loads(row['binding']),binding)
                self.assertEqual(row['phase'],'START_INTENT')
            raise TimeoutError('unknown root outcome')
        self.owner=runner_owner.Owner(jotasks.DB,root,root,transport)
        self.addCleanup(self.owner._journal_guard.close)
    def test_start_intent_is_committed_and_timeout_never_retries_start(self):
        self.assertIsNone(self.owner.tick(jotasks.db))
        restarted=runner_owner.Owner(jotasks.DB,Path('/unused'),Path('/unused'),self.owner.transport)
        self.addCleanup(restarted._journal_guard.close)
        self.assertIsNone(restarted.tick(jotasks.db))
        self.assertEqual(self.calls,['start','status'])
    def test_root_pending_phase_is_visible_without_replaying_start(self):
        def pending(operation,binding):
            self.calls.append(operation)
            return {'binding':binding,'phase':'START_INTENT','runner_id':None}
        self.owner.transport=pending
        self.owner.tick(jotasks.db);self.owner.tick(jotasks.db)
        with jotasks.db() as c:
            row=c.execute('SELECT phase,reason FROM runner_stages WHERE job_id=?',(self.job,)).fetchone()
        self.assertEqual(tuple(row),('START_INTENT','ROOT_PHASE_START_INTENT'))
        self.assertEqual(self.calls,['start','status'])

    def test_positive_unclaimed_reconciliation_preserves_original_intent(self):
        self.owner.tick(jotasks.db)
        with jotasks.db() as c:before=c.execute('SELECT binding FROM runner_stages').fetchone()[0]
        def reconciled(operation,binding):
            self.calls.append(operation)
            return {'binding':binding,'phase':'UNCLAIMED_REMOTE_CLEAN' if operation=='status' else 'START_INTENT','runner_id':None}
        self.owner.transport=reconciled
        self.owner.tick(jotasks.db)
        with jotasks.db() as c:after=c.execute('SELECT binding FROM runner_stages').fetchone()[0]
        self.assertEqual(before,after)
        self.assertEqual(self.calls,['start','status','start'])

    def test_cancelled_task_requests_cleanup_instead_of_status(self):
        self.owner.tick(jotasks.db)
        with jotasks.db() as c:c.execute("UPDATE jobs SET status='cancelled' WHERE id=?",(self.job,))
        self.owner.tick(jotasks.db)
        self.assertEqual(self.calls,['start','cleanup'])
    def test_worker_idle_ticks_do_not_postpone_next_lifecycle_poll(self):
        with patch.object(jotasks,'RUNNER_OWNER',self.owner),patch.object(jotasks,'DELIVERY_RUNTIME',None),patch.object(jotasks,'_DELIVERY_NEXT_POLL',0):
            with patch.object(jotasks.time,'monotonic',return_value=100):jotasks.run_next()
            with patch.object(jotasks.time,'monotonic',return_value=102):jotasks.run_next()
            with patch.object(jotasks.time,'monotonic',return_value=131):jotasks.run_next()
        self.assertEqual(self.calls,['start','status'])

    def test_mutated_artifact_cannot_request_root_start(self):
        with jotasks.db() as c:
            c.execute("UPDATE codex_tasks SET receipt='{}' WHERE job_id=?",(self.job,))
        with self.assertRaises((ValueError,KeyError)):self.owner.tick(jotasks.db)
        self.assertEqual(self.calls,[])
    def test_owner_loop_invokes_automatic_lifecycle(self):
        self.assertTrue(hasattr(jotasks,'RUNNER_OWNER'),'automatic lifecycle not wired into existing owner')
        with patch.object(jotasks,'RUNNER_OWNER',self.owner),patch.object(jotasks,'DELIVERY_RUNTIME',None),patch.object(jotasks,'_DELIVERY_NEXT_POLL',0):
            jotasks.run_next()
        self.assertEqual(self.calls,['start'])

class LifecycleWarningTests(unittest.TestCase):
    def test_before_intent_failure_reports_only_error_class(self):
        import contextlib,io
        class BrokenOwner:
            def tick(self,db):raise ValueError('SECRET_SHOULD_NOT_BE_LOGGED')
        output=io.StringIO()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with patch.multiple(jotasks,DATA=root/'data',DB=root/'data/jobs.sqlite3',CFG=root/'cfg',CONF=root/'cfg/config.json',BOOT=root/'cfg/pair',RUNNER_OWNER=BrokenOwner(),DELIVERY_RUNTIME=None,_DELIVERY_NEXT_POLL=0):
                jotasks.init()
                with contextlib.redirect_stdout(output):jotasks.run_next()
        self.assertIn('Runner lifecycle warning: ValueError',output.getvalue())
        self.assertNotIn('SECRET_SHOULD_NOT_BE_LOGGED',output.getvalue())

class RootPeerNamespaceTests(unittest.TestCase):
    def test_root_peer_requires_exact_system_service_pid_in_both_namespaces(self):
        check=getattr(runner_owner,'validate_root_peer',None)
        self.assertTrue(callable(check),'missing mapped-root peer verification')
        self.assertTrue(check((42,0,0),42,'0 0 4294967295\n'))
        self.assertTrue(check((42,65534,65534),42,'1000 1000 1\n'))
        for cred,pid,mapping in [((43,65534,65534),42,'1000 1000 1'),((42,1000,1000),42,'1000 1000 1'),((42,65534,65534),42,'0 0 4294967295')]:
            with self.assertRaises(ValueError):check(cred,pid,mapping)
