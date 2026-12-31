"""Closed SOURCE-ONLY allocation intent. No CLI, model launcher or live approval.

simulate_claim_offline is a durable negative-test primitive, not an evaluation entry point.
It never loads a model, invokes a process, writes SQLite or installs anything.
"""
import hashlib,json,os,stat
from dataclasses import replace
from pathlib import Path
from ops.local_ai import profiles,repair
from ops.local_ai.evaluate import engine_arguments,launch_arguments,PARENT
SOURCE_HEAD='cfff17186507da63e2955575e074e611923c0b9c'
TRANSACTION='compact-7b-allocation-diag1-84bd0ecc0db8bf15ddff77128e176db2'
FAILURE_PINS={'jotasks-local-ai-7b-repair1-20261026/evaluation/acceptance.json': '407498c72fc0521035bc21ca0593c7e554ebda756aa69c1dc0180c7e4de45316', 'jotasks-local-ai-7b-repair1-20261026/evaluation/argv.json': '0431e2a4bfa7dbcb780f1056a6f5d988f2a9954cb3cbf19c82cbb8c06e7c4ee1', 'jotasks-local-ai-7b-repair1-20261026/evaluation/claim.json': '710d51f21b05b7a593e7571d3e0a3a90623e724bf9cd855a3c9cee3f814bb15d', 'jotasks-local-ai-7b-repair1-20261026/evaluation/independent-live-observation.json': 'afb86683b5b22b9be0f6b9288e609b1f16878caa3d0062783b6dee693dcfab73', 'jotasks-local-ai-7b-repair1-20261026/evaluation/independent-review.json': 'd5d6196b16d737fb733effff641ba70bdb11207cfa4dc0d61f5c1f7dd88a677f', 'jotasks-local-ai-7b-repair1-20261026/evaluation/prompt.txt': '52fba57ef6ced79c517524cd60ea0bbeee06917e9ba3f3286dd787bd956919dc', 'jotasks-local-ai-7b-repair1-20261026/evaluation/request.json': 'cfe149d33d3a9207f79b31cc7c9fa0f282457ad30b424cdadd02dea7cd69f38c', 'jotasks-local-ai-7b-repair1-20261026/evaluation/result.json': '7eef69b8dea61a648838908463c92fcb3bf0fe90b4de51f05b17d0f37112db6c', 'jotasks-local-ai-7b-repair1-20261026/evaluation/schema.json': '2f521053beb1ffc22758a49934bd1e969d29a0f904405103f4743331f2c3a064', 'jotasks-local-ai-7b-repair1-20261026/evaluation/stderr.txt': 'de980acc01f9378c8d64a7b19ca199ed1c42e8c4c0c7947d07cfaaa5c61a9353', 'jotasks-local-ai-7b-repair1-20261026/evaluation/stdout.txt': '43d348790c6bf28d985411e76bef1dbe979298d089266910a1b8008b87383d38', 'jotasks-local-ai-7b-repair1-20261026/evaluation/unit-accounting.json': 'b30a5944400ae5aaf20016bcecc48a6cf823463c892c0bef82c11a8415eaa1ae'}
SOURCE_PINS={'ops/local_ai/evaluate.py': '745e84aff3b741d3c8610ac865f268aec699f1c9db3425c445484c30ef195344', 'ops/local_ai/profiles.py': 'fbef95d1ecc4d55b534ec5979f9cfdbdd069e4777f6c56e963f72d44cd4cc60b', 'ops/local_ai/probe_allocation.py': '273721fc13dece8dc125362ccf3064ab57e775260fc1849c8807ef761f76e731', 'ops/local_ai/repair.py': '1356e19767a4979b9cbd53ef0caa3a24a3692e5ad54188ead6ecee2aa73727ab', 'ops/local_ai/bounded_capture.py': '0505c1678d6fd87a4da307c80842b997b9eb4fe406d09b248fca8917e3549629', 'ops/local_ai/validate.py': '01e887db3fa2c802465e0708d94db6c724b6f173158e11fcc74f81adb2c5deea', 'ops/local_ai/interval_verifier.py': '7b5d2d35897083ab2aeeead09f0ed692074b12631ca91714144ef62039efb991', 'ai_software.py': '96cddac148f7b7e3c44042ee8c099614630ce6b6d4c544179f339ab1a1027b96'}

def canonical(value):
 return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)

def intent_sha256(value):
 return hashlib.sha256(canonical(value).encode()).hexdigest()

def intent():
 profile=replace(profiles.REPAIR,native_profile='compact-7b-v1')
 return dict(schema='jotasks-allocation-intent-v1',transaction_id=TRANSACTION,
  source_parent=SOURCE_HEAD,task_id=repair.TASK,parent_sha=PARENT,
  native_profile=profile.native_profile,model_revision=profile.revision,
  model_sha256=profile.model_sha,model_bytes=profile.model_bytes,
  engine_sha256=profiles.ENGINE_SHA,engine_revision=profiles.SOURCE_COMMIT,
  predecessor_source_sha256=repair.SOURCE,predecessor_receipts=repair.PINS.copy(),
  failure_receipts=FAILURE_PINS.copy(),source_files=SOURCE_PINS.copy(),
  failure=dict(exit=134,error='std::bad_alloc',wall_seconds=2171.728,
   vm_size_kib=8386408,unit_memory_peak_bytes=3563307008,oom_kills=0,
   allocation_proven=False,fragment_status='REJECT'),
  consumed_slots=['3b/evaluation','7b/evaluation','repair1/evaluation'],
  engine_argv=engine_arguments(profile),
  sandbox_argv=launch_arguments(profile,Path('/PINNED_ENGINE'),Path('/PINNED_MODEL'),Path('/PINNED_INPUT'),TRANSACTION+'.service'),
  files=dict(prompt_sha256='52fba57ef6ced79c517524cd60ea0bbeee06917e9ba3f3286dd787bd956919dc',
   schema_sha256='2f521053beb1ffc22758a49934bd1e969d29a0f904405103f4743331f2c3a064',
   request_sha256='cfe149d33d3a9207f79b31cc7c9fa0f282457ad30b424cdadd02dea7cd69f38c',
   output='intervals.py',stdout_bytes=8192,stderr_bytes=65536,source_bytes=4096),
  limits=dict(cpu_percent=25,memory_bytes=8589934592,swap_bytes=0,
   as_bytes=8589934592,cpu_seconds=900,wall_seconds=3600,pids=32,
   generation_tokens=1536,batch=64,microbatch=32,context=3072,threads=[1,1],gpu=0),
  model_calls=1,retry=False,production_changes=False,live_enabled=False)

def parse_approval(raw):
 def unique(pairs):
  result={}
  for key,value in pairs:
   if key in result:raise ValueError('DUPLICATE_APPROVAL_KEY')
   result[key]=value
  return result
 if type(raw) is not str or len(raw.encode())>65536:raise ValueError('INVALID_APPROVAL')
 try:value=json.loads(raw,object_pairs_hook=unique)
 except (TypeError,json.JSONDecodeError):raise ValueError('INVALID_APPROVAL') from None
 if type(value) is not dict:raise ValueError('INVALID_APPROVAL')
 return value

def validate(value,approval,context):
 # Canonical JSON preserves bool/int distinctions; extra fields fail closed.
 try:
  if canonical(value)!=canonical(intent()):raise ValueError('INTENT_CHANGED')
  expected=dict(schema='jotasks-allocation-approval-v1',
   operator_quote='Einmalige Allokationsdiagnose compact-7b-v1 separat freigegeben',
   intent_sha256=intent_sha256(value),transaction_id=TRANSACTION,model_calls=1,retry=False)
  if type(approval) is not dict or canonical(approval)!=canonical(expected):raise ValueError('SEPARATE_APPROVAL_REQUIRED')
  if context['source_head']!=SOURCE_HEAD or context['acceptance_parent']!=PARENT:raise ValueError('STALE_HEAD')
  shared=context['shared'];child=context['child']
  quota,period=map(int,shared['cpu.max'].split())
  if not (0<quota and 0<period and quota*4<=period):raise ValueError('CPU_BUDGET')
  for limits,maximum in [(shared,64),(child,32)]:
   if limits['memory.max']!='8589934592' or limits['memory.swap.max']!='0' or not 0<int(limits['pids.max'])<=maximum:raise ValueError('CGROUP_BUDGET')
  if set(child)!={'memory.max','memory.swap.max','pids.max'}:raise ValueError('CHILD_BUDGET_FIELDS')
 except (KeyError,TypeError,OverflowError):raise ValueError('INVALID_CONTRACT_CONTEXT') from None
 return 'OFFLINE_CONTRACT_VALID_NOT_AUTHORIZATION'

def verify_files(root,pins):
 root=Path(root)
 for name,expected in pins.items():
  path=root/name
  if Path(name).is_absolute() or '..' in Path(name).parts:raise ValueError('INVALID_PIN_PATH')
  # Reject symlinks in every component; never follow an evidence substitution.
  if root.is_symlink() or any(p.is_symlink() for p in [path,*path.parents] if p!=root.parent):raise ValueError('UNSAFE_PIN_FILE')
  try:
   fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
   with os.fdopen(fd,'rb') as stream:
    s=os.fstat(stream.fileno())
    if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_nlink!=1 or s.st_mode&0o002 or s.st_size>1048576:raise ValueError('UNSAFE_PIN_FILE')
    actual=hashlib.file_digest(stream,'sha256').hexdigest()
   if actual!=expected:raise ValueError('PIN_FILE_CHANGED')
  except OSError:raise ValueError('PIN_FILE_UNAVAILABLE') from None

def verify_preparation(value,approval,context):
 validate(value,approval,context)
 verify_files(Path(__file__).resolve().parents[2],SOURCE_PINS)
 verify_files(profiles.REPAIR.root.parent,FAILURE_PINS)
 verify_files(repair.ROOT,repair.PINS)
 return 'OFFLINE_PREPARATION_VERIFIED_NO_LIVE_AUTHORIZATION'

def simulate_claim_offline(root,value,approval,context):
 validate(value,approval,context)
 root=Path(root)
 # Offline only: live evaluation roots and their ancestors cannot be claimed.
 live=[profiles.LEGACY.root,profiles.SEVEN.root,profiles.REPAIR.root]
 if any(root.resolve()==p or root.resolve().is_relative_to(p) or p.is_relative_to(root.resolve()) for p in live):raise ValueError('LIVE_CLAIM_DISABLED')
 s=root.lstat()
 if root.is_symlink() or not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:raise ValueError('PRIVATE_OFFLINE_ROOT_REQUIRED')
 slot=root/TRANSACTION
 try:slot.mkdir(mode=0o700)
 except FileExistsError:raise ValueError('TRANSACTION_CONSUMED') from None
 # A crash or failure after mkdir consumes the transaction permanently.
 with (slot/'claim.json').open('x') as stream:
  json.dump(dict(offline_only=True,consumable_for_execution=False,intent_sha256=intent_sha256(value),transaction_id=TRANSACTION),stream,sort_keys=True)
  stream.flush();os.fsync(stream.fileno())
 for directory in [slot,root]:
  fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
  try:os.fsync(fd)
  finally:os.close(fd)
 return slot
