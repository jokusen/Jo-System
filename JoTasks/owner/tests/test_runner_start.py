import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('runner_start',ROOT/'runner_start.py')

class GateTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SPEC.origin and Path(SPEC.origin).exists(), 'runner start interface missing')
        self.m=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(self.m)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.calls=[]
        class Backend:
            def reconcile(inner,binding):
                self.calls.append('reconcile');return {'clean':True,'parent_sha':self.m.PARENT,'workflow_sha256':self.m.WORKFLOW_SHA256}
            def start(inner,binding):self.calls.append('start');return 28
            def cleanup(inner,binding,runner_id):self.calls.append(('cleanup',runner_id));return True
        self.backend=Backend()
        self.gate=self.m.Gate(Path(self.tmp.name),self.backend,clock=lambda:100)
        self.binding=dict(schema='jotasks-runner-stage-v1',repository_id=990000000007,
             repository='jo-reference-owner/jotasks-reference-smoke',task_id='a'*32,
             parent_sha=self.m.PARENT,workflow_sha256=self.m.WORKFLOW_SHA256,
             runner_label='jtci-990000000007-20261023',artifact_sha256='b'*64,
             stage_intent='c'*64,phase='DELIVERY_READY')
    def test_unclaimed_status_requires_fresh_remote_proof_and_does_not_claim(self):
        self.assertTrue(callable(getattr(self.gate,'unclaimed',None)), 'missing positive unclaimed reconciliation')
        proof=self.gate.unclaimed(self.binding)
        self.assertEqual(proof['phase'],'UNCLAIMED_REMOTE_CLEAN')
        self.assertEqual(self.calls,['reconcile'])
        self.assertFalse((Path(self.tmp.name)/(self.binding['task_id']+'.json')).exists())
        self.gate.start(self.binding)
        with self.assertRaises(ValueError):self.gate.unclaimed(self.binding)
        self.assertEqual(self.calls.count('start'),1)
    def test_unclean_remote_cannot_authorize_an_unclaimed_start(self):
        self.assertTrue(callable(getattr(self.gate,'unclaimed',None)), 'missing positive unclaimed reconciliation')
        self.backend.reconcile=lambda b:{'clean':False,'parent_sha':self.m.PARENT,'workflow_sha256':self.m.WORKFLOW_SHA256}
        with self.assertRaisesRegex(ValueError,'REMOTE_NOT_CLEAN'):self.gate.unclaimed(self.binding)
        self.assertNotIn('start',self.calls)

    def test_valid_binding_registers_once(self):
        out=self.gate.start(self.binding)
        self.assertEqual(out['runner_id'],28)
        self.assertEqual(self.calls,['reconcile','start'])
        with self.assertRaisesRegex(ValueError,'ALREADY_CLAIMED'):self.gate.start(self.binding)
        self.assertEqual(self.calls,['reconcile','start'])
    def test_mutated_scope_never_invokes_backend(self):
        for key,value in [('repository_id',1),('task_id','../x'),('parent_sha','d'*40),
            ('workflow_sha256','e'*64),('runner_label','x'),('phase','queued'),
            ('stage_intent','x'),('command','id')]:
            data=self.binding|{key:value}
            with self.subTest(key=key),self.assertRaises(ValueError):self.gate.start(data)
        self.assertEqual(self.calls,[])
    def test_uncertain_start_is_durable_and_not_retried(self):
        def fail(binding):raise TimeoutError()
        self.backend.start=fail
        with self.assertRaises(TimeoutError):self.gate.start(self.binding)
        restarted=self.m.Gate(Path(self.tmp.name),self.backend,clock=lambda:101)
        with self.assertRaisesRegex(ValueError,'ALREADY_CLAIMED'):restarted.start(self.binding)
        self.assertEqual(restarted.status(self.binding)['phase'],'START_INTENT')
    def test_remote_stale_or_uncertain_preflight_claims_without_start(self):
        self.backend.reconcile=lambda b:{'clean':False,'parent_sha':self.m.PARENT,'workflow_sha256':self.m.WORKFLOW_SHA256}
        with self.assertRaisesRegex(ValueError,'REMOTE_NOT_CLEAN'):self.gate.start(self.binding)
        self.assertNotIn('start',self.calls)
        self.assertEqual(self.gate.status(self.binding)['phase'],'BLOCKED')
    def test_other_active_task_is_excluded(self):
        self.gate.start(self.binding)
        with self.assertRaisesRegex(ValueError,'ACTIVE_LEASE'):self.gate.start(self.binding|{'task_id':'d'*32,'stage_intent':'e'*64})
    def test_cleanup_requires_exact_binding_and_positive_remote_confirmation(self):
        self.gate.start(self.binding)
        with self.assertRaises(ValueError):self.gate.cleanup(self.binding|{'artifact_sha256':'d'*64})
        self.backend.cleanup=lambda *args:False
        with self.assertRaisesRegex(ValueError,'CLEANUP_UNCONFIRMED'):self.gate.cleanup(self.binding)
        self.assertEqual(self.gate.status(self.binding)['phase'],'CLEANUP_INTENT')
        self.backend.cleanup=lambda *args:True
        self.assertEqual(self.gate.cleanup(self.binding)['phase'],'CLEANED')
    def test_expired_lease_cannot_be_used(self):
        self.gate.start(self.binding)
        self.gate.clock=lambda:1301
        with self.assertRaisesRegex(ValueError,'EXPIRED'):self.gate.status(self.binding)
        self.assertEqual(self.gate.cleanup(self.binding)['phase'],'CLEANED')
    def test_stage_intent_cannot_be_reused_after_cleanup(self):
        self.gate.start(self.binding);self.gate.cleanup(self.binding)
        with self.assertRaisesRegex(ValueError,'INTENT_REPLAY'):
            self.gate.start(self.binding|{'task_id':'d'*32})

    def test_two_gate_instances_serialize_claim_and_start(self):
        import threading
        entered=threading.Event();release=threading.Event();second_done=threading.Event()
        original=self.backend.start
        def slow(binding):
            entered.set();release.wait(3);return original(binding)
        self.backend.start=slow
        errors=[]
        def first():
            try:self.gate.start(self.binding)
            except Exception as exc:errors.append(str(exc))
        def second():
            try:self.m.Gate(Path(self.tmp.name),self.backend).start(self.binding|{'task_id':'d'*32,'stage_intent':'e'*64})
            except Exception as exc:errors.append(str(exc))
            finally:second_done.set()
        a=threading.Thread(target=first);a.start();self.assertTrue(entered.wait(1))
        b=threading.Thread(target=second);b.start()
        try:self.assertFalse(second_done.wait(.1),'second instance bypassed global lock')
        finally:release.set();a.join(4);b.join(4)
        self.assertEqual(errors,['ACTIVE_LEASE'])

    def test_symlink_journal_rejected(self):
        self.gate.start(self.binding)
        path=next(Path(self.tmp.name).glob('*.json'));path.unlink();path.symlink_to('/etc/passwd')
        with self.assertRaises((ValueError,OSError)):self.gate.status(self.binding)

if __name__=='__main__':unittest.main()
