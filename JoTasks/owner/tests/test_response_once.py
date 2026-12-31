import json,tempfile,unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from ops.local_ai import response_once as d
STUB='def merge_intervals(intervals):\n    raise ValueError("OFFLINE_FIXTURE_ONLY")\n'

class ResponseOnceTests(unittest.TestCase):
 def wire(self):return (d.r.response_prefix()+json.dumps(STUB)+'}').encode()
 def test_exact_transport_and_no_arbitrary_trimming(self):
  body=self.wire()
  self.assertEqual(d.decode_transport(body+d.NATIVE_SUFFIX),body.decode())
  for raw in [body,body+b'\n\n',body+d.NATIVE_SUFFIX+b'\n',body+b' injected'+d.NATIVE_SUFFIX,b' '+body+d.NATIVE_SUFFIX,body[:-1]+d.NATIVE_SUFFIX]:
   with self.subTest(raw=raw[:40]),self.assertRaises(ValueError):d.decode_transport(raw)
 def test_native_framing_does_not_relax_response_parser(self):
  with self.assertRaises(ValueError):d.r.parse((self.wire()+d.NATIVE_SUFFIX).decode())
  parsed=d.r.parse(d.decode_transport(self.wire()+d.NATIVE_SUFFIX))
  self.assertEqual(parsed['functional_tests'],'NOT_RUN')
  self.assertFalse(parsed['model_call_verified'])
 def test_approval_exact_new_quote_transaction_and_files(self):
  a=d.expected_approval('a'*40,{'source':'b'*64});d.check_approval(a,'a'*40,{'source':'b'*64})
  for key,value in [('operator_quote','du hast die freigabe'),('transaction_id',d.c.TRANSACTION),('model_calls',True),('retry',True),('prompt_sha256','0'*64),('grammar_sha256','0'*64),('execution_release','c'*40)]:
   with self.subTest(key=key),self.assertRaises(ValueError):d.check_approval(dict(a,**{key:value}),'a'*40,{'source':'b'*64})
  with self.assertRaises(ValueError):d.check_approval(a,'a'*40,{'source':'c'*64})
 def test_argv_has_only_fixed_grammar_delta(self):
  args=d.argv()
  i=args.index('--');self.assertEqual(args[i+1:],d.r.bundle()['proposed_engine_argv'])
  self.assertIn(str(d.ROOT/'evaluation/response.gbnf'),args)
  self.assertNotIn('/schema.json',args)
  for flag in ['--unshare-all','--clearenv','--as=8589934592','--cpu=900','--property=MemoryMax=8G','--property=MemorySwapMax=0','--property=TasksMax=32']:self.assertIn(flag,args)
 def test_exact_inputs_and_changed_contract_rejected(self):
  data=d.inputs();self.assertEqual(len(data['prompt.txt']),1270)
  self.assertEqual(data['response.gbnf'].decode(),d.r.grammar())
  with patch.object(d.r,'prompt',return_value=d.r.prompt()+'changed'),self.assertRaises(ValueError):d.inputs()
 def test_race_retry_partial_and_symlink_claims(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(d,'ROOT',Path(directory)):
   def once(_):
    try:d.claim({'test':True});return True
    except ValueError:return False
   with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(once,range(16)))
   self.assertEqual(sum(results),1);self.assertFalse(once(0))
  with tempfile.TemporaryDirectory() as directory,patch.object(d,'ROOT',Path(directory)):
   (Path(directory)/'evaluation').mkdir()
   with self.assertRaises(ValueError):d.claim({})
  with tempfile.TemporaryDirectory() as directory,patch.object(d,'ROOT',Path(directory)):
   (Path(directory)/'evaluation').symlink_to(directory,target_is_directory=True)
   with self.assertRaises(ValueError):d.claim({})
 def test_consumed_slot_refuses_before_any_subprocess(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(d,'ROOT',Path(directory)),patch.object(d.sys,'argv',['response_once']),patch.object(d.subprocess,'run') as run,patch.object(d.subprocess,'Popen') as popen:
   (Path(directory)/'evaluation').mkdir()
   with self.assertRaises(ValueError):d.main()
   run.assert_not_called();popen.assert_not_called()
 def test_no_arbitrary_cli_or_old_slot(self):
  self.assertNotEqual(d.TRANSACTION,d.c.TRANSACTION)
  with patch.object(d.sys,'argv',['response_once','--retry']),self.assertRaises(ValueError):d.main()
 def test_functional_gate_refuses_unbound_candidate_without_subprocess(self):
  with patch.object(d.subprocess,'Popen') as launch:
   with self.assertRaises(ValueError):d.functional_once({'model_response_complete':False},{})
   launch.assert_not_called()
 def test_functional_source_hash_change_rejected_before_execution(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(d,'ROOT',Path(directory)),patch.object(d.subprocess,'Popen') as launch:
   attempt=Path(directory)/'evaluation';attempt.mkdir()
   (attempt/'intervals.py').write_text(STUB)
   (attempt/'claim.json').write_text(json.dumps({'verifier_sha256':'0'*64,'input_sha256':d.PROMPT_SHA}))
   result={'model_response_complete':True,'actual_model_invocation_verified':True,'capture':{'reason':'COMPLETED','returncode':0}}
   candidate={'model_call_verified':True,'files':[{'sha256':'0'*64}],'input_sha256':d.PROMPT_SHA,'task_id':d.c.repair.TASK,'parent_sha':d.c.PARENT}
   with self.assertRaises(ValueError):d.functional_once(result,candidate)
   launch.assert_not_called()
