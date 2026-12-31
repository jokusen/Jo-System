"""Root audit lifecycle exercised offline, including crash/replay boundaries."""
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import runner_start as cap
from test_ci_profiles import profile

class ManagedGate(unittest.TestCase):
    def setUp(self):
        self.p=profile();p=patch('ci_profiles.load_registry',return_value=self.p);p.start();self.addCleanup(p.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        p=self.p
        class Backend:
            audit={}
            def reconcile(self,b):return dict(clean=True,parent_sha=p.parent_sha,workflow_sha256=p.workflow_sha256)
            def start(self,b):return 123
            def cleanup(self,*a):return True
        self.gate=cap.Gate(self.root,Backend(),clock=lambda:1000)
        self.b=dict(schema='jotasks-runner-stage-v2',repository=p.repository,repository_id=p.repository_id,
            task_id='a'*32,parent_sha=p.parent_sha,workflow_sha256=p.workflow_sha256,runner_label=p.runner_label,
            artifact_sha256='b'*64,stage_intent='c'*64,phase='DELIVERY_READY',profile_sha256=p.fingerprint,
            grant_id='d'*32,grant_expires=2000)
    def job(self,**kw):return dict(task_id=self.b['task_id'],head='e'*40,run_id=42,job_id=43,pr=9,**kw)
    def test_managed_profile_must_equal_installed_and_grant_expiry(self):
        self.gate.start(self.b)
        self.assertEqual(self.gate.status(self.b)['phase'],'REGISTERED')
        for k,v in [('profile_sha256','f'*64),('repository_id',True),('grant_id','x'),('grant_expires',True)]:
            with self.subTest(k=k),self.assertRaises(ValueError):cap.validate(self.b|{k:v})
    def test_expired_approval_never_registers(self):
        with self.assertRaises(ValueError):self.gate.start(self.b|{'grant_expires':999})
        self.assertFalse(list(self.root.glob('*.json')))
    def test_grant_tombstone_not_reusable_after_cleanup(self):
        self.gate.start(self.b);self.gate.cleanup(self.b)
        with self.assertRaisesRegex(ValueError,'GRANT_REPLAY'):
            self.gate.start(self.b|{'task_id':'f'*32,'stage_intent':'e'*64})
    def test_job_is_durable_before_release_and_cannot_be_reapproved(self):
        self.gate.start(self.b);self.gate.approve_job(self.b,self.job(),123)
        state=cap.read_state(self.root/(self.b['task_id']+'.json'))
        self.assertEqual(state['evidence']['approved_job'],self.job())
        with self.assertRaises(ValueError):self.gate.approve_job(self.b,self.job(),123)
        self.gate.cleanup(self.b)
        with self.assertRaises(ValueError):self.gate.approve_job(self.b,self.job(),123)
    def test_new_task_cannot_reuse_prior_head_run_or_job(self):
        self.gate.start(self.b);self.gate.approve_job(self.b,self.job(),123);self.gate.cleanup(self.b)
        b=self.b|{'task_id':'f'*32,'stage_intent':'e'*64,'grant_id':'c'*32}
        self.gate.start(b)
        for change in [dict(head='9'*40,job_id=99),dict(head='9'*40,run_id=98),dict(run_id=98,job_id=99)]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.gate.approve_job(b,self.job()|{'task_id':b['task_id']}|change,123)
    def test_wrong_runner_missing_job_keys_and_pending_cleanup_cannot_release(self):
        self.gate.start(self.b)
        with self.assertRaises(ValueError):self.gate.approve_job(self.b,self.job(),124)
        with self.assertRaises(ValueError):self.gate.approve_job(self.b,self.job()|{'command':'id'},123)
        self.gate.backend.cleanup=lambda *a:False
        with self.assertRaises(ValueError):self.gate.cleanup(self.b)
        with self.assertRaises(ValueError):self.gate.approve_job(self.b,self.job(),123)

class SessionIsolation(unittest.TestCase):
    def test_fresh_task_names_and_fixed_namespace_profile(self):
        import importlib.util
        path=Path(__file__).resolve().parents[1]/'ops/runner/isolation.py'
        spec=importlib.util.spec_from_file_location('managed_iso_test',path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        first=dict(task_id='a'*32,parent_sha='b'*40)
        m.configure_session(first);a=(m.BASE,m.UNIT,m.NAME)
        m.configure_session(first|{'task_id':'c'*32});b=(m.BASE,m.UNIT,m.NAME)
        self.assertTrue(all(x!=y for x,y in zip(a,b)))
        self.assertEqual(m.BASE_REF,'ci-repeatable-v1')
        for bad in [first|{'task_id':'../x'},first|{'command':'id'},first|{'parent_sha':True}]:
            with self.assertRaises(ValueError):m.configure_session(bad)

from test_runner_backend import MonitorTests
class ManagedMonitor(MonitorTests):
    def setUp(self):
        super().setUp();self.p=profile()
        self.binding=dict(schema='jotasks-runner-stage-v2',task_id='a'*32,runner_label=self.p.runner_label,workflow_sha256=self.p.workflow_sha256)
        self.b.parent=self.p.parent_sha;self.b.base=self.p.base
        self.approved=[]
        def durable(b,job,rid):
            self.assertEqual(self.writes.getvalue(),'')
            self.assertFalse((self.root/'runner/payload/approved-job.json').exists())
            self.approved.append((job,rid));return True
        self.b.approve_job=durable;self.bad=None
    def gh(self,args):
        import base64
        p=args[0]
        if '/pulls' in p:
            pr=dict(number=2,draft=True,state='open',body='<!-- jotasks:'+self.binding['task_id']+' -->',
                base=dict(sha=self.p.parent_sha,ref=self.p.base),head=dict(sha=self.head,
                ref='feature/codex-smoke-'+self.binding['task_id'],repo=dict(id=self.p.repository_id,full_name=self.p.repository)))
            return [pr] if '?' in p else pr
        if '/commits/'+self.p.base in p:return dict(sha=self.p.parent_sha)
        if '/commits/' in p:return dict(parents=[dict(sha=self.p.parent_sha)],files=[dict(filename='smoke.py',status='added')],commit=dict(message='JoTasks '+self.binding['task_id']))
        if '/contents/.github' in p:return dict(content=base64.b64encode(__import__('acceptance_workflow').content(__import__('acceptance_workflow').MANAGED).encode()).decode())
        if '/contents/' in p:return dict(content=base64.b64encode(self.source).decode())
        if '/workflows/' in p:
            run=dict(id=10,run_attempt=1,head_sha=self.head,event='pull_request',status='queued',conclusion=None,
                path='.github/workflows/smoke.yml',pull_requests=[dict(number=2)])
            if self.bad=='rerun':run['run_attempt']=2
            return dict(total_count=1,workflow_runs=[run])
        if '/jobs' in p:
            if self.cancel_at_jobs:self.b.authorized=lambda b:False
            job=dict(id=11,name='smoke',status='queued',head_sha=self.head,runner_id=0,
                conclusion=None,labels=['self-hosted',self.p.runner_label])
            if self.bad=='assigned':job['runner_id']=99
            if self.bad=='labels':job['labels']=['self-hosted','other']
            return dict(total_count=2 if self.bad=='pagination' else 1,jobs=[job])
        raise AssertionError(p)
    def test_exact_canonical_artifact_can_release_only_one_job(self):
        super().test_exact_canonical_artifact_can_release_only_one_job()
        self.assertEqual(len(self.approved),1)
    def test_rerun_assignment_labels_pagination_never_release(self):
        for bad in ['rerun','assigned','labels','pagination']:
            with self.subTest(bad=bad):
                self.bad=bad;self.run_monitor()
                self.assertEqual(self.writes.getvalue(),'')
                self.assertEqual(self.approved,[])
    def test_failed_durable_journal_never_releases(self):
        self.b.approve_job=lambda *a:False;self.run_monitor()
        self.assertEqual(self.writes.getvalue(),'')

class ManagedPayload(unittest.TestCase):
    def test_actual_managed_payload_assembly_has_only_fixed_nonsecret_session(self):
        import ast,hashlib,os,sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ops/runner'));import backend
        p=profile();binding=dict(schema='jotasks-runner-stage-v2',repository=p.repository,repository_id=p.repository_id,
            task_id='a'*32,parent_sha=p.parent_sha,workflow_sha256=p.workflow_sha256,runner_label=p.runner_label,
            artifact_sha256='b'*64,stage_intent='c'*64,phase='DELIVERY_READY',profile_sha256=p.fingerprint,
            grant_id='d'*32,grant_expires=2000)
        tree=ast.parse((Path(backend.__file__)).read_text());cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Backend')
        start=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='start')
        end=next(i for i,n in enumerate(start.body) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='sf' for t in n.targets))
        setup=ast.Module(body=start.body[:end],type_ignores=[])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);install=root/'install';install.mkdir();base=root/'session'
            for name,data in [('isolation.py',b'#worker'),('runner.tar.gz',b'archive'),('tar-compat',b'helper')]:
                (install/name).write_bytes(data)
            b=backend.Backend();b.approve_job=lambda *a:True
            def configure(value):self.assertEqual(value,dict(task_id='a'*32,parent_sha=p.parent_sha))
            mask=os.umask(0o077)
            try:
                with patch('ci_profiles.load_registry',return_value=p),patch.object(backend.iso,'configure_session',side_effect=configure),patch.object(backend.iso,'BASE',base),patch.object(backend.iso,'DIGEST',hashlib.sha256(b'archive').hexdigest()),patch.object(backend.iso,'TAR_DIGEST',hashlib.sha256(b'helper').hexdigest()):
                    scope=dict(backend.__dict__,self=b,binding=binding,INSTALL=install)
                    exec(compile(setup,'actual-managed-payload','exec'),scope)
            finally:os.umask(mask)
            for role in ['runner','proxy']:
                f=base/role/'payload/session.json'
                self.assertEqual(json.loads(f.read_text()),dict(task_id='a'*32,parent_sha=p.parent_sha))
                self.assertEqual(f.stat().st_mode&0o777,0o444)
            self.assertFalse(list(base.rglob('*token*')))

class ManagedCleanup(unittest.TestCase):
    def test_incomplete_remote_registration_list_never_certifies_cleanup(self):
        import importlib.util
        path=Path(__file__).resolve().parents[1]/'ops/runner/isolation.py'
        spec=importlib.util.spec_from_file_location('cleanup_iso_test',path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        m.configure_session(dict(task_id='a'*32,parent_sha='b'*40))
        with patch.object(m,'gh',return_value=dict(total_count=101,runners=[])):
            self.assertFalse(m.deregister())
        with patch.object(m,'gh',return_value=dict(total_count=0,runners=[])):
            self.assertTrue(m.deregister())

class MinimalRootImports(unittest.TestCase):
    def test_root_profile_import_does_not_load_owner_or_model_modules(self):
        import subprocess,sys
        code="import ci_profiles,sys;assert 'codex_jobs' not in sys.modules;assert 'codex_provider' not in sys.modules"
        subprocess.run([sys.executable,'-B','-c',code],check=True,cwd=Path(__file__).resolve().parents[1],capture_output=True)

class ManagedCrashRecovery(unittest.TestCase):
    setUp=ManagedGate.setUp
    def test_restart_unavailable_runner_and_uncertain_cleanup_never_repeat_start(self):
        calls=[]
        def unavailable(binding):calls.append(binding['task_id']);raise TimeoutError('registration outcome unknown')
        self.gate.backend.start=unavailable
        with self.assertRaises(TimeoutError):self.gate.start(self.b)
        restarted=cap.Gate(self.root,self.gate.backend,clock=lambda:1001)
        self.assertEqual(restarted.status(self.b)['phase'],'START_INTENT')
        with self.assertRaisesRegex(ValueError,'ALREADY_CLAIMED'):restarted.start(self.b)
        self.assertEqual(calls,[self.b['task_id']])
        self.gate.backend.cleanup=lambda *a:False
        with self.assertRaises(ValueError):restarted.cleanup(self.b)
        fresh=self.b|dict(task_id='e'*32,stage_intent='f'*64,grant_id='9'*32)
        with self.assertRaisesRegex(ValueError,'ACTIVE_LEASE'):restarted.start(fresh)
        self.gate.backend.cleanup=lambda *a:True;restarted.cleanup(self.b)
        self.gate.backend.start=lambda b:124
        self.assertEqual(restarted.start(fresh)['runner_id'],124)
        self.assertEqual(restarted.status(self.b)['phase'],'CLEANED')
        self.assertEqual(len(list(self.root.glob('*.json'))),2)
