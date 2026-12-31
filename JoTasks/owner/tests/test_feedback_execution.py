"""Synthetic offline contracts/GOOD fixture. No native process or model candidate."""
import copy,json,tempfile,unittest,hashlib
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import ai_software as ai
from ops.local_ai import response_once as d
from ops.local_ai.test_interval_verifier import GOOD

def sha(raw):return hashlib.sha256(raw).hexdigest()

class FeedbackExecutionTests(unittest.TestCase):
 def setUp(self):
  from ops.local_ai import feedback_execution as f
  self.f=f
  self.request=ai.request('a'*32,'b'*40,evaluation_profile='local-qwen7b-v1')
  self.prefix=json.dumps({**{k:self.request[k] for k in ['task_id','parent_sha','spec_sha256']},'path':'intervals.py'},separators=(',',':'))[:-1]+',"content":'
  self.files={'request.json':json.dumps(self.request).encode(),'prompt.txt':b'OFFLINE_FIXTURE_PROMPT',
   'response.gbnf':b'OFFLINE_FIXTURE_GRAMMAR','feedback.json':b'OFFLINE_FIXTURE_FEEDBACK','contract.json':b'OFFLINE_FIXTURE_CONTRACT'}
  self.contract=dict(task_id=self.request['task_id'],parent_sha=self.request['parent_sha'],
   response_contract=dict(prefix=self.prefix,prompt_sha256=sha(self.files['prompt.txt']),grammar_sha256=sha(self.files['response.gbnf'])),
   feedback_sha256=sha(self.files['feedback.json']),intended_execution=dict(verifier_sha256=sha((d.e.TOOLS/'interval_verifier.py').read_bytes())))
  self.ctx=f.Context(self.contract,self.files)
  self.release='1'*40;self.manifest={'source.py':'2'*64,'token-fit.json':'3'*64,'backup-verification.json':'4'*64}
 def wire(self,source=GOOD):return (self.prefix+json.dumps(source)+'}').encode()
 def test_actual_prompt_grammar_contract_feedback_binding_replaces_legacy_hash(self):
  candidate=self.ctx.parse(self.wire().decode())
  self.assertEqual(candidate['input_sha256'],sha(self.files['prompt.txt']))
  self.assertEqual(candidate['contract_sha256'],sha(self.files['contract.json']))
  self.assertEqual(candidate['feedback_sha256'],sha(self.files['feedback.json']))
  self.assertEqual(candidate['response_grammar_sha256'],sha(self.files['response.gbnf']))
  self.assertNotEqual(candidate['input_sha256'],candidate['legacy_contract_prompt_sha256'])
  self.assertEqual(candidate['task_id'],self.request['task_id'])
  self.assertFalse(candidate['model_call_verified']);self.assertEqual(candidate['functional_tests'],'NOT_RUN')
 def test_parser_rejects_other_task_parent_spec_source_size_and_structure(self):
  good=self.wire().decode()
  bad=[good.replace('a'*32,'c'*32),good.replace('b'*40,'c'*40),good.replace(self.request['spec_sha256'],'f'*64),
   good+'\n',good+' injected',self.prefix+'null}',self.wire(GOOD+' '*2048).decode(),
   self.wire('import os\n'+GOOD).decode()]
  for raw in bad:
   with self.subTest(raw=raw[:50]),self.assertRaises(ValueError):self.ctx.parse(raw)
 def test_transport_uses_new_prefix_without_relaxing_native_suffix(self):
  body=self.wire()
  self.assertEqual(d.decode_transport(body+d.NATIVE_SUFFIX,prefix=self.prefix),body.decode())
  for raw in [body,body+b'\n',body+d.NATIVE_SUFFIX+b'\n',d.r.response_prefix().encode()+body+d.NATIVE_SUFFIX]:
   with self.assertRaises(ValueError):d.decode_transport(raw,prefix=self.prefix)
 def test_new_approval_exact_hashes_and_no_old_approval_or_retry(self):
  approval=d.expected_approval(self.release,self.manifest,self.ctx)
  d.check_approval(approval,self.release,self.manifest,self.ctx)
  self.assertNotEqual(approval['transaction_id'],d.TRANSACTION)
  for key,value in [('schema','jotasks-bound-response-live-approval-v1'),('operator_quote',d.QUOTE),
   ('task_id',d.c.repair.TASK),('execution_release','0'*40),('contract_sha256','0'*64),
   ('feedback_sha256','0'*64),('prompt_sha256','0'*64),('grammar_sha256','0'*64),
   ('model_calls',True),('retry',True),('transaction_id',d.TRANSACTION)]:
   with self.subTest(key=key),self.assertRaises(ValueError):d.check_approval(dict(approval,**{key:value}),self.release,self.manifest,self.ctx)
  with self.assertRaises(ValueError):d.check_approval(d.expected_approval(self.release,self.manifest),self.release,self.manifest,self.ctx)
 def test_token_fit_requires_real_integer_counts_correct_hashes_and_full_budget(self):
  value=self.f.expected_token_fit(self.ctx,500)
  self.f.check_token_fit(value,self.ctx)
  for key,item in [('prompt_tokens',True),('prompt_tokens',1537),('prompt_tokens',0),('prompt_sha256','0'*64),
   ('model_sha256','0'*64),('engine_sha256','0'*64),('special_tokens_included',False),
   ('generation_tokens',768),('context_tokens',4096),('measurement','ESTIMATED')]:
   with self.subTest(key=key),self.assertRaises(ValueError):self.f.check_token_fit(dict(value,**{key:item}),self.ctx)
 def test_cli_routes_new_mode_to_existing_driver_without_launch(self):
  with patch('sys.argv',['response_once','--feedback-task']),patch.object(self.f,'load_context',return_value=self.ctx),patch.object(d,'run_once') as driver:
   d.main()
  driver.assert_called_once_with(self.ctx)
 def test_missing_approval_stops_before_claim_and_subprocess(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(self.f,'EXECUTION_ROOT',Path(directory)),patch.object(d.subprocess,'Popen') as process,patch.object(d.subprocess,'run') as run,patch.object(d,'claim') as claim:
   with self.assertRaises(ValueError):d.run_once(self.ctx)
   process.assert_not_called();run.assert_not_called();claim.assert_not_called()
   self.assertFalse((Path(directory)/'evaluation').exists())
 def test_consumed_new_slot_stops_before_any_process_or_claim(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(self.f,'EXECUTION_ROOT',Path(directory)),patch.object(d.subprocess,'Popen') as process,patch.object(d.subprocess,'run') as run:
   (Path(directory)/'evaluation').mkdir()
   with self.assertRaises(ValueError):d.run_once(self.ctx)
   process.assert_not_called();run.assert_not_called()
 def test_atomic_claim_new_context_never_touches_legacy_root(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(self.f,'EXECUTION_ROOT',Path(directory)):
   def once(_):
    try:d.claim({'offline_fixture':True},self.ctx);return True
    except ValueError:return False
   with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(once,range(16)))
   self.assertEqual(sum(results),1)
   self.assertTrue((Path(directory)/'evaluation'/'claim.json').is_file())
   self.assertNotEqual(self.ctx.root,d.ROOT)
 def test_argv_shared_sandbox_and_limits_only_new_input_root_and_unit(self):
  args=d.argv(self.ctx)
  for flag in ['--unshare-all','--clearenv','--as=8589934592','--cpu=900','--property=MemoryMax=8G','--property=MemorySwapMax=0','--property=TasksMax=32']:
   self.assertIn(flag,args)
  self.assertIn(str(self.ctx.root/'evaluation/response.gbnf'),args)
  self.assertNotIn(str(d.ROOT/'evaluation/response.gbnf'),args)
 def test_functional_gate_checks_all_new_receipt_hashes_before_process(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(self.f,'EXECUTION_ROOT',Path(directory)),patch.object(d.subprocess,'Popen') as process:
   p=Path(directory)/'evaluation';p.mkdir();(p/'intervals.py').write_text(GOOD)
   candidate=self.ctx.parse(self.wire().decode());candidate['model_call_verified']=True
   result=dict(model_response_complete=True,actual_model_invocation_verified=True,capture=dict(reason='COMPLETED',returncode=0))
   (p/'claim.json').write_text(json.dumps(dict(task_id=self.request['task_id'],parent_sha=self.request['parent_sha'],
    input_sha256=sha(self.files['prompt.txt']),grammar_sha256=sha(self.files['response.gbnf']),
    contract_sha256=sha(self.files['contract.json']),feedback_sha256=sha(self.files['feedback.json']),
    spec_sha256=self.request['spec_sha256'],verifier_sha256=sha((d.e.TOOLS/'interval_verifier.py').read_bytes()))))
   for key in ['input_sha256','response_grammar_sha256','contract_sha256','feedback_sha256']:
    bad=dict(candidate,**{key:'0'*64})
    with self.subTest(key=key),self.assertRaises(ValueError):d.functional_once(result,bad,self.ctx)
   process.assert_not_called()
 def test_pinned_packet_missing_changed_or_unsafe_files_are_rejected(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(self.f,'PACKET_ROOT',Path(directory)):
   for raw in [None,b'{}',b'x'*65537]:
    if raw is not None:(Path(directory)/'contract.json').write_bytes(raw)
    with self.assertRaises(ValueError):self.f.load_context()

 def test_existing_driver_reaches_only_stubbed_native_boundary_after_all_gates(self):
  from dataclasses import replace
  from types import SimpleNamespace
  import time
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);(root/'backup').mkdir();(root/'backup'/'source.bundle').write_bytes(b'OFFLINE_BACKUP')
   backup=dict(created_at_unix=time.time(),sqlite=dict(integrity='ok',jobs=25,isolated_restore=True),
    repos={name:dict(head=head,sha256=sha(b'OFFLINE_BACKUP'),restored_fsck=True) for name,head in dict(
     original='2c42f831e9140578562ac3c04e97078c0a3a1340',installed='4e10901681baa67a489bbf62a596630ef5d15786',
     control=d.CONTROL_SHA,source=self.release).items()})
   for name in backup['repos']:(root/'backup'/(name+'.bundle')).write_bytes(b'OFFLINE_BACKUP')
   (root/'backup-verification.json').write_text(json.dumps(backup))
   token=self.f.expected_token_fit(self.ctx,500);(root/'token-fit.json').write_text(json.dumps(token))
   engine=root/'engine-fixture';engine.write_bytes(b'OFFLINE_ENGINE');model=root/'model-fixture';model.write_bytes(b'OFFLINE_MODEL')
   host_gate=root/'verify-host.py';host_gate.write_bytes(b'OFFLINE_HOST_GATE_FIXTURE')
   original_digest=d.e.digest
   def digest(path):
    if path==engine:return d.profiles.ENGINE_SHA
    if path==model:return d.PROFILE.model_sha
    return original_digest(path)
   manifest={p:original_digest(d.REPO/p) for p in [*d.c.SOURCE_PINS,'ops/local_ai/allocation_contract.py',
    'ops/local_ai/response_contract.py','ops/local_ai/response_once.py','ops/local_ai/feedback_execution.py','ops/local_ai/feedback.py']}
   manifest['backup-verification.json']=original_digest(root/'backup-verification.json')
   manifest['token-fit.json']=original_digest(root/'token-fit.json')
   (root/'approval.json').write_text(json.dumps(self.ctx.expected_approval(self.release,manifest)))
   def git(args,**kwargs):
    if args[-2:]==['rev-parse','HEAD']:return self.release+'\n'
    if args[-2:]==['rev-parse','HEAD^']:return self.f.SOURCE_PARENT+'\n'
    if args[-2:]==['status','--porcelain']:return ''
    raise AssertionError('unexpected subprocess')
   shared={'cpu.max':'25000 100000','memory.max':'8589934592','memory.swap.max':'0','pids.max':'64'}
   with patch.object(self.f,'EXECUTION_ROOT',root),patch.object(d,'ENGINE',engine),patch.object(d,'MODEL',model),\
    patch.object(d,'HOST_GATE',host_gate),patch.object(d,'HOST_GATE_SHA',sha(host_gate.read_bytes())),\
    patch.object(d,'PROFILE',replace(d.PROFILE,model_bytes=len(b'OFFLINE_MODEL'))),\
    patch.object(d.e,'digest',side_effect=digest),patch.object(d.e,'snapshot',return_value=shared),\
    patch.object(d.subprocess,'check_output',side_effect=git),\
    patch.object(d.subprocess,'run',return_value=SimpleNamespace(stdout='{"host_protection_pass":true}',stderr='')) as read,\
    patch.object(d,'remote_heads') as remotes,\
    patch.object(d.subprocess,'Popen',side_effect=RuntimeError('OFFLINE_NATIVE_BOUNDARY')) as launch:
    with self.assertRaisesRegex(RuntimeError,'OFFLINE_NATIVE_BOUNDARY'):d.run_once(self.ctx)
   launch.assert_called_once();remotes.assert_called_once_with(self.release)
   claim=json.loads((root/'evaluation'/'claim.json').read_text())
   self.assertEqual(claim['task_id'],self.request['task_id'])
   self.assertEqual(claim['input_sha256'],self.ctx.prompt_sha)
   self.assertEqual(claim['contract_sha256'],sha(self.files['contract.json']))
   self.assertEqual(claim['execution_files'],manifest)
   self.assertEqual((root/'evaluation'/'prompt.txt').read_bytes(),self.files['prompt.txt'])
   self.assertEqual(json.loads((root/'evaluation'/'launch-failure.json').read_text())['status'],'FAILED_NO_RETRY')

 def test_backup_requires_all_four_restored_repositories_and_current_source(self):
  import time
  backup=dict(created_at_unix=time.time(),sqlite=dict(integrity='ok',jobs=25,isolated_restore=True),
   repos={name:dict(head=head,sha256='a'*64,restored_fsck=True) for name,head in dict(
    original='2c42f831e9140578562ac3c04e97078c0a3a1340',installed='4e10901681baa67a489bbf62a596630ef5d15786',
    control=d.CONTROL_SHA,source=self.release).items()})
  self.f.check_backup(backup,self.release)
  for changed in [dict(backup,repos={}),dict(backup,repos={'source':backup['repos']['source']}),
   dict(backup,created_at_unix=0),dict(backup,sqlite=dict(integrity='ok',jobs=25,isolated_restore=False))]:
   with self.subTest(changed=changed),self.assertRaises(ValueError):self.f.check_backup(changed,self.release)
  backup['repos']['source']['head']='0'*40
  with self.assertRaises(ValueError):self.f.check_backup(backup,self.release)

 def test_functional_valid_fixture_reaches_stub_once_then_claim_blocks_reentry(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(self.f,'EXECUTION_ROOT',Path(directory)):
   p=Path(directory)/'evaluation';p.mkdir();(p/'intervals.py').write_text(GOOD)
   candidate=self.ctx.parse(self.wire().decode());candidate['model_call_verified']=True
   result=dict(model_response_complete=True,actual_model_invocation_verified=True,capture=dict(reason='COMPLETED',returncode=0))
   claim=dict(task_id=self.request['task_id'],parent_sha=self.request['parent_sha'],input_sha256=self.ctx.prompt_sha,
    grammar_sha256=self.ctx.grammar_sha,verifier_sha256=sha((d.e.TOOLS/'interval_verifier.py').read_bytes()),**self.ctx.receipt_binding())
   (p/'claim.json').write_text(json.dumps(claim))
   shared={'cpu.max':'25000 100000','memory.max':'8589934592','memory.swap.max':'0','pids.max':'64'}
   with patch.object(d.e,'snapshot',return_value=shared),patch.object(d.subprocess,'Popen',side_effect=RuntimeError('OFFLINE_FUNCTIONAL_BOUNDARY')) as launch:
    with self.assertRaisesRegex(RuntimeError,'OFFLINE_FUNCTIONAL_BOUNDARY'):d.functional_once(result,candidate,self.ctx)
    with self.assertRaises(FileExistsError):d.functional_once(result,candidate,self.ctx)
   launch.assert_called_once()
   receipt=json.loads((p/'functional-claim.json').read_text())
   self.assertEqual(receipt['task_id'],self.request['task_id']);self.assertEqual(receipt['input_sha256'],self.ctx.prompt_sha)
   self.assertEqual(receipt['contract_sha256'],sha(self.files['contract.json']))

 def test_final_functional_receipt_contains_complete_new_contract_binding(self):
  from types import SimpleNamespace
  with tempfile.TemporaryDirectory() as directory,patch.object(self.f,'EXECUTION_ROOT',Path(directory)):
   p=Path(directory)/'evaluation';p.mkdir();(p/'intervals.py').write_text(GOOD)
   candidate=self.ctx.parse(self.wire().decode());candidate['model_call_verified']=True
   source_sha=sha(GOOD.encode())
   claim=dict(task_id=self.request['task_id'],parent_sha=self.request['parent_sha'],execution_release=self.release,
    input_sha256=self.ctx.prompt_sha,grammar_sha256=self.ctx.grammar_sha,
    verifier_sha256=sha((d.e.TOOLS/'interval_verifier.py').read_bytes()),**self.ctx.receipt_binding())
   (p/'claim.json').write_text(json.dumps(claim))
   result=dict(model_response_complete=True,actual_model_invocation_verified=True,capture=dict(reason='COMPLETED',returncode=0))
   captured=dict(stdout=json.dumps(dict(schema='jotasks-interval-functional-v1',functional_pass=True,cases=157,source_sha256=source_sha)).encode(),
    stderr=b'',reason='COMPLETED',returncode=0)
   shared={'cpu.max':'25000 100000','memory.max':'8589934592','memory.swap.max':'0','pids.max':'64'}
   limits='MemoryMax=268435456\nMemorySwapMax=0\nTasksMax=16\nNoNewPrivileges=yes\n'
   with patch.object(d.e,'snapshot',return_value=shared),patch.object(d.subprocess,'Popen') as launch,\
    patch.object(d,'capture',return_value=captured),patch.object(d.subprocess,'run',return_value=SimpleNamespace(stdout=limits)):
    receipt=d.functional_once(result,candidate,self.ctx)
   launch.assert_called_once()
   for key,value in dict(input_sha256=self.ctx.prompt_sha,grammar_sha256=self.ctx.grammar_sha,
    execution_release=self.release,engine_sha256=d.profiles.ENGINE_SHA,model_sha256=d.profiles.SEVEN.model_sha,**self.ctx.receipt_binding()).items():
    self.assertEqual(receipt[key],value)
   self.assertEqual(json.loads((p/'functional-result.json').read_text()),receipt)
