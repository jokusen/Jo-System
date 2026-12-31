import copy,json,tempfile,unittest
from unittest.mock import patch
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from ops.local_ai import profiles
from ops.local_ai import allocation_contract as c

class AllocationContractTests(unittest.TestCase):
 def setUp(self):
  self.intent=c.intent()
  self.approval={'schema':'jotasks-allocation-approval-v1','operator_quote':'Einmalige Allokationsdiagnose compact-7b-v1 separat freigegeben','intent_sha256':c.intent_sha256(self.intent),'transaction_id':c.TRANSACTION,'model_calls':1,'retry':False}
  self.context={'source_head':c.SOURCE_HEAD,'acceptance_parent':c.PARENT,'shared':{'cpu.max':'25000 100000','memory.max':'8589934592','memory.swap.max':'0','pids.max':'64'},'child':{'memory.max':'8589934592','memory.swap.max':'0','pids.max':'32'}}
 def check(self,intent=None,approval=None,context=None):
  return c.validate(self.intent if intent is None else intent,self.approval if approval is None else approval,self.context if context is None else context)
 def test_offline_valid_does_not_launch_or_claim(self):
  self.assertEqual(self.check(),'OFFLINE_CONTRACT_VALID_NOT_AUTHORIZATION')
 def test_missing_old_and_other_approvals(self):
  for value in [None,{},profiles.REPAIR.expected_approval(),dict(self.approval,model_calls=2),dict(self.approval,retry=True),dict(self.approval,model_calls=True),dict(self.approval,extra=1)]:
   with self.subTest(value=value),self.assertRaises(ValueError):c.validate(self.intent,value,self.context)
 def test_every_intent_leaf_is_bound_even_with_rehashed_approval(self):
  def leaves(value,path=()):
   if isinstance(value,dict):
    for k,v in value.items():yield from leaves(v,path+(k,))
   elif isinstance(value,list):
    for k,v in enumerate(value):yield from leaves(v,path+(k,))
   else:yield path
  for path in leaves(self.intent):
   bad=copy.deepcopy(self.intent);node=bad
   for key in path[:-1]:node=node[key]
   node[path[-1]]='CHANGED'
   approval=dict(self.approval,intent_sha256=c.intent_sha256(bad))
   with self.subTest(path=path),self.assertRaises(ValueError):self.check(bad,approval)
 def test_stale_heads_and_resource_expansion(self):
  for key in ['source_head','acceptance_parent']:
   with self.subTest(key=key),self.assertRaises(ValueError):self.check(context=dict(self.context,**{key:'0'*40}))
  for group in ['shared','child']:
   for key,value in [('memory.max','max'),('memory.swap.max','1'),('pids.max','65'),('cpu.max','26000 100000')]:
    bad=copy.deepcopy(self.context);bad[group][key]=value
    with self.subTest(group=group,key=key),self.assertRaises(ValueError):self.check(context=bad)
 def test_duplicate_json_and_size(self):
  for raw in ['{"x":1,"x":2}','[]',' '*65537]:
   with self.assertRaises(ValueError):c.parse_approval(raw)
 def test_retry_and_race_only_one_durable_claim(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)
   def claim(_):
    try:c.simulate_claim_offline(root,self.intent,self.approval,self.context);return True
    except ValueError:return False
   with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(claim,range(16)))
   self.assertEqual(sum(results),1)
   self.assertFalse(claim(0))
   self.assertEqual(json.loads((root/c.TRANSACTION/'claim.json').read_text())['intent_sha256'],c.intent_sha256(self.intent))
 def test_symlink_and_old_slot_denied(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);(root/c.TRANSACTION).symlink_to(root,target_is_directory=True)
   with self.assertRaises(ValueError):c.simulate_claim_offline(root,self.intent,self.approval,self.context)
  for slot in self.intent['consumed_slots']:
   bad=copy.deepcopy(self.intent);bad['transaction_id']=slot
   with self.assertRaises(ValueError):self.check(bad)
 def test_consumed_or_partial_claim_never_reused(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);(root/c.TRANSACTION).mkdir()
   with self.assertRaises(ValueError):c.simulate_claim_offline(root,self.intent,self.approval,self.context)
 def test_file_pin_mismatch_and_unsafe_file(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);p=root/'evidence';p.write_text('original');p.chmod(0o600)
   import hashlib
   pins={'evidence':hashlib.sha256(b'original').hexdigest()}
   c.verify_files(root,pins)
   p.write_text('modified')
   with self.assertRaises(ValueError):c.verify_files(root,pins)
   p.unlink();p.symlink_to('/etc/hostname')
   with self.assertRaises(ValueError):c.verify_files(root,pins)

 def test_preparation_checks_fixed_actual_files(self):
  with patch.object(c,'verify_files',side_effect=ValueError('PIN_FILE_CHANGED')) as verify:
   with self.assertRaises(ValueError):c.verify_preparation(self.intent,self.approval,self.context)
   self.assertEqual(verify.call_args.args[1],c.SOURCE_PINS)
  with patch.object(c,'verify_files') as verify:
   c.verify_preparation(self.intent,self.approval,self.context)
   self.assertEqual(verify.call_count,3)
   self.assertEqual(verify.call_args_list[1].args[1],c.FAILURE_PINS)
   self.assertEqual(verify.call_args_list[2].args[1],c.repair.PINS)
 def test_simulated_claim_cannot_be_used_for_execution(self):
  with tempfile.TemporaryDirectory() as directory:
   result=c.simulate_claim_offline(Path(directory),self.intent,self.approval,self.context)
   self.assertIs(json.loads((result/'claim.json').read_text())['consumable_for_execution'],False)
 def test_live_roots_never_claimable(self):
  for root in [c.profiles.LEGACY.root,c.profiles.SEVEN.root,c.profiles.REPAIR.root]:
   with self.assertRaisesRegex(ValueError,'LIVE_CLAIM_DISABLED'):c.simulate_claim_offline(root,self.intent,self.approval,self.context)
 def test_actual_source_change_blocks_preparation(self):
  import shutil
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);source=Path(c.__file__).resolve().parents[2]
   for name in c.SOURCE_PINS:
    target=root/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source/name,target)
   (root/'ops/local_ai/evaluate.py').write_text('changed actual source')
   real_verify=c.verify_files
   def check(root_arg,pins):
    self.assertEqual(pins,c.SOURCE_PINS)
    return real_verify(root,pins)
   with patch.object(c,'verify_files',side_effect=check):
    with self.assertRaisesRegex(ValueError,'PIN_FILE_CHANGED'):c.verify_preparation(self.intent,self.approval,self.context)
 def test_sandbox_boundaries_are_preserved(self):
  argv=self.intent['sandbox_argv']
  for arg in ['--unshare-all','--disable-userns','--clearenv','--remount-ro','--property=MemoryMax=8G','--property=MemorySwapMax=0','--property=TasksMax=32','--as=8589934592','--cpu=900','--property=NoNewPrivileges=yes']:
   self.assertIn(arg,argv)
  self.assertNotIn('--share-net',argv)
