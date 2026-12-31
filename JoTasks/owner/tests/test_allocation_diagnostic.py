import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from ops.local_ai import diagnose_allocation as d

class AllocationDiagnosticTests(unittest.TestCase):
 def approval(self):return d.expected_approval('a'*40,{'file':'b'*64})
 def test_old_changed_and_missing_approval_denied(self):
  a=self.approval()
  d.check_approval(a,'a'*40,{'file':'b'*64})
  for bad in [None,{},dict(a,model_calls=True),dict(a,retry=True),dict(a,operator_quote='du hast die freigabe'),dict(a,execution_release='c'*40),dict(a,intent_sha256='0'*64),dict(a,transaction_id='repair1'),dict(a,extra=1)]:
   with self.assertRaises(ValueError):d.check_approval(bad,'a'*40,{'file':'b'*64})
 def test_fixed_argv_is_contract_and_unmodified_profile(self):
  argv=d.argv()
  self.assertEqual(argv,d.e.launch_arguments(d.PROFILE,d.ENGINE,d.MODEL,d.ROOT/'evaluation',d.UNIT))
  for flag in ['--as=8589934592','--cpu=900','--property=MemoryMax=8G','--property=MemorySwapMax=0','--property=TasksMax=32','--unshare-all','--clearenv','--no-repack']:
   self.assertIn(flag,argv)
  self.assertEqual(d.e.engine_arguments(d.PROFILE),d.c.intent()['engine_argv'])
 def test_child_sandbox_limits_fail_closed(self):
  good={'memory.max':'8589934592','memory.swap.max':'0','pids.max':'32'}
  d.check_child(good)
  for key,value in [('memory.max','max'),('memory.swap.max','1'),('pids.max','33'),('pids.max','0')]:
   with self.assertRaises(ValueError):d.check_child(dict(good,**{key:value}))
 def test_race_retry_and_partial_claim(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(d,'ROOT',Path(directory)):
   def claim(_):
    try:d.claim({'offline_test':True});return True
    except ValueError:return False
   with ThreadPoolExecutor(max_workers=8) as pool:result=list(pool.map(claim,range(16)))
   self.assertEqual(sum(result),1)
   self.assertFalse(claim(0))
   self.assertTrue((Path(directory)/'evaluation'/'claim.json').is_file())
  with tempfile.TemporaryDirectory() as directory,patch.object(d,'ROOT',Path(directory)):
   (Path(directory)/'evaluation').mkdir()
   with self.assertRaises(ValueError):d.claim({})
 def test_input_changes_are_rejected(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);(root/'prompt.txt').write_text('changed')
   with patch.object(d,'OLD',root),self.assertRaises(ValueError):d.inputs()
 def test_stale_remote_heads(self):
  def remote(path):return {'head':{'sha':'a'*40}} if 'pulls' in path else {'object':{'sha':d.c.PARENT}}
  with patch.object(d,'api',side_effect=remote):
   with self.assertRaises(ValueError):d.remote_heads('a'*40)
 def test_main_refuses_consumed_slot_before_subprocess(self):
  with tempfile.TemporaryDirectory() as directory,patch.object(d,'ROOT',Path(directory)),patch.object(d.sys,'argv',['diagnose_allocation']),patch.object(d.subprocess,'run') as run,patch.object(d.subprocess,'Popen') as popen:
   (Path(directory)/'evaluation').mkdir()
   with self.assertRaises(ValueError):d.main()
   run.assert_not_called();popen.assert_not_called()
 def test_approval_bound_to_actual_execution_files(self):
  a=self.approval()
  with self.assertRaises(ValueError):d.check_approval(a,'a'*40,{'file':'c'*64})
 def test_no_configurable_cli(self):
  with patch.object(d.sys,'argv',['diagnose_allocation','--model','other']),self.assertRaises(ValueError):d.main()
