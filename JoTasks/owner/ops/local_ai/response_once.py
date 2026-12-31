"""One fixed approved evaluation of the bound response contract. No model retry."""
from pathlib import Path
from dataclasses import replace
import os,sys,json,subprocess,time,stat
from ops.local_ai import allocation_contract as c, evaluate as e, profiles, response_contract as r
from ops.local_ai.bounded_capture import capture
ROOT=Path('/home/jo-operator/jotasks-bound-response1-20261026')
REPO=Path(__file__).resolve().parents[2]
OLD=profiles.REPAIR.root/'evaluation'
PROFILE=replace(profiles.REPAIR,native_profile='compact-7b-v1')
ENGINE=PROFILE.assets/'build/bin/llama-completion'
MODEL=PROFILE.model_path
TRANSACTION='compact-bound-response1-84bd0ecc0db8bf15ddff77128e176db2'
UNIT=TRANSACTION+'.service'
NATIVE_SUFFIX=b' [end of text]\n\n\n'
PROMPT_SHA='46eab792a24ee01f687359d0f2d995acb4e17d3e69cd88e3189fa2f7a0993f08'
GRAMMAR_SHA='6447e6843ee42954041babd00f68b4c59a20ec930d122b62d4f186330babdb4d'
CONTRACT_RELEASE='ce3a5c367c9cafe9832445506917baa6f7d76acb'
CONTRACT_SHA='8fc4b7e8ecc957ec0f3a6b553b13d97364f35f4cd4e38ccd377f2941fe4770de'
NATIVE_CONTRACT_SHA='1a48973190eb50b405ed3ee77a44624df2dfb9ef778b6d101c39a5d913444bb7'
INTENT_SHA='83b23a599c077dcf9763400e896411392f89eb671dafdeab6acfae322070d257'
CONTROL_SHA='38a1c0f494d3724b3cd56c0d649b77b5dfec5cb9'
HOST_GATE=Path('/home/jo-operator/jotasks-native-profile-20261026/verify-host.py')
HOST_GATE_SHA='65c68b667e9f8b475ea5514a4c2b1318f936ae7477d264816ecaaf41f8cbbf41'
QUOTE='dann mach weiter du hast die freigabe für diesen test'

def api(path):
 result=subprocess.run(['gh','api',path],capture_output=True,text=True,timeout=20,check=True)
 return json.loads(result.stdout)

def remote_heads(release):
 if api('repos/jo-reference-owner/JoTasks/pulls/44')['head']['sha']!=release:raise ValueError('STALE_EXECUTION_HEAD')
 if api('repos/jo-reference-owner/JoControl/pulls/2')['head']['sha']!=CONTROL_SHA:raise ValueError('STALE_CONTROL_HEAD')
 if api('repos/jo-reference-owner/jotasks-reference-smoke/git/ref/heads/main')['object']['sha']!=c.PARENT:raise ValueError('STALE_ACCEPTANCE_PARENT')

def expected_approval(release,manifest,context=None):
 if context is not None:return context.expected_approval(release,manifest)
 return dict(schema='jotasks-bound-response-live-approval-v1',operator_quote=QUOTE,
  contract_release=CONTRACT_RELEASE,contract_sha256=CONTRACT_SHA,intent_sha256=INTENT_SHA,
  execution_release=release,execution_files=manifest,transaction_id=TRANSACTION,
  prompt_sha256=PROMPT_SHA,grammar_sha256=GRAMMAR_SHA,response_profile=r.PROFILE_ID,
  native_transport_suffix=NATIVE_SUFFIX.decode(),functional_attempts=1,
  model_calls=1,retry=False,production_changes=False,paid_services=False)

def check_approval(value,release,manifest,context=None):
 if type(value) is not dict or c.canonical(value)!=c.canonical(expected_approval(release,manifest,context)):raise ValueError('LIVE_APPROVAL_MISMATCH')

def argv(context=None):
 root=context.root if context is not None else ROOT
 unit=(TRANSACTION if context is None else context_module().TRANSACTION)+'.service'
 attempt=root/'evaluation'
 args=e.launch_arguments(PROFILE,ENGINE,MODEL,attempt,unit)
 index=args.index(str(attempt/'schema.json'));args[index:index+2]=[str(attempt/'response.gbnf'),'/response.gbnf']
 index=args.index('-jf');args[index:index+2]=['--grammar-file','/response.gbnf']
 return args

def check_child(limits):
 if limits.get('memory.max')!='8589934592' or limits.get('memory.swap.max')!='0' or limits.get('pids.max')!='32':raise ValueError('DIAGNOSTIC_CHILD_LIMITS')

def inputs():
 import hashlib
 data={'prompt.txt':r.prompt().encode(),'response.gbnf':r.grammar().encode(),'request.json':(c.canonical(r.binding())+'\n').encode()}
 if hashlib.sha256(data['prompt.txt']).hexdigest()!=PROMPT_SHA or hashlib.sha256(data['response.gbnf']).hexdigest()!=GRAMMAR_SHA:raise ValueError('BOUND_RESPONSE_INPUT_CHANGED')
 return data

def decode_transport(raw,*,prefix=None):
 if type(raw) is not bytes or len(raw)>8192:raise ValueError('TRANSPORT_LIMIT')
 try:
  text=raw.decode('utf-8')
  if not text.startswith(r.response_prefix() if prefix is None else prefix):raise ValueError('TRANSPORT_PREFIX')
  unused,end=json.JSONDecoder(object_pairs_hook=e.ai._unique).raw_decode(text)
  if text[end:].encode()!=NATIVE_SUFFIX:raise ValueError('NATIVE_EOG_FRAME_REQUIRED')
  return text[:end]
 except (UnicodeError,TypeError,RecursionError):raise ValueError('INVALID_TRANSPORT') from None

def syncdir(path):
 fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
 try:os.fsync(fd)
 finally:os.close(fd)

def write_json(path,value):
 with path.open('x') as stream:json.dump(value,stream,indent=2,sort_keys=True);stream.flush();os.fsync(stream.fileno())

def claim(value,context=None):
 root=context.root if context is not None else ROOT
 attempt=root/'evaluation'
 try:attempt.mkdir(mode=0o700)
 except FileExistsError:raise ValueError('DIAGNOSTIC_SLOT_CONSUMED') from None
 syncdir(root) # Even a crash before claim.json permanently consumes the slot.
 write_json(attempt/'claim.json',value);syncdir(attempt)
 return attempt

def context_module():
 from ops.local_ai import feedback_execution
 return feedback_execution

def main():
 if sys.argv[1:]==['--feedback-task']:return run_once(context_module().load_context())
 if len(sys.argv)!=1:raise ValueError('DIAGNOSTIC_NO_ARGUMENTS')
 return run_once()

def run_once(context=None):
 root=context.root if context is not None else ROOT
 transaction=TRANSACTION if context is None else context_module().TRANSACTION
 unit=transaction+'.service'
 task=c.repair.TASK if context is None else context.task
 parent=c.PARENT if context is None else context.parent
 prompt_sha=PROMPT_SHA if context is None else context.prompt_sha
 grammar_sha=GRAMMAR_SHA if context is None else context.grammar_sha
 response_profile=r.PROFILE_ID if context is None else context_module().PROFILE_ID
 if (root/'evaluation').exists() or (root/'evaluation').is_symlink():raise ValueError('DIAGNOSTIC_SLOT_CONSUMED')
 s=root.lstat()
 if root.is_symlink() or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:raise ValueError('PRIVATE_DIAGNOSTIC_ROOT_REQUIRED')
 approval_raw=context.require_approval_file() if context is not None else None
 approval=None if context is None else context_module().feedback.strict_json(approval_raw)
 def git(*args):return subprocess.check_output(['git','-C',str(REPO),*args],text=True,timeout=20).strip()
 release=git('rev-parse','HEAD')
 if git('status','--porcelain') or git('rev-parse','HEAD^')!=(CONTRACT_RELEASE if context is None else context_module().SOURCE_PARENT):raise ValueError('UNSEALED_EXECUTION_SOURCE')
 if context is None:
  if e.digest(Path(r.__file__))!=CONTRACT_SHA or e.digest(Path(c.__file__))!=NATIVE_CONTRACT_SHA or c.intent_sha256(c.intent())!=INTENT_SHA:raise ValueError('CONTRACT_CHANGED')
 manifest={p:e.digest(REPO/p) for p in [*c.SOURCE_PINS,'ops/local_ai/allocation_contract.py','ops/local_ai/response_contract.py','ops/local_ai/response_once.py']}
 if context is not None:
  for p in ['ops/local_ai/feedback_execution.py','ops/local_ai/feedback.py']:manifest[p]=e.digest(REPO/p)
 manifest['backup-verification.json']=e.digest(root/'backup-verification.json')
 if context is None:
  e.regular(root/'approval.json')
  approval=c.parse_approval((root/'approval.json').read_text())
 else:
  e.regular(root/'token-fit.json')
  token_raw=context_module().validate._feedback_read(root,'token-fit.json',65536)
  context_module().check_token_fit(context_module().feedback.strict_json(token_raw),context)
  manifest['token-fit.json']=context_module().sha(token_raw)
 check_approval(approval,release,manifest,context)
 shared=e.snapshot()
 offline=dict(schema='jotasks-allocation-approval-v1',operator_quote='Einmalige Allokationsdiagnose compact-7b-v1 separat freigegeben',intent_sha256=INTENT_SHA,transaction_id=c.TRANSACTION,model_calls=1,retry=False)
 if context is None:
  c.verify_preparation(c.intent(),offline,dict(source_head=c.SOURCE_HEAD,acceptance_parent=c.PARENT,shared=shared,child={'memory.max':'8589934592','memory.swap.max':'0','pids.max':'32'}))
 else:context_module().check_shared(shared)
 # Verify fresh restore evidence, then repeat actual protective host checks.
 backup=json.loads((root/'backup-verification.json').read_text())
 if context is not None:context_module().check_backup(backup,release)
 if not (0<=time.time()-backup['created_at_unix']<=1800 and backup['sqlite']['integrity']=='ok' and backup['sqlite']['jobs']==25 and all(v['restored_fsck'] for v in backup['repos'].values())):raise ValueError('FRESH_RESTORE_REQUIRED')
 for name,item in backup['repos'].items():
  if e.digest(root/'backup'/(name+'.bundle'))!=item['sha256']:raise ValueError('BACKUP_CHANGED')
 if e.digest(HOST_GATE)!=HOST_GATE_SHA:raise ValueError('HOST_GATE_CHANGED')
 host=subprocess.run(['/usr/bin/python3',str(HOST_GATE)],capture_output=True,text=True,check=True,timeout=30)
 host_report=json.loads(host.stdout)
 if host_report.get('host_protection_pass') is not True:raise ValueError('HOST_PROTECTION_FAILED')
 if context is None:r.verify_failure_evidence()
 data=inputs() if context is None else context.inputs()
 for path,expected,size in [(ENGINE,profiles.ENGINE_SHA,None),(MODEL,PROFILE.model_sha,PROFILE.model_bytes)]:
  info=e.regular(path)
  if (size is not None and info.st_size!=size) or e.digest(path)!=expected:raise ValueError('ASSET_CHANGED')
 # Version only; no model is mounted in this preflight.
 version=subprocess.run(e.sandbox()+['--ro-bind',str(ENGINE),'/engine','--remount-ro','/','/engine','--version'],stdin=subprocess.DEVNULL,capture_output=True,timeout=15,check=True)
 if len(version.stdout)+len(version.stderr)>=8192:raise ValueError('VERSION_OUTPUT_LIMIT')
 remote_heads(release)
 if context is not None:
  if context.require_approval_file()!=approval_raw or git('rev-parse','HEAD')!=release or git('status','--porcelain'):raise ValueError('PREFLIGHT_INPUT_CHANGED')
  for name,item in backup['repos'].items():
   if e.digest(root/'backup'/(name+'.bundle'))!=item['sha256']:raise ValueError('PREFLIGHT_BACKUP_CHANGED')
  for path,pin in manifest.items():
   base=root if path in ('token-fit.json','backup-verification.json') else REPO
   if e.digest(base/path)!=pin:raise ValueError('PREFLIGHT_INPUT_CHANGED')
 claim_data=dict(schema='jotasks-bound-response-live-claim-v1',transaction_id=transaction,
  execution_release=release,contract_release=CONTRACT_RELEASE,intent_sha256=INTENT_SHA,
  execution_files=manifest,approval_sha256=(e.digest(root/'approval.json') if context is None else context_module().sha(approval_raw)),
  task_id=task,parent_sha=parent,engine_sha256=profiles.ENGINE_SHA,
  model_sha256=PROFILE.model_sha,model_revision=PROFILE.revision,native_profile=PROFILE.native_profile,
  input_sha256=prompt_sha,grammar_sha256=grammar_sha,verifier_sha256=e.digest(e.TOOLS/'interval_verifier.py'),
  response_profile=response_profile,native_transport_suffix=NATIVE_SUFFIX.decode(),
  fresh_remote_heads_checked_at_unix=time.time(),host_before=host_report,shared_before=shared,
  model_calls=1,retry=False,launch_attempts=1)
 if context is not None:
  claim_data.update(schema='jotasks-feedback-task-live-claim-v1',contract_release=context_module().SOURCE_PARENT,**context.receipt_binding())
 attempt=claim(claim_data,context)
 for name,raw in data.items():
  with (attempt/name).open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
 write_json(attempt/'argv.json',argv(context));syncdir(attempt)
 group=None;observed=False;metrics=None;native=None;seen_pid=None;ms=MODEL.stat()
 def observe():
  nonlocal group,observed,metrics,native,seen_pid
  if group is None:
   p=subprocess.run(['systemctl','--user','show',unit,'-p','ControlGroup','--value'],capture_output=True,text=True,timeout=5)
   value=p.stdout.strip()
   if value.startswith('/user.slice/'):group=Path('/sys/fs/cgroup')/value.lstrip('/')
  if group and group.exists():
   limits={k:(group/k).read_text().strip() for k in ['memory.max','memory.swap.max','pids.max']};check_child(limits)
   metrics={k:(group/k).read_text().strip() for k in ['cpu.stat','memory.peak','memory.events',*limits]}
   # Shared parent stays enforced throughout the invocation.
   if context is None:c.validate(c.intent(),offline,dict(source_head=c.SOURCE_HEAD,acceptance_parent=c.PARENT,shared=e.snapshot(),child=limits))
   else:context_module().check_shared(e.snapshot())
   for pid in (group/'cgroup.procs').read_text().split():
    try:
     if not Path('/proc',pid,'exe').samefile(ENGINE):continue
     for line in Path('/proc',pid,'maps').read_text().splitlines():
      fields=line.split(None,5)
      if len(fields)>=5 and int(fields[4])==ms.st_ino and tuple(int(n,16) for n in fields[3].split(':'))==(os.major(ms.st_dev),os.minor(ms.st_dev)):
       observed=True;seen_pid=int(pid)
       native={k:v.strip() for line in Path('/proc',pid,'status').read_text().splitlines() if ':' in line for k,v in [line.split(':',1)] if k in ['VmSize','VmRSS','VmHWM','Threads']}
    except (OSError,ValueError):pass
 def stop():subprocess.run(['systemctl','--user','stop',unit],capture_output=True,timeout=15,check=True)
 start=time.monotonic()
 write_json(attempt/'launch-intent.json',{'launch_attempts':1,'retry':False,'unit':unit})
 try:
  proc=subprocess.Popen(argv(context),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True)
  captured=capture(proc,stop=stop,observe=observe,wall_seconds=3600)
 except BaseException:
  try:stop()
  except BaseException:pass
  write_json(attempt/'launch-failure.json',{'status':'FAILED_NO_RETRY','model_call_uncertain':True});raise
 raw=captured.pop('stdout');stderr=captured.pop('stderr')
 (attempt/'stdout.txt').write_bytes(raw);(attempt/'stderr.txt').write_bytes(stderr)
 accounting=subprocess.run(['systemctl','--user','show',unit,'-p','Result','-p','CPUUsageNSec','-p','MemoryPeak','-p','ExecMainStatus','-p','ExecMainCode'],capture_output=True,text=True,timeout=10)
 write_json(attempt/'unit-accounting.json',dict(line.split('=',1) for line in accounting.stdout.splitlines() if '=' in line))
 result=dict(schema='jotasks-bound-response-result-v1',transaction_id=transaction,
  task_id=task,parent_sha=parent,execution_release=release,
  model_calls_started=1 if observed else None,launch_attempts=1,actual_model_invocation_verified=observed,
  observed_pid=seen_pid,observed_native_status=native,observed_metrics=metrics,
  engine_sha256=profiles.ENGINE_SHA,model_sha256=PROFILE.model_sha,
  capture=captured,wall_seconds=round(time.monotonic()-start,3),
  raw_stdout_sha256=e.digest(attempt/'stdout.txt'),raw_stderr_sha256=e.digest(attempt/'stderr.txt'),
  stdout_bytes=len(raw),stderr_bytes=len(stderr),model_response_complete=False,
  functional_test='NOT_RUN_PRECEDING_GATE',production_installed=False,cost_cents=0,ai_e2e_verified=False)
 if observed and captured['reason']=='COMPLETED' and captured['returncode']==0:
  try:
   candidate=(r.parse(decode_transport(raw)) if context is None else context.parse(decode_transport(raw,prefix=context.prefix)))
   candidate.update(model_call_verified=True,model_identity_verified=True,provider='llama.cpp-cpu',model=PROFILE.identity,cost_cents=0,raw_output_sha256=result['raw_stdout_sha256'])
   write_json(attempt/'candidate.json',candidate)
   with (attempt/'intervals.py').open('x') as f:f.write(candidate['files'][0]['content'])
   (attempt/'intervals.py').chmod(0o400)
   result.update(model_response_complete=True,source_sha256=candidate['files'][0]['sha256'],functional_test='PENDING_BOUND_SANDBOX_ONCE')
  except (ValueError,KeyError,TypeError,UnicodeError):result['parse_status']='REJECT_INCOMPLETE_OR_UNBOUND'
 if context is not None:result.update(schema='jotasks-feedback-task-result-v1',input_sha256=prompt_sha,grammar_sha256=grammar_sha,**context.receipt_binding())
 write_json(attempt/'result.json',result);syncdir(attempt);syncdir(root)
 if result['model_response_complete']:
  functional=functional_once(result,candidate,context)
  print(json.dumps({'functional':functional}))
 print(json.dumps(result))
def functional_once(result,candidate,context=None):
 # Only an actual, complete, audited bound model response reaches source execution.
 if (result.get('model_response_complete') is not True or result.get('actual_model_invocation_verified') is not True
     or result.get('capture',{}).get('reason')!='COMPLETED' or result.get('capture',{}).get('returncode')!=0
     or candidate.get('model_call_verified') is not True):raise ValueError('FUNCTIONAL_PRECEDING_GATE')
 root=ROOT if context is None else context.root
 task=c.repair.TASK if context is None else context.task
 parent=c.PARENT if context is None else context.parent
 transaction=TRANSACTION if context is None else context_module().TRANSACTION
 attempt=root/'evaluation';claim_data=json.loads((attempt/'claim.json').read_text())
 if context is not None:context.check_functional_binding(candidate,claim_data)
 source_sha=candidate['files'][0]['sha256']
 if (e.digest(attempt/'intervals.py')!=source_sha or e.digest(e.TOOLS/'interval_verifier.py')!=claim_data['verifier_sha256']
     or candidate['input_sha256']!=claim_data['input_sha256'] or candidate['task_id']!=task
     or candidate['parent_sha']!=parent):raise ValueError('FUNCTIONAL_BINDING_CHANGED')
 r.verifier.audit((attempt/'intervals.py').read_text())
 functional_claim=dict(task_id=task,parent_sha=parent,source_sha256=source_sha,verifier_sha256=claim_data['verifier_sha256'],attempts=1)
 if context is not None:functional_claim.update(input_sha256=context.prompt_sha,grammar_sha256=context.grammar_sha,**context.receipt_binding())
 write_json(attempt/'functional-claim.json',functional_claim);syncdir(attempt)
 unit=transaction+'-functional.service'
 args=['/usr/bin/systemd-run','--user','--wait','--pipe','--slice=jotasks-ai-budget.slice','--unit='+unit,
  '--property=MemoryMax=256M','--property=MemorySwapMax=0','--property=TasksMax=16','--property=RuntimeMaxSec=30',
  '--property=NoNewPrivileges=yes','--property=UMask=0077',*e.sandbox(),
  '--ro-bind',str(e.TOOLS/'interval_verifier.py'),'/harness.py','--ro-bind',str(attempt/'intervals.py'),'/candidate.py',
  '--remount-ro','/','/usr/bin/prlimit','--as=268435456','--cpu=5','--fsize=8192','--nofile=32','--','/usr/bin/python3','-I','/harness.py','/candidate.py']
 write_json(attempt/'functional-argv.json',args)
 def stop():subprocess.run(['systemctl','--user','stop',unit],timeout=10,check=True,capture_output=True)
 def shared_guard():
  limits=e.snapshot();q,p=map(int,limits['cpu.max'].split())
  if not (q>0 and p>0 and q*4<=p and limits['memory.max']=='8589934592' and limits['memory.swap.max']=='0' and 0<int(limits['pids.max'])<=64):raise ValueError('FUNCTIONAL_SHARED_BUDGET')
 shared_guard()
 proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True)
 captured=capture(proc,stop=stop,observe=shared_guard,wall_seconds=30,stdout_limit=8192,stderr_limit=8192)
 raw=captured.pop('stdout');stderr=captured.pop('stderr');(attempt/'functional-stdout.txt').write_bytes(raw);(attempt/'functional-stderr.txt').write_bytes(stderr)
 write_json(attempt/'functional-capture.json',captured)
 from ops.local_ai.validate import functional_receipt
 receipt=functional_receipt(raw,captured,claim_data,source_sha)
 if context is not None:
  receipt.update(input_sha256=context.prompt_sha,grammar_sha256=context.grammar_sha,
   execution_release=claim_data['execution_release'],engine_sha256=profiles.ENGINE_SHA,
   model_sha256=profiles.SEVEN.model_sha,**context.receipt_binding())
 actual=subprocess.run(['systemctl','--user','show',unit,'-p','MemoryMax','-p','MemorySwapMax','-p','TasksMax','-p','NoNewPrivileges'],capture_output=True,text=True,timeout=10,check=True)
 limits=dict(line.split('=',1) for line in actual.stdout.splitlines() if '=' in line)
 if limits!={'MemoryMax':'268435456','MemorySwapMax':'0','TasksMax':'16','NoNewPrivileges':'yes'}:receipt.update(functional_pass=False,resource_gate='REJECT')
 write_json(attempt/'functional-limits.json',limits);write_json(attempt/'functional-result.json',receipt);syncdir(attempt)
 return receipt

if __name__=='__main__':main()
