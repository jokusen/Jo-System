"""Offline evidence only: real Git/config; GitHub responses are simulated."""
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import acceptance_workflow as wf
import codex_jobs as jobs
import github_delivery as delivery
import github_broker as broker
import software_acceptance_config as config

REPO='jo-reference-owner/jotasks-reference-smoke'
PROFILE='isolated-jo-operator-v1'

class SelfHostedTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(callable(getattr(wf,"content",None)), "Missing explicit pinned runner profile")

    def runtime(self, **changes):
        return delivery.Runtime(REPO,'main','b'*40,(wf.NAME,),Mock(),
                                runner_profile=PROFILE,runner_id=25,**changes)

    def test_profile_rejects_other_repositories_and_arbitrary_labels(self):
        runtime=self.runtime(); runtime.validate()
        for change in ({'repository':'jo-reference-owner/JoTasks'}, {'runner_profile':'self-hosted'},
                       {'runner_profile':['self-hosted','anything']}, {'runner_id':True},
                       {'runner_id':0}, {'runner_id':None}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(runtime,**change).validate()
        with self.assertRaises(ValueError):
            replace(runtime,runner_profile='hosted-v1').validate()

    def test_workflow_pins_pr_head_repo_checkout_and_resource_deadline(self):
        text=wf.content(PROFILE)
        self.assertIn('runs-on: [self-hosted, jtci-990000000007-20261023]',text)
        self.assertIn('ref: ${{ github.event.pull_request.head.sha }}',text)
        self.assertIn('timeout-minutes: 5',text)
        self.assertIn('persist-credentials: false',text)
        self.assertIn('actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683',text)
        self.assertIn('github.event.pull_request.head.repo.full_name',text)
        self.assertNotIn('workflow_dispatch',text)
        self.assertEqual(wf.content('hosted-v1'),wf.CONTENT)
        with self.assertRaises(ValueError): wf.content('arbitrary-label')

    def test_snapshot_profile_is_explicit_and_config_needs_broker(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); cfg=root/'cfg'; cfg.mkdir(mode=0o700)
            data=root/'data'; data.mkdir()
            scratch=data/'software-acceptance'; scratch.mkdir(mode=0o700)
            source=scratch/'source'; source.mkdir()
            jobs._git(source,'init','-q')
            (source/'README.md').write_text('Disposable acceptance\n')
            path=source/wf.PATH; path.parent.mkdir(parents=True)
            path.write_text(wf.content(PROFILE))
            jobs._git(source,'add','README.md',wf.PATH)
            jobs._git(source,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','baseline')
            parent=jobs._git(source,'rev-parse','HEAD')
            self.assertIsNotNone(jobs._snapshot(source,parent,PROFILE)[4])
            with self.assertRaises(ValueError): jobs._snapshot(source,parent)
            policy=dict(schema='jotasks-software-acceptance-v1',approved=True,
                        repository=REPO,parent_sha=parent,runner_profile=PROFILE,runner_id=25,
                        broker_socket=str(cfg/'broker.sock'))
            target=cfg/'software-acceptance.json'
            def load():
                target.write_text(json.dumps(policy)); target.chmod(0o600)
                return config.load(cfg,data)
            with patch.object(delivery,'GitHubCLI',side_effect=AssertionError('no gh')):
                local,remote=load()
                self.assertEqual(local.runner_profile,PROFILE)
                self.assertEqual(remote.runner_id,25)
                del policy['broker_socket']
                with self.assertRaises(ValueError): load()

    def test_durable_target_and_ipc_bind_runner_identity(self):
        runtime=self.runtime()
        self.assertNotEqual(delivery.target(runtime),delivery.target(replace(runtime,runner_id=26)))
        self.assertNotEqual(delivery.target(runtime),delivery.target(replace(runtime,runner_profile='hosted-v1',runner_id=None)))
        self.assertEqual(json.loads(delivery.target(runtime))[-2:],[PROFILE,25])

    def test_ci_requires_actual_successful_job_on_bound_runner(self):
        runtime=self.runtime(); adapter=object.__new__(delivery.GitHubCLI)
        run=dict(id=123,run_attempt=1,head_sha='c'*40,status='completed',conclusion='success')
        job=dict(name='smoke',head_sha='c'*40,status='completed',conclusion='success',
                 runner_id=25,labels=['self-hosted','Linux','X64','jtci-990000000007-20261023'])
        with patch.object(adapter,'_api',return_value={'total_count':1,'jobs':[job]}) as api:
            self.assertTrue(adapter._runner_job_verified(runtime,run))
            self.assertEqual(api.call_args.args[1],'actions/runs/123/attempts/1/jobs?per_page=100')
        for change in ({'runner_id':24},{'runner_id':True},{'conclusion':'skipped'},
                       {'head_sha':'d'*40},{'labels':['self-hosted']},{'status':'in_progress'}):
            with self.subTest(change=change),patch.object(adapter,'_api',return_value={'total_count':1,'jobs':[{**job,**change}]}):
                self.assertFalse(adapter._runner_job_verified(runtime,run))
        for response in ({'total_count':0,'jobs':[]},{'total_count':2,'jobs':[job]},
                         {'total_count':2,'jobs':[job,job]}):
            with patch.object(adapter,'_api',return_value=response):
                self.assertFalse(adapter._runner_job_verified(runtime,run))

    def test_broker_socket_owner_delivery_and_runner_drift_fail_closed(self):
        import test_github_broker as fixtures
        import threading
        fixture=fixtures.BrokerTests('test_existing_owner_tick_uses_real_socket_and_one_sqlite_writer')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        policy=replace(fixture.policy,repository=REPO,repository_id=wf.REPOSITORY_ID,
                       runner_profile=PROFILE,runner_id=25,writes_enabled=True)
        with self.assertRaises(ValueError): replace(policy,repository_id=123).validate()
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp).chmod(0o700); path=Path(tmp)/'broker.sock'
            auth=broker.Authority(policy,fixture.remote,
                identity=lambda:dict(id=wf.REPOSITORY_ID,full_name=REPO,private=True,archived=False))
            with broker.Listener(path,auth) as listener:
                stop=threading.Event(); thread=threading.Thread(target=listener.serve,args=(stop,));thread.start()
                try:
                    runtime=replace(self.runtime(),transport=broker.Client(path))
                    with self.assertRaises(RuntimeError):
                        runtime.transport.inspect(replace(runtime,runner_id=26),fixture.artifact)
                    delivery.tick(fixture.jotasks.db,runtime,fixture.jotasks.now)
                    self.assertEqual(fixture.fixture.row()['last_outcome'],'waiting_ci')
                    fixture.remote.ci=True
                    delivery.tick(fixture.jotasks.db,runtime,fixture.jotasks.now)
                    self.assertEqual(fixture.fixture.row()['status'],'done')
                    self.assertEqual(fixture.remote.writes,['branch','file','pr'])
                finally: stop.set();thread.join(3)
                self.assertFalse(thread.is_alive())

    def test_inspect_cannot_accept_successful_run_without_matching_actual_job(self):
        import hashlib
        import base64
        artifact=dict(task_id='a'*32,branch='feature/codex-smoke-'+'a'*32,
                      files=[{'sha256':hashlib.sha256(b'def answer():\n    return 42\n').hexdigest()}])
        adapter=object.__new__(delivery.GitHubCLI);runtime=replace(self.runtime(),transport=adapter)
        job=dict(name='smoke',head_sha='c'*40,status='completed',conclusion='success',
                 runner_id=25,labels=['self-hosted',wf.RUNNER_LABEL])
        run=dict(id=123,run_attempt=1,head_sha='c'*40,event='pull_request',path=wf.PATH,
                 name=wf.NAME,pull_requests=[{'number':7}],status='completed',conclusion='success')
        def api(rt,path,payload=None,**kwargs):
            self.assertIsNone(payload,'inspect must never mutate')
            if path=='git/ref/heads/main': return {'object':{'sha':'b'*40}}
            if path.startswith('git/ref/heads/'): return {'object':{'sha':'c'*40}}
            if path=='commits/'+'c'*40:
                return dict(parents=[{'sha':'b'*40}],commit={'message':'JoTasks '+'a'*32},
                            files=[{'filename':'smoke.py','status':'added'}])
            if path.startswith('contents/smoke.py'):
                return {'content':base64.b64encode(b'def answer():\n    return 42\n').decode()}
            if path.startswith('pulls?'):
                return [dict(state='open',draft=True,head={'sha':'c'*40,'repo':{'full_name':REPO}},
                             base={'ref':'main','sha':'b'*40},body='<!-- jotasks:'+'a'*32+' -->',number=7)]
            if path.startswith('actions/runs?'): return {'total_count':1,'workflow_runs':[run]}
            if path=='actions/runs/123/attempts/1/jobs?per_page=100': return {'total_count':1,'jobs':[job]}
            self.fail('Unexpected endpoint '+path)
        with patch.object(adapter,'_api',side_effect=api):
            self.assertTrue(adapter.inspect(runtime,artifact)['ci_passed'])
            job['runner_id']=24
            self.assertFalse(adapter.inspect(runtime,artifact)['ci_passed'])
            job['runner_id']=25
            run['event']='workflow_dispatch'
            with self.assertRaisesRegex(ValueError,'CI_HEAD_MISMATCH'): adapter.inspect(runtime,artifact)

    def test_changed_runner_permanently_blocks_existing_journal_target(self):
        import test_github_delivery as fixtures
        fixture=fixtures.DeliveryTests('test_exact_head_ci_and_duplicate')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        remote=fixtures.Remote(); runtime=replace(self.runtime(),transport=remote)
        delivery.tick(fixtures.jotasks.db,runtime,fixtures.jotasks.now)
        self.assertEqual(fixture.row()['last_outcome'],'waiting_ci')
        remote.ci=True
        delivery.tick(fixtures.jotasks.db,replace(runtime,runner_id=26),fixtures.jotasks.now)
        self.assertEqual(fixture.row()['last_outcome'],'delivery_blocked')
        self.assertIn('TARGET_SCOPE_OR_REMOTE_VERIFICATION_FAILED',fixture.row()['result'])
        delivery.tick(fixtures.jotasks.db,runtime,fixtures.jotasks.now)
        self.assertEqual(fixture.row()['last_outcome'],'delivery_blocked')
        self.assertEqual(remote.writes,['branch','file','pr'])
