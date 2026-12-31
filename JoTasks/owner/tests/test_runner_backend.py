import io,json,tempfile,unittest
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ops/runner'))
import backend

class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);(self.root/'runner/payload').mkdir(parents=True)
        self.b=backend.Backend();self.b.authorized=lambda binding:True
        self.writes=io.StringIO()
        class Runner:
            stdin=self.writes
            def wait(self,timeout):return 0
        self.b.runner=Runner()
        self.binding={'task_id':'a'*32}
        self.head='b'*40;self.source=b'def answer():\n    return 42\n';self.cancel_at_jobs=False
    def gh(self,args):
        import base64
        path=args[0]
        if '/pulls?state=' in path or '/pulls/2' in path:
            pr={'number':2,'draft':True,'base':{'sha':backend.cap.PARENT},'head':{'sha':self.head,'repo':{'id':990000000007}}}
            return [pr] if '?' in path else pr
        if '/commits/main' in path:return {'sha':backend.cap.PARENT}
        if '/commits/' in path:return {'parents':[{'sha':backend.cap.PARENT}],'files':[{'filename':'smoke.py'}]}
        if '/contents/' in path:return {'content':base64.b64encode(self.source).decode()}
        if '/workflows/' in path:return {'workflow_runs':[{'id':10,'run_attempt':1,'head_sha':self.head}]}
        if '/jobs' in path:
            if self.cancel_at_jobs:self.b.authorized=lambda binding:False
            return {'jobs':[{'id':11,'name':'smoke','status':'queued'}]}
        raise AssertionError(path)
    def run_monitor(self):
        # Avoid repeated network polling; all evidence is simulated immediately.
        with patch.object(backend.iso,'gh',side_effect=self.gh),patch.object(backend.iso,'BASE',self.root),patch.object(self.b.stop,'wait',return_value=False):
            self.b._monitor(self.binding,28)
    def test_exact_canonical_artifact_can_release_only_one_job(self):
        self.run_monitor()
        self.assertIsNone(self.b.error)
        self.assertEqual(json.loads(self.writes.getvalue()),{'mode':'run-approved-pr'})
        self.assertEqual(json.loads((self.root/'runner/payload/approved-job.json').read_text())['head'],self.head)
    def test_modified_smoke_content_never_reaches_runner(self):
        self.source=b'import os; os.system("id")\n';self.run_monitor()
        self.assertEqual(self.b.error,'ValueError');self.assertEqual(self.writes.getvalue(),'')
        self.assertFalse((self.root/'runner/payload/approved-job.json').exists())
    def test_cancel_during_remote_queries_prevents_job_release(self):
        self.cancel_at_jobs=True;self.run_monitor()
        self.assertEqual(self.b.error,'ValueError');self.assertEqual(self.writes.getvalue(),'')

class PayloadModeTests(unittest.TestCase):
    def test_actual_payload_setup_is_readable_without_group_or_world_writes(self):
        import ast,hashlib,os,stat
        source=(Path(__file__).resolve().parents[1]/'ops/runner/backend.py').read_text()
        tree=ast.parse(source);cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Backend')
        start=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='start')
        end=next(i for i,n in enumerate(start.body) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='sf' for t in n.targets))
        setup=ast.Module(body=start.body[:end],type_ignores=[])
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp)/'session';install=Path(temp)/'installed';install.mkdir()
            (install/'isolation.py').write_bytes(b'# trusted test worker\n')
            (install/'runner.tar.gz').write_bytes(b'archive');(install/'tar-compat').write_bytes(b'helper')
            scope=dict(backend.__dict__);scope.update(self=backend.Backend(),binding={'task_id':'a'*32},INSTALL=install)
            previous=os.umask(0o077)
            try:
                with patch.object(backend.iso,'BASE',base),patch.object(backend.iso,'DIGEST',hashlib.sha256(b'archive').hexdigest()),patch.object(backend.iso,'TAR_DIGEST',hashlib.sha256(b'helper').hexdigest()):
                    exec(compile(setup,'actual-payload-setup','exec'),scope)
            finally:os.umask(previous)
            for path in [base]+list(base.rglob('*')):
                if path.is_symlink():continue
                mode=stat.S_IMODE(path.stat().st_mode)
                self.assertEqual(mode&0o022,0,str(path))
                if path.is_dir():self.assertEqual(mode&0o555,0o555,str(path))
            for name in ('ipc/allowed','runner/payload/installer.py','proxy/payload/installer.py'):
                self.assertEqual((base/name).stat().st_mode&0o444,0o444,name)

class PriorAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.task='a'*32;self.head='b'*40
        self.binding=dict(schema='jotasks-runner-stage-v1',repository=backend.cap.REPOSITORY,repository_id=backend.cap.REPOSITORY_ID,
            parent_sha=backend.cap.PARENT,workflow_sha256=backend.cap.WORKFLOW_SHA256,runner_label=backend.cap.LABEL,
            task_id=self.task,artifact_sha256='c'*64,stage_intent='d'*64,phase='DELIVERY_READY')
        self.pr={'number':2,'draft':True,'base':{'sha':backend.cap.PARENT},'head':{'sha':self.head,'ref':'feature/codex-smoke-'+self.task,'repo':{'id':backend.cap.REPOSITORY_ID}}}
        self.claim={'binding':self.binding,'phase':'CLEANED','runner_id':28,'evidence':{'approved_job':{'task_id':self.task,'run_id':10,'job_id':11,'head':self.head,'pr':2},'runner_exit':0}}
        self.run={'id':10,'run_attempt':1,'head_sha':self.head,'event':'pull_request','status':'completed','conclusion':'success'}
        self.job={'id':11,'name':'smoke','runner_id':28,'status':'completed','conclusion':'success','head_sha':self.head}
    def check(self):
        path=self.root/(self.task+'.json');path.write_text(json.dumps(self.claim));path.chmod(0o600)
        def gh(args):
            if '/attempts/1/jobs' in args[0]:return {'jobs':[self.job]}
            return {'workflow_runs':[self.run]}
        fn=getattr(backend,'completed_prior_pr',None)
        self.assertTrue(callable(fn),'missing attested prior PR reconciliation')
        with patch.object(backend,'STATE',self.root),patch.object(backend.iso,'gh',side_effect=gh):return fn(self.pr)
    def test_cleaned_attested_successful_exact_prior_pr_does_not_block_next_task(self):
        self.assertTrue(self.check())
    def test_changed_prior_head_is_rejected(self):
        self.pr['head']['sha']='e'*40;self.assertFalse(self.check())
    def test_uncleaned_claim_is_rejected(self):
        self.claim['phase']='REGISTERED';self.assertFalse(self.check())
    def test_external_rerun_is_rejected(self):
        self.run['run_attempt']=2;self.assertFalse(self.check())
    def test_nonmatching_runner_is_rejected(self):
        self.job['runner_id']=99;self.assertFalse(self.check())
    def test_pending_run_is_rejected(self):
        self.run.update(status='queued',conclusion=None);self.assertFalse(self.check())
