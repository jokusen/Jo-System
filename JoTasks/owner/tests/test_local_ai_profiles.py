import copy,dataclasses,subprocess,sys,unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import ai_software as ai
from ops.local_ai import evaluate
from ops.local_ai.bounded_capture import capture

class LocalAIProfileTests(unittest.TestCase):
 def profile(self,flag):
  resolver=getattr(evaluate,'profile_for_cli',None)
  self.assertIsNotNone(resolver,'fixed 7B profile selection is unavailable')
  return resolver([flag])
 def test_7b_request_is_fixed_and_does_not_expand_owner_default(self):
  args=('a'*32,'b'*40)
  try:r=ai.request(*args,evaluation_profile='local-qwen7b-v1')
  except TypeError:self.fail('authorized 7B request budget is unavailable')
  self.assertEqual(r['limits'],dict(model_calls=1,repair_iterations=0,reviews=1,wall_seconds=3600,cpu_seconds=900,memory_bytes=8589934592,generation_tokens=1536,output_bytes=8192,max_cost_cents=0))
  self.assertEqual(ai.request(*args)['limits']['wall_seconds'],600)
  self.assertNotIn('evaluation_profile',ai.request(*args));ai.prompt(r)
  for key in ['wall_seconds','cpu_seconds','generation_tokens','model_calls']:
   changed=copy.deepcopy(r);changed['limits'][key]+=1
   with self.assertRaises(ValueError):ai.prompt(changed)
 def test_profile_cannot_select_arbitrary_paths_or_unapproved_engine(self):
  p=self.profile('--run-once-7b')
  self.assertEqual(p.model_sha,'509287f78cb4d4cf6b3843734733b914b2c158e43e22a7f4bf5e963800894d3c')
  self.assertEqual(p.model_bytes,4683073536)
  self.assertEqual(str(p.root),'/home/jo-operator/jotasks-local-ai-7b-20261026')
  self.assertNotEqual(p.root,self.profile('--run-once').root)
  with self.assertRaises(dataclasses.FrozenInstanceError):p.root='/tmp/other'
  for flags in [[],['--run-once','--run-once-7b'],['--run-once-other'],['/tmp/grant']]:
   with self.assertRaises(ValueError):evaluate.profile_for_cli(flags)
 def test_approval_is_exact_model_budget_and_no_production_scope(self):
  p=self.profile('--run-once-7b');good=p.expected_approval();p.check_approval(good)
  for key,value in [('operator_quote','du hast meine freigabe'),('model_sha256','0'*64),('source_commit','0'*40),('production_changes',True),('paid_services',True),('autostart',True),('transfer_limit_bytes',5000000001),('cpu_seconds',901),('generation_tokens',1537),('production_changes',0),('model_calls',True),('wall_seconds',3600.0)]:
   bad=copy.deepcopy(good);bad[key]=value
   with self.assertRaises(ValueError):p.check_approval(bad)
  with self.assertRaises(ValueError):p.check_approval(self.profile('--run-once').expected_approval())
 def test_authorized_long_capture_still_caps_output_and_rejects_bigger_wall(self):
  p=subprocess.Popen([sys.executable,'-I','-c','print("bounded")'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  try:r=capture(p,stop=p.kill,observe=lambda:None,wall_seconds=3600)
  except ValueError:
   p.kill();p.communicate();self.fail('fixed 3600s capture is unavailable')
  self.assertEqual((r['reason'],r['stdout']),('COMPLETED',b'bounded\n'))
  with self.assertRaises(ValueError):capture(None,stop=lambda:None,observe=lambda:None,wall_seconds=3601)

class RemoteParentTests(unittest.TestCase):
 def test_fresh_parent_required_and_auth_failure_or_staleness_blocks(self):
  verify=getattr(evaluate,'verify_remote_parent',None)
  self.assertIsNotNone(verify,'final pre-launch remote-parent gate is unavailable')
  for code,value,accepted in [(0,evaluate.PARENT,True),(0,'f'*40,False),(1,evaluate.PARENT,False)]:
   result=subprocess.CompletedProcess([],code,value+'\n','')
   with patch.object(evaluate.subprocess,'run',return_value=result):
    if accepted:self.assertEqual(verify(),evaluate.PARENT)
    else:
     with self.assertRaises(ValueError):verify()

class FunctionalReceiptTests(unittest.TestCase):
 def assess(self,raw,reason='COMPLETED',returncode=0):
  from ops.local_ai import validate
  assess=getattr(validate,'functional_receipt',None)
  self.assertIsNotNone(assess,'durable negative functional receipt is unavailable')
  return assess(raw,dict(reason=reason,returncode=returncode),dict(task_id='a'*32,parent_sha='b'*40,verifier_sha256='c'*64),'d'*64)
 def test_rejected_output_keeps_bound_negative_receipt(self):
  r=self.assess(b'{"schema":"jotasks-interval-functional-v1","functional_pass":false,"error_class":"AssertionError"}',returncode=1)
  self.assertFalse(r['functional_pass']);self.assertEqual(r['source_sha256'],'d'*64);self.assertEqual(r['task_id'],'a'*32)
 def test_malformed_stale_or_incomplete_verifier_output_cannot_pass(self):
  import json
  valid=dict(schema='jotasks-interval-functional-v1',functional_pass=True,cases=157,source_sha256='d'*64)
  self.assertTrue(self.assess(json.dumps(valid).encode())['functional_pass'])
  for changed in [dict(valid,source_sha256='e'*64),dict(valid,cases=0),dict(valid,functional_pass=1)]:
   self.assertFalse(self.assess(json.dumps(changed).encode())['functional_pass'])
  self.assertFalse(self.assess(b'partial')['functional_pass'])
  self.assertFalse(self.assess(json.dumps(valid).encode(),reason='TIMED_OUT')['functional_pass'])

class RepairBindingTests(unittest.TestCase):
 def test_repair_is_distinct_fixed_slot_with_original_model_and_task(self):
  from ops.local_ai import profiles
  repair=getattr(profiles,'REPAIR',None)
  self.assertIsNotNone(repair,'explicit consumed-slot-safe repair profile missing')
  self.assertEqual(profiles.profile_for_cli(['--repair-once-7b']),repair)
  self.assertNotEqual(repair.root,profiles.SEVEN.root)
  self.assertEqual(repair.model_path,profiles.SEVEN.root/profiles.SEVEN.model_name)
  self.assertEqual(repair.request_profile,'local-qwen7b-v1')
  self.assertEqual(repair.expected_approval()['predecessor_source_sha256'],'5438f1a50b995104c426b46322299e920ddc96c3a020427d400f733d16f749a1')
  self.assertEqual(repair.expected_approval()['repair_iterations'],1)
 def test_changed_failure_evidence_blocks_before_prompt_or_invocation(self):
  import ops.local_ai as local
  repair=getattr(local,'repair',None)
  self.assertIsNotNone(repair,'failure evidence gate missing')
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaises(ValueError):repair.predecessor(Path(d))
