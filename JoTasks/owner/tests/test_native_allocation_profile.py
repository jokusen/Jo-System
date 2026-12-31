"""Offline only: argument construction and fail-closed, consumed-slot gates."""
import copy,dataclasses,sys,unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from ops.local_ai import profiles,evaluate

class NativeAllocationTests(unittest.TestCase):
 def compact(self,flag='--repair-once-7b'):
  try:return profiles.profile_for_cli([flag,'--native-profile','compact-7b-v1'])
  except ValueError:self.fail('closed compact native profile missing')
 def test_explicit_profile_keeps_identity_task_and_consumed_slot(self):
  p=self.compact();self.assertEqual(p.root,profiles.REPAIR.root)
  self.assertEqual(p.model_path,profiles.REPAIR.model_path)
  self.assertEqual(p.expected_approval()['task_id'],profiles.REPAIR.expected_approval()['task_id'])
  self.assertEqual(p.native_profile,'compact-7b-v1')
  for flag in ['--run-once','--other']:
   with self.assertRaises(ValueError):profiles.profile_for_cli([flag,'--native-profile','compact-7b-v1'])
  for flags in [['--repair-once-7b','--native-profile','unknown'],['--repair-once-7b','--native-profile','compact-7b-v1','-b','128']]:
   with self.assertRaises(ValueError):profiles.profile_for_cli(flags)
 def test_old_approval_cannot_authorize_new_profile(self):
  p=self.compact()
  with self.assertRaises(ValueError):p.check_approval(profiles.REPAIR.expected_approval())
  a=p.expected_approval();p.check_approval(a)
  for k,v in [('native_allocation_profile','legacy-v1'),('task_id','0'*32),('engine_sha256','0'*64),('cpu_seconds',901),('model_calls',True)]:
   bad=copy.deepcopy(a);bad[k]=v
   with self.assertRaises(ValueError):p.check_approval(bad)
 def test_compact_native_arguments_are_exact_and_cannot_expand_resources(self):
  p=self.compact();args=evaluate.engine_arguments(p)
  for flag,value in [('-b','64'),('-ub','32'),('-c','3072'),('-t','1'),('-tb','1'),('-ngl','0'),('-n','1536'),('--load-mode','mmap'),('--fit','off')]:
   self.assertEqual(args[args.index(flag)+1],value)
  self.assertIn('--no-repack',args);self.assertNotIn('--mlock',args)
  self.assertEqual((p.cpu_seconds,p.wall_seconds),(900,3600))
  with self.assertRaises(ValueError):evaluate.engine_arguments(dataclasses.replace(p,native_profile='arbitrary'))
 def test_consumed_slot_blocks_before_subprocess_or_preflight(self):
  with tempfile.TemporaryDirectory() as d:
   p=dataclasses.replace(self.compact(),root=Path(d));(p.root/'evaluation').mkdir()
   with patch.object(evaluate,'profile_for_cli',return_value=p),patch.object(evaluate.subprocess,'run',side_effect=AssertionError('NO_PROCESS_ALLOWED')):
    with self.assertRaisesRegex(ValueError,'EVALUATION_SLOT_CONSUMED'):evaluate.main()
 def test_legacy_arguments_remain_unchanged(self):
  fn=getattr(evaluate,'engine_arguments',None);self.assertIsNotNone(fn,'testable native arguments missing')
  for p in [profiles.LEGACY,profiles.SEVEN,profiles.REPAIR]:
   args=fn(p);self.assertNotIn('-b',args);self.assertNotIn('--no-repack',args)

 def test_sandbox_limits_and_native_arguments_stay_bound(self):
  from pathlib import Path
  p=self.compact()
  args=evaluate.launch_arguments(p,Path('/unused-engine'),Path('/unused-model'),Path('/unused-slot'),'offline-test.service')
  for value in ['--as=8589934592','--cpu=900','--property=MemoryMax=8G','--property=MemorySwapMax=0','--property=TasksMax=32','--property=RuntimeMaxSec=3600','--unshare-all','--clearenv','--remount-ro']:
   self.assertIn(value,args)
  self.assertEqual(args[args.index('/engine',args.index('--')):],evaluate.engine_arguments(p))

class OfflineProbeGateTests(unittest.TestCase):
 def test_probes_reject_missing_or_expanded_cgroup_limits(self):
  from ops.local_ai import probe_allocation as probe
  check=getattr(probe,'check_limits',None);self.assertIsNotNone(check,'probe cgroup gate missing')
  shared={'cpu.max':'25000 100000','memory.max':'8589934592','memory.swap.max':'0'}
  child={'memory.max':'134217728','memory.swap.max':'0','pids.max':'16'}
  check(shared,child)
  for scope,key,value in [('shared','cpu.max','30000 100000'),('shared','memory.max','max'),('shared','memory.swap.max','1'),('child','memory.max','max'),('child','memory.max','134217729'),('child','pids.max','17'),('child','memory.swap.max','1')]:
   a,b=shared.copy(),child.copy();(a if scope=='shared' else b)[key]=value
   with self.assertRaises(ValueError):check(a,b)
  with self.assertRaises(ValueError):check({},child)
 def test_probe_outside_budget_slice_stops_before_subprocess(self):
  from ops.local_ai import probe_allocation as probe
  with patch.object(probe.Path,'read_text',return_value='0::/unrelated.slice/probe.service\n'),patch.object(probe.subprocess,'run',side_effect=AssertionError('NO_PROCESS_ALLOWED')):
   with self.assertRaisesRegex(ValueError,'OFFLINE_PROBE_SLICE_REQUIRED'):probe.main()
