import json,unittest
from dataclasses import replace
import acceptance_workflow as wf,github_delivery as gd,github_broker as gb,jotasks
from test_ci_profiles import profile
import test_github_delivery as fixtures
Remote=fixtures.Remote

class ManagedDelivery(unittest.TestCase):
    setUp=fixtures.DeliveryTests.setUp
    save=fixtures.DeliveryTests.save
    row=fixtures.DeliveryTests.row
    def runtime(self,remote):
        return gd.Runtime(wf.REPOSITORY,'ci-repeatable-v1','b'*40,(wf.NAME,),remote,wf.MANAGED,123,
            ci_profile=profile(),cleanup_verified=False,
            approved_job=dict(task_id='a'*32,head='c'*40,run_id=41,job_id=42,pr=7))
    def test_exact_head_ci_and_duplicate(self):
        remote=Remote();runtime=self.runtime(remote)
        gd.tick(jotasks.db,runtime,jotasks.now)
        remote.ci=True
        original=remote.inspect
        remote.inspect=lambda *a:dict(original(*a),ci_evidence=dict(run_id=41,job_id=42,runner_id=123,attempt=1,head='c'*40,steps_verified=True))
        gd.tick(jotasks.db,runtime,jotasks.now)
        self.assertEqual(self.row()['status'],'paused')
        self.assertEqual(self.row()['last_outcome'],'waiting_cleanup')
        before=gd.target(runtime)
        runtime=replace(runtime,cleanup_verified=True)
        self.assertEqual(gd.target(runtime),before)
        gd.tick(jotasks.db,runtime,jotasks.now)
        self.assertEqual(self.row()['status'],'done')
        result=json.loads(self.row()['result'])
        self.assertTrue(result['cleanup_verified']);self.assertEqual(result['ci']['run_id'],41)
        self.assertEqual(result['profile_sha256'],profile().fingerprint)
        self.assertFalse(gd.tick(jotasks.db,runtime,jotasks.now))
    def test_green_without_exact_root_job_evidence_never_done(self):
        remote=Remote();remote.ci=True
        runtime=replace(self.runtime(remote),cleanup_verified=True)
        gd.tick(jotasks.db,runtime,jotasks.now)
        self.assertNotEqual(self.row()['status'],'done')
    def test_billing_failure_without_runner_or_steps_never_delivers(self):
        remote=Remote();original=remote.inspect
        remote.inspect=lambda *a:dict(original(*a),ci_state='FAILED')
        runtime=replace(self.runtime(remote),cleanup_verified=True)
        gd.tick(jotasks.db,runtime,jotasks.now)
        self.assertEqual(self.row()['last_outcome'],'ci_failed');self.assertEqual(self.row()['status'],'paused')
        self.assertEqual(remote.writes,['branch','file','pr'])
    # Other inherited cases cover existing durable delivery intent behavior.

class ManagedMetadata(unittest.TestCase):
    def test_exact_bounded_ci_evidence_survives_broker(self):
        seen=dict(base_sha='b'*40,head_sha='c'*40,file_verified=True,pr=7,ci_passed=True,ci_state='PASSED',
            ci_evidence=dict(run_id=41,job_id=42,runner_id=123,attempt=1,head='c'*40,steps_verified=True))
        self.assertEqual(gb.metadata(seen)['ci_evidence'],seen['ci_evidence'])
        for extra in [dict(command='id'),dict(attempt=2),dict(runner_id=True),dict(steps_verified=False)]:
            bad=seen|dict(ci_evidence=seen['ci_evidence']|extra)
            with self.subTest(extra=extra),self.assertRaises(ValueError):gb.metadata(bad)

class ExactCI(unittest.TestCase):
    def setUp(self):
        self.p=profile();self.approved=dict(task_id='a'*32,head='c'*40,run_id=41,job_id=42,pr=7)
        self.runtime=gd.Runtime(wf.REPOSITORY,self.p.base,self.p.parent_sha,(wf.NAME,),Remote(),wf.MANAGED,123,
            ci_profile=self.p,cleanup_verified=True,approved_job=self.approved)
        self.job=dict(id=42,name='smoke',head_sha='c'*40,status='completed',conclusion='success',runner_id=123,
            labels=['self-hosted',self.p.runner_label],steps=[dict(name=n,status='completed',conclusion='success') for n in ['Set up job','Checkout','Verify exact PR head and harmless change','Complete job']])
        self.run=dict(id=41,head_sha='c'*40,run_attempt=1)
        self.cli=object.__new__(gd.GitHubCLI)
    def verify(self):
        self.cli._api=lambda *a,**k:dict(total_count=1,jobs=[self.job])
        return self.cli._runner_job_verified(self.runtime,self.run)
    def test_actual_successful_steps_and_root_job_binding_required(self):
        self.assertTrue(self.verify())
        for key,value in [('runner_id',124),('runner_id',0),('id',99),('head_sha','e'*40),('conclusion','failure'),('steps',[])]:
            old=self.job;self.job=old|{key:value}
            with self.subTest(key=key):self.assertFalse(self.verify())
            self.job=old
        self.run['run_attempt']=2;self.assertFalse(self.verify())
    def test_failed_skipped_test_or_failed_post_step_not_success(self):
        for index,conclusion in [(2,'skipped'),(2,'failure'),(3,'failure')]:
            old=self.job['steps'][index];self.job['steps'][index]=old|dict(conclusion=conclusion)
            with self.subTest(index=index,conclusion=conclusion):self.assertFalse(self.verify())
            self.job['steps'][index]=old

class ManagedOwner(unittest.TestCase):
    def test_existing_owner_uses_consumed_grant_and_positive_root_cleanup(self):
        import tempfile,time
        from pathlib import Path
        from unittest.mock import patch,Mock
        import runner_owner,ci_profiles,codex_jobs
        p=profile()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.multiple(jotasks,DATA=root/'data',DB=root/'data/jobs.sqlite3',CFG=root/'cfg',CONF=root/'cfg/config.json',BOOT=root/'cfg/pair'),patch('ci_profiles.load_registry',return_value=p),patch.object(runner_owner,'gh_transport',return_value=Mock()),patch.object(runner_owner,'InlineBroker',return_value=Mock()):
                jotasks.init();path=root/'cfg/grants';expires=int(time.time())+1200
                path.write_text(json.dumps(dict(schema='jotasks-ci-approvals-v1',approvals=[dict(grant_id='d'*32,profile_sha256=p.fingerprint,expires=expires)])));path.chmod(0o600)
                owner=runner_owner.Owner(jotasks.DB,root,root,profile=p,approvals_path=path)
                self.addCleanup(owner._journal_guard.close)
                with jotasks.db() as conn:
                    job=owner.admit(conn,codex_jobs.Task('a'*32,p.parent_sha,kind='local_software_smoke'),jotasks.now())
                    codex_jobs._finish(conn,job,'DELIVERY_READY','VERIFIED_LOCAL',jotasks.now(),task_id='a'*32,parent_sha=p.parent_sha,branch='feature/codex-smoke-'+'a'*32,
                        files=[dict(path='smoke.py',content='def answer():\n    return 42\n',sha256=__import__('hashlib').sha256(b'def answer():\n    return 42\n').hexdigest())],tests=dict(answer_returns_42=True),delivery_status='NOT_DELIVERED')
                responses=[]
                def transport(op,binding):
                    self.assertEqual(binding['grant_id'],'d'*32)
                    self.assertEqual(binding['profile_sha256'],p.fingerprint)
                    with jotasks.db() as conn:self.assertEqual(json.loads(conn.execute('SELECT binding FROM runner_stages WHERE job_id=?',(job,)).fetchone()[0]),binding)
                    return dict(binding=binding,phase='REGISTERED' if not responses else 'CLEANED',runner_id=123,cleanup_verified=bool(responses),approved_job=None)
                owner.transport=transport
                runtime=owner.tick(jotasks.db);self.assertIsNotNone(runtime);self.assertFalse(runtime.cleanup_verified)
                responses.append(True);runtime=owner.tick(jotasks.db);self.assertTrue(runtime.cleanup_verified)
                with jotasks.db() as conn:self.assertEqual(conn.execute('SELECT count(*) FROM ci_grants').fetchone()[0],1)

class DelayedWorkflow(unittest.TestCase):
    setUp=fixtures.DeliveryTests.setUp
    save=fixtures.DeliveryTests.save
    row=fixtures.DeliveryTests.row
    runtime=ManagedDelivery.runtime
    def test_empty_then_queued_then_success_same_task_delivers_after_cleanup_only(self):
        import base64
        remote=Remote();cli=object.__new__(gd.GitHubCLI);phase=[0]
        run=dict(id=41,run_attempt=1,head_sha='c'*40,event='pull_request',path=wf.PATH,name=wf.NAME,pull_requests=[dict(number=7)],status='queued',conclusion=None)
        job=dict(id=42,name='smoke',head_sha='c'*40,status='completed',conclusion='success',runner_id=123,
            labels=['self-hosted',profile().runner_label],steps=[dict(name=n,status='completed',conclusion='success') for n in ['Set up job','Checkout','Verify exact PR head and harmless change','Complete job']])
        def api(runtime,path,payload=None,**kwargs):
            self.assertIsNone(payload)
            if path=='git/ref/heads/ci-repeatable-v1':return dict(object=dict(sha='b'*40))
            if path.startswith('git/ref/heads/'):return dict(object=dict(sha=remote.head)) if remote.head else None
            if path=='commits/'+'c'*40:return dict(parents=[dict(sha='b'*40)],commit=dict(message='JoTasks '+'a'*32),files=[dict(filename='smoke.py',status='added')])
            if path.startswith('contents/smoke.py'):return dict(content=base64.b64encode(b'def answer():\n    return 42\n').decode())
            if path.startswith('pulls?'):
                return [] if remote.pr is None else [dict(number=7,state='open',draft=True,head=dict(sha='c'*40,repo=dict(full_name=wf.REPOSITORY)),base=dict(ref='ci-repeatable-v1',sha='b'*40),body='<!-- jotasks:'+'a'*32+' -->')]
            if path.startswith('actions/runs?'):
                items=[] if phase[0]==0 else [run if phase[0]==1 else run|dict(status='completed',conclusion='success')]
                return dict(total_count=len(items),workflow_runs=items)
            if path=='actions/runs/41/attempts/1/jobs?per_page=100':return dict(total_count=1,jobs=[job])
            self.fail('Unexpected read '+path)
        cli._api=api;cli.write=remote.write;runtime=self.runtime(cli)
        for stage,expected in [(0,'waiting_ci'),(1,'waiting_ci'),(2,'waiting_cleanup')]:
            phase[0]=stage;self.assertTrue(gd.tick(jotasks.db,runtime,jotasks.now))
            self.assertEqual(self.row()['last_outcome'],expected)
            self.assertEqual(self.row()['status'],'paused')
        self.assertEqual(remote.writes,['branch','file','pr'])
        runtime=replace(runtime,cleanup_verified=True)
        self.assertTrue(gd.tick(jotasks.db,runtime,jotasks.now))
        self.assertEqual(self.row()['status'],'done');self.assertEqual(remote.writes,['branch','file','pr'])
        self.assertLess(len(self.row()['result']),1500)
        with jotasks.db() as conn:self.assertEqual(conn.execute('SELECT count(*) FROM codex_tasks').fetchone()[0],1)
