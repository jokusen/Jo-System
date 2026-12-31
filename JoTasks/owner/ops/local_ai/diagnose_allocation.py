"""Exactly one separately approved compact-7b allocation diagnostic. No retries."""
from pathlib import Path
from dataclasses import replace
import os,sys,json,subprocess,time,stat
from ops.local_ai import allocation_contract as c, evaluate as e, profiles
from ops.local_ai.bounded_capture import capture
ROOT=Path('/home/jo-operator/jotasks-allocation-diag1-20261026')
REPO=Path(__file__).resolve().parents[2]
OLD=profiles.REPAIR.root/'evaluation'
PROFILE=replace(profiles.REPAIR,native_profile='compact-7b-v1')
ENGINE=PROFILE.assets/'build/bin/llama-completion'
MODEL=PROFILE.model_path
UNIT=c.TRANSACTION+'.service'
CONTRACT_RELEASE='d6f83918c3db6020d867cb4f776f61338fc38c30'
CONTRACT_SHA='1a48973190eb50b405ed3ee77a44624df2dfb9ef778b6d101c39a5d913444bb7'
INTENT_SHA='83b23a599c077dcf9763400e896411392f89eb671dafdeab6acfae322070d257'
CONTROL_SHA='38a1c0f494d3724b3cd56c0d649b77b5dfec5cb9'
HOST_GATE=Path('/home/jo-operator/jotasks-native-profile-20261026/verify-host.py')
HOST_GATE_SHA='65c68b667e9f8b475ea5514a4c2b1318f936ae7477d264816ecaaf41f8cbbf41'
QUOTE='Ja, genau einen echten Diagnoselauf nach allen Gates'

def api(path):
 result=subprocess.run(['gh','api',path],capture_output=True,text=True,timeout=20,check=True)
 return json.loads(result.stdout)

def remote_heads(release):
 if api('repos/jo-reference-owner/JoTasks/pulls/44')['head']['sha']!=release:raise ValueError('STALE_EXECUTION_HEAD')
 if api('repos/jo-reference-owner/JoControl/pulls/2')['head']['sha']!=CONTROL_SHA:raise ValueError('STALE_CONTROL_HEAD')
 if api('repos/jo-reference-owner/jotasks-reference-smoke/git/ref/heads/main')['object']['sha']!=c.PARENT:raise ValueError('STALE_ACCEPTANCE_PARENT')

def expected_approval(release,manifest):
 return dict(schema='jotasks-allocation-live-approval-v1',operator_quote=QUOTE,
  contract_release=CONTRACT_RELEASE,contract_sha256=CONTRACT_SHA,intent_sha256=INTENT_SHA,
  execution_release=release,execution_files=manifest,transaction_id=c.TRANSACTION,
  model_calls=1,retry=False,production_changes=False,paid_services=False)

def check_approval(value,release,manifest):
 if type(value) is not dict or c.canonical(value)!=c.canonical(expected_approval(release,manifest)):raise ValueError('LIVE_APPROVAL_MISMATCH')

def argv():return e.launch_arguments(PROFILE,ENGINE,MODEL,ROOT/'evaluation',UNIT)

def check_child(limits):
 if limits.get('memory.max')!='8589934592' or limits.get('memory.swap.max')!='0' or limits.get('pids.max')!='32':raise ValueError('DIAGNOSTIC_CHILD_LIMITS')

def inputs():
 try:data={name:(OLD/name).read_bytes() for name in ['prompt.txt','schema.json','request.json']}
 except OSError:raise ValueError('DIAGNOSTIC_INPUT_UNAVAILABLE') from None
 for name,raw in data.items():
  import hashlib
  if hashlib.sha256(raw).hexdigest()!=c.intent()['files'][name.split('.')[0]+'_sha256']:raise ValueError('DIAGNOSTIC_INPUT_CHANGED')
 return data

def syncdir(path):
 fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
 try:os.fsync(fd)
 finally:os.close(fd)

def write_json(path,value):
 with path.open('x') as stream:json.dump(value,stream,indent=2,sort_keys=True);stream.flush();os.fsync(stream.fileno())

def claim(value):
 attempt=ROOT/'evaluation'
 try:attempt.mkdir(mode=0o700)
 except FileExistsError:raise ValueError('DIAGNOSTIC_SLOT_CONSUMED') from None
 syncdir(ROOT) # Even a crash before claim.json permanently consumes the slot.
 write_json(attempt/'claim.json',value);syncdir(attempt)
 return attempt

def main():
 if len(sys.argv)!=1:raise ValueError('DIAGNOSTIC_NO_ARGUMENTS')
 if (ROOT/'evaluation').exists() or (ROOT/'evaluation').is_symlink():raise ValueError('DIAGNOSTIC_SLOT_CONSUMED')
 s=ROOT.lstat()
 if ROOT.is_symlink() or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:raise ValueError('PRIVATE_DIAGNOSTIC_ROOT_REQUIRED')
 def git(*args):return subprocess.check_output(['git','-C',str(REPO),*args],text=True,timeout=20).strip()
 release=git('rev-parse','HEAD')
 if git('status','--porcelain') or git('rev-parse','HEAD^')!=CONTRACT_RELEASE:raise ValueError('UNSEALED_EXECUTION_SOURCE')
 if e.digest(Path(c.__file__))!=CONTRACT_SHA or c.intent_sha256(c.intent())!=INTENT_SHA:raise ValueError('CONTRACT_CHANGED')
 manifest={p:e.digest(REPO/p) for p in [*c.SOURCE_PINS,'ops/local_ai/allocation_contract.py','ops/local_ai/diagnose_allocation.py']}
 manifest['backup-verification.json']=e.digest(ROOT/'backup-verification.json')
 e.regular(ROOT/'approval.json')
 approval=c.parse_approval((ROOT/'approval.json').read_text());check_approval(approval,release,manifest)
 shared=e.snapshot()
 offline=dict(schema='jotasks-allocation-approval-v1',operator_quote='Einmalige Allokationsdiagnose compact-7b-v1 separat freigegeben',intent_sha256=INTENT_SHA,transaction_id=c.TRANSACTION,model_calls=1,retry=False)
 c.verify_preparation(c.intent(),offline,dict(source_head=c.SOURCE_HEAD,acceptance_parent=c.PARENT,shared=shared,child={'memory.max':'8589934592','memory.swap.max':'0','pids.max':'32'}))
 # Verify fresh restore evidence, then repeat actual protective host checks.
 backup=json.loads((ROOT/'backup-verification.json').read_text())
 if not (0<=time.time()-backup['created_at_unix']<=1800 and backup['sqlite']['integrity']=='ok' and backup['sqlite']['jobs']==25 and all(v['restored_fsck'] for v in backup['repos'].values())):raise ValueError('FRESH_RESTORE_REQUIRED')
 for name,item in backup['repos'].items():
  if e.digest(ROOT/'backup'/(name+'.bundle'))!=item['sha256']:raise ValueError('BACKUP_CHANGED')
 if e.digest(HOST_GATE)!=HOST_GATE_SHA:raise ValueError('HOST_GATE_CHANGED')
 host=subprocess.run(['/usr/bin/python3',str(HOST_GATE)],capture_output=True,text=True,check=True,timeout=30)
 host_report=json.loads(host.stdout)
 if host_report.get('host_protection_pass') is not True:raise ValueError('HOST_PROTECTION_FAILED')
 data=inputs()
 for path,expected,size in [(ENGINE,profiles.ENGINE_SHA,None),(MODEL,PROFILE.model_sha,PROFILE.model_bytes)]:
  info=e.regular(path)
  if (size is not None and info.st_size!=size) or e.digest(path)!=expected:raise ValueError('ASSET_CHANGED')
 # Version only; no model is mounted in this preflight.
 version=subprocess.run(e.sandbox()+['--ro-bind',str(ENGINE),'/engine','--remount-ro','/','/engine','--version'],stdin=subprocess.DEVNULL,capture_output=True,timeout=15,check=True)
 if len(version.stdout)+len(version.stderr)>=8192:raise ValueError('VERSION_OUTPUT_LIMIT')
 remote_heads(release)
 claim_data=dict(schema='jotasks-allocation-live-claim-v1',transaction_id=c.TRANSACTION,
  execution_release=release,contract_release=CONTRACT_RELEASE,intent_sha256=INTENT_SHA,
  execution_files=manifest,approval_sha256=e.digest(ROOT/'approval.json'),
  task_id=c.repair.TASK,parent_sha=c.PARENT,engine_sha256=profiles.ENGINE_SHA,
  model_sha256=PROFILE.model_sha,model_revision=PROFILE.revision,native_profile=PROFILE.native_profile,
  fresh_remote_heads_checked_at_unix=time.time(),host_before=host_report,shared_before=shared,
  model_calls=1,retry=False,launch_attempts=1)
 attempt=claim(claim_data)
 for name,raw in data.items():
  with (attempt/name).open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
 write_json(attempt/'argv.json',argv());syncdir(attempt)
 group=None;observed=False;metrics=None;native=None;seen_pid=None;ms=MODEL.stat()
 def observe():
  nonlocal group,observed,metrics,native,seen_pid
  if group is None:
   p=subprocess.run(['systemctl','--user','show',UNIT,'-p','ControlGroup','--value'],capture_output=True,text=True,timeout=5)
   value=p.stdout.strip()
   if value.startswith('/user.slice/'):group=Path('/sys/fs/cgroup')/value.lstrip('/')
  if group and group.exists():
   limits={k:(group/k).read_text().strip() for k in ['memory.max','memory.swap.max','pids.max']};check_child(limits)
   metrics={k:(group/k).read_text().strip() for k in ['cpu.stat','memory.peak','memory.events',*limits]}
   # Shared parent stays enforced throughout the invocation.
   c.validate(c.intent(),offline,dict(source_head=c.SOURCE_HEAD,acceptance_parent=c.PARENT,shared=e.snapshot(),child=limits))
   for pid in (group/'cgroup.procs').read_text().split():
    try:
     if not Path('/proc',pid,'exe').samefile(ENGINE):continue
     for line in Path('/proc',pid,'maps').read_text().splitlines():
      fields=line.split(None,5)
      if len(fields)>=5 and int(fields[4])==ms.st_ino and tuple(int(n,16) for n in fields[3].split(':'))==(os.major(ms.st_dev),os.minor(ms.st_dev)):
       observed=True;seen_pid=int(pid)
       native={k:v.strip() for line in Path('/proc',pid,'status').read_text().splitlines() if ':' in line for k,v in [line.split(':',1)] if k in ['VmSize','VmRSS','VmHWM','Threads']}
    except (OSError,ValueError):pass
 def stop():subprocess.run(['systemctl','--user','stop',UNIT],capture_output=True,timeout=15,check=True)
 start=time.monotonic()
 write_json(attempt/'launch-intent.json',{'launch_attempts':1,'retry':False,'unit':UNIT})
 try:
  proc=subprocess.Popen(argv(),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True)
  captured=capture(proc,stop=stop,observe=observe,wall_seconds=3600)
 except BaseException:
  try:stop()
  except BaseException:pass
  write_json(attempt/'launch-failure.json',{'status':'FAILED_NO_RETRY','model_call_uncertain':True});raise
 raw=captured.pop('stdout');stderr=captured.pop('stderr')
 (attempt/'stdout.txt').write_bytes(raw);(attempt/'stderr.txt').write_bytes(stderr)
 accounting=subprocess.run(['systemctl','--user','show',UNIT,'-p','Result','-p','CPUUsageNSec','-p','MemoryPeak','-p','ExecMainStatus','-p','ExecMainCode'],capture_output=True,text=True,timeout=10)
 write_json(attempt/'unit-accounting.json',dict(line.split('=',1) for line in accounting.stdout.splitlines() if '=' in line))
 result=dict(schema='jotasks-allocation-diagnostic-result-v1',transaction_id=c.TRANSACTION,
  task_id=c.repair.TASK,parent_sha=c.PARENT,execution_release=release,
  model_calls_started=1 if observed else None,launch_attempts=1,actual_model_invocation_verified=observed,
  observed_pid=seen_pid,observed_native_status=native,observed_metrics=metrics,
  engine_sha256=profiles.ENGINE_SHA,model_sha256=PROFILE.model_sha,
  capture=captured,wall_seconds=round(time.monotonic()-start,3),
  raw_stdout_sha256=e.digest(attempt/'stdout.txt'),raw_stderr_sha256=e.digest(attempt/'stderr.txt'),
  stdout_bytes=len(raw),stderr_bytes=len(stderr),model_response_complete=False,
  functional_test='NOT_RUN_DIAGNOSTIC_ONLY',production_installed=False,cost_cents=0,ai_e2e_verified=False)
 if observed and captured['reason']=='COMPLETED' and captured['returncode']==0:
  try:
   text=raw.decode();decoded,end=json.JSONDecoder(object_pairs_hook=e.ai._unique).raw_decode(text.lstrip())
   if text.lstrip()[end:].strip() not in ('','[end of text]'):raise ValueError('EXTRA_OUTPUT')
   binding=json.loads(data['request.json']);candidate=e.ai.candidate(text.lstrip()[:end],binding)
   write_json(attempt/'candidate.json',candidate)
   with (attempt/'intervals.py').open('x') as f:f.write(candidate['files'][0]['content'])
   (attempt/'intervals.py').chmod(0o400)
   result.update(model_response_complete=True,source_sha256=candidate['files'][0]['sha256'])
  except (ValueError,KeyError,TypeError,UnicodeError):result['parse_status']='REJECT_INCOMPLETE_OR_UNBOUND'
 write_json(attempt/'result.json',result);syncdir(attempt);syncdir(ROOT)
 print(json.dumps(result))
if __name__=='__main__':main()
