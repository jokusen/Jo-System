"""One explicitly authorized local evaluation, never a production-owner install."""
from pathlib import Path
import os,sys,json,hashlib,subprocess,time,stat
R=Path('/home/jo-operator/jotasks-local-ai-20261025')
REPO=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(REPO))
import ai_software as ai
from ops.local_ai.bounded_capture import capture
from ops.local_ai.profiles import profile_for_cli,ENGINE_SHA
TOOLS=Path(__file__).resolve().parent
MODEL_NAME='qwen2.5-coder-3b-instruct-q4_k_m.gguf'
MODEL_SHA='724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7'
SOURCE_SHA='3e64cac314dbb3fa31f91cebf897d32bad2b78cb75460495ff8cf556503f5fdd'
PARENT='d71e825f868e7e878ef3b00307ede5cd6ce2baaf'
SLICE=Path('/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/jotasks.slice/jotasks-ai.slice/jotasks-ai-budget.slice')
def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def regular(path):
 s=path.lstat()
 assert stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and not s.st_mode&0o022
 return s
def sandbox():
 return ['/usr/bin/bwrap','--unshare-all','--unshare-user','--disable-userns','--die-with-parent','--new-session',
 '--cap-drop','ALL','--ro-bind','/usr','/usr','--symlink','usr/bin','/bin',
 '--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev',
 '--size','16777216','--tmpfs','/tmp','--dir','/work','--chdir','/work',
 '--clearenv','--setenv','PATH','/usr/bin:/bin']
def snapshot():
 return {k:(SLICE/k).read_text().strip() for k in ['cpu.max','cpu.stat','memory.max','memory.peak','pids.max','memory.swap.max']}
def verify_remote_parent():
 try:
  result=subprocess.run(['gh','api','repos/jo-reference-owner/jotasks-reference-smoke/git/ref/heads/main','--jq','.object.sha'],capture_output=True,text=True,timeout=15)
 except (OSError,subprocess.TimeoutExpired):raise ValueError('ACCEPTANCE_PARENT_UNVERIFIED') from None
 if result.returncode!=0 or result.stdout.strip()!=PARENT:raise ValueError('STALE_OR_UNVERIFIED_ACCEPTANCE_PARENT')
 return PARENT
def engine_arguments(profile):
 # Closed allocation choices only. No paths/options from a task or model response.
 if profile.native_profile not in ('legacy-v1','compact-7b-v1'):
  raise ValueError('INVALID_NATIVE_PROFILE')
 if profile.native_profile=='compact-7b-v1' and profile.name not in ('7b','repair-7b'):
  raise ValueError('INVALID_NATIVE_PROFILE')
 args=['/engine','-m','/model.gguf','--no-conversation','--no-display-prompt','--simple-io','--no-warmup','--color','off','--temp','0','--seed','20261025','-n',str(profile.generation_tokens),'-c','3072','-t','1','-tb','1','-ngl','0','-f','/prompt.txt','-jf','/schema.json']
 if profile.native_profile=='compact-7b-v1':
  args+=['-b','64','-ub','32','--load-mode','mmap','--no-repack','--fit','off']
 return args
def launch_arguments(profile,engine,model,attempt,unit):
 native=sandbox()+['--ro-bind',str(engine),'/engine','--ro-bind',str(model),'/model.gguf','--ro-bind',str(attempt/'prompt.txt'),'/prompt.txt','--ro-bind',str(attempt/'schema.json'),'/schema.json','--remount-ro','/',
 '/usr/bin/prlimit','--as=8589934592','--cpu='+str(profile.cpu_seconds),'--fsize=65536','--nofile=64','--',
 *engine_arguments(profile)]
 return ['/usr/bin/systemd-run','--user','--wait','--pipe','--slice=jotasks-ai-budget.slice','--unit='+unit,'--property=MemoryMax=8G','--property=MemorySwapMax=0','--property=TasksMax=32','--property=RuntimeMaxSec='+str(profile.wall_seconds),'--property=NoNewPrivileges=yes','--property=Nice=15','--property=UMask=0077',*native]
def main():
 profile=profile_for_cli(sys.argv[1:]);R=profile.root;MODEL_SHA=profile.model_sha
 if (R/'evaluation').exists():raise ValueError('EVALUATION_SLOT_CONSUMED')
 assert R.stat().st_uid==os.getuid() and stat.S_IMODE(R.stat().st_mode)==0o700 and not R.is_symlink()
 approval=json.loads((R/'approval.json').read_text(),object_pairs_hook=ai._unique)
 profile.check_approval(approval)
 for unit in ['jotasks-ai-build-20261025.service','jotasks-ai-build-resume-20261025.service','jotasks-ai-build-finish-20261025.service']:
  assert subprocess.run(['systemctl','--user','is-active','--quiet',unit]).returncode!=0
 source=json.loads((profile.assets/'source-verification.json').read_text());assert source['compiled_tree_matches_pinned_archive'] and source['archive_sha256']==SOURCE_SHA
 engine=profile.assets/'build/bin/llama-completion';model=profile.model_path
 es=regular(engine);ms=regular(model);assert ms.st_size==profile.model_bytes
 assert digest(engine)==ENGINE_SHA
 assert digest(model)==MODEL_SHA and digest(profile.assets/'llama-source.tar.gz')==SOURCE_SHA
 limits=snapshot();quota,period=map(int,limits['cpu.max'].split());assert quota/period<=0.25
 assert limits['memory.max']=='8589934592' and int(limits['pids.max'])<=64 and limits['memory.swap.max']=='0'
 # No model loaded by this version/namespace preflight. It precedes the one-shot claim.
 base=sandbox()+['--ro-bind',str(engine),'/engine','--remount-ro','/']
 version=subprocess.run(base+['/engine','--version'],stdin=subprocess.DEVNULL,capture_output=True,timeout=15)
 assert version.returncode==0 and len(version.stdout)+len(version.stderr)<8192
 repair_binding=None
 if profile.name=='repair-7b':
  from ops.local_ai import repair
  repair_binding=repair.predecessor()
 seed='isolated-local-evaluation-20261025:' if profile.name=='3b' else 'isolated-local-evaluation-20261026:'+MODEL_SHA+':'
 binding=ai.request(repair_binding['task_id'] if repair_binding else hashlib.sha256((seed+PARENT+ai.SPECIFICATION).encode()).hexdigest()[:32],PARENT,evaluation_profile=profile.request_profile)
 assert binding['limits']['wall_seconds']==profile.wall_seconds and binding['limits']['generation_tokens']==profile.generation_tokens
 remote_parent=verify_remote_parent();remote_parent_checked_at=time.time()
 task_id=binding['task_id'];unit='jotasks-ai-eval-'+task_id+('-repair1' if repair_binding else '')+'.service'
 # mkdir is a durable one-use claim; changing request IDs cannot bypass this fixed evaluation marker.
 attempt=R/'evaluation';attempt.mkdir(mode=0o700)
 prompt='<|im_start|>system\nYou are Qwen, a coding assistant. Output only the requested JSON. No tools.<|im_end|>\n<|im_start|>user\n'+ai.prompt(binding)+(repair.feedback() if repair_binding else '')+'<|im_end|>\n<|im_start|>assistant\n'
 schema={'type':'object','properties':{**{k:{'const':binding[k]} for k in ['task_id','parent_sha','spec_sha256']},'path':{'const':'intervals.py'},'content':{'type':'string'}},'required':['task_id','parent_sha','spec_sha256','path','content'],'additionalProperties':False}
 (attempt/'request.json').write_text(json.dumps(binding,sort_keys=True,indent=2)+'\n')
 (attempt/'prompt.txt').write_text(prompt)
 (attempt/'schema.json').write_text(json.dumps(schema,sort_keys=True)+'\n')
 for path in [attempt/'request.json',attempt/'prompt.txt',attempt/'schema.json']:
  with path.open('rb') as stream:os.fsync(stream.fileno())
 claim={'fresh_remote_parent_sha':remote_parent,'remote_parent_checked_at_unix':remote_parent_checked_at,'task_id':task_id,'parent_sha':PARENT,'source_commit':'2280f0fd163b03d4331d49e08460f66502e35854','engine_sha256':digest(engine),'model_sha256':MODEL_SHA,'input_sha256':digest(attempt/'prompt.txt'),'schema_sha256':digest(attempt/'schema.json'),'functional_coordinator_sha256':digest(TOOLS/'validate.py'),'verifier_sha256':digest(TOOLS/'interval_verifier.py'),'capture_sha256':digest(TOOLS/'bounded_capture.py'),'contract_module_sha256':digest(Path(ai.__file__)),'source_tree_manifest_sha256':source['source_manifest_sha256'],'approval_sha256':digest(R/'approval.json'),'profile_module_sha256':digest(TOOLS/'profiles.py'),'native_allocation_profile':profile.native_profile,'script_sha256':digest(Path(__file__)),'version_stdout':version.stdout.decode(errors='replace'),'version_stderr':version.stderr.decode(errors='replace'),'limits_before':limits,'attempts':1}
 if repair_binding:claim.update(repair_binding,repair_module_sha256=digest(TOOLS/'repair.py'))
 with (attempt/'claim.json').open('x') as f:json.dump(claim,f,indent=2);f.flush();os.fsync(f.fileno())
 for directory in [attempt,R]:
  fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY);os.fsync(fd);os.close(fd)
 argv=launch_arguments(profile,engine,model,attempt,unit)
 (attempt/'argv.json').write_text(json.dumps(argv,indent=2)+'\n')
 start=time.monotonic();observed=False;seen_pid=None;group=None;last_metrics=None;native_status=None
 def observe():
  nonlocal group,last_metrics,observed,seen_pid,native_status
  if group is None:
   value=subprocess.run(['systemctl','--user','show',unit,'-p','ControlGroup','--value'],capture_output=True,text=True,timeout=5).stdout.strip()
   if value.startswith('/user.slice/'):group=Path('/sys/fs/cgroup')/value.lstrip('/')
  if group and group.exists():
   try:
    last_metrics={k:(group/k).read_text().strip() for k in ['cpu.stat','memory.peak','memory.max','pids.max']}
    for pid in (group/'cgroup.procs').read_text().split():
     try:
      if not Path('/proc',pid,'exe').samefile(engine):continue
      for line in Path('/proc',pid,'maps').read_text().splitlines():
       parts=line.split(None,5)
       if len(parts)>=5 and int(parts[4])==ms.st_ino and tuple(int(n,16) for n in parts[3].split(':'))==(os.major(ms.st_dev),os.minor(ms.st_dev)):
        observed=True;seen_pid=int(pid)
        native_status={k:v.strip() for line in Path('/proc',pid,'status').read_text().splitlines() if ':' in line for k,v in [line.split(':',1)] if k in ['VmRSS','VmHWM','VmSize','Threads']}
     except (OSError,ValueError):pass
   except OSError:pass
 def stop():
  subprocess.run(['systemctl','--user','stop',unit],timeout=15,check=True,capture_output=True)
 captured={'reason':'LAUNCH_FAILED','returncode':None,'stdout':b'','stderr':b'','observed_bytes':{},'stop_callback_succeeded':None}
 try:
  proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True)
  captured=capture(proc,stop=stop,observe=observe,wall_seconds=profile.wall_seconds)
 except BaseException:
  try:stop()
  except BaseException:pass
 raw=captured.pop('stdout');stderr=captured.pop('stderr')
 (attempt/'stdout.txt').write_bytes(raw);(attempt/'stderr.txt').write_bytes(stderr)
 try:
  accounting=subprocess.run(['systemctl','--user','show',unit,'-p','Result','-p','CPUUsageNSec','-p','MemoryPeak','-p','ExecMainStatus','-p','ExecMainCode'],capture_output=True,text=True,timeout=5)
  unit_accounting=dict(line.split('=',1) for line in accounting.stdout.splitlines() if '=' in line)
 except (OSError,subprocess.TimeoutExpired):unit_accounting={'accounting':'UNAVAILABLE'}
 (attempt/'unit-accounting.json').write_text(json.dumps(unit_accounting,indent=2)+'\n')
 report={'schema':'jotasks-local-ai-evaluation-v1','task_id':task_id,'parent_sha':PARENT,'launch_attempts':1,'model_calls_started':1 if observed else None,'attempts':1,'returncode':captured['returncode'],'capture':captured,'wall_seconds':round(time.monotonic()-start,3),'engine_sha256':claim['engine_sha256'],'model_sha256':MODEL_SHA,'actual_model_invocation_verified':bool(observed and raw),'model_response_complete':False,'model_identity_verified':observed,'model_call_verified':False,'actual_engine_model_mapping_observed':observed,'observed_pid':seen_pid,'observed_native_status':native_status,'observed_metrics':last_metrics,'input_sha256':claim['input_sha256'],'schema_sha256':claim['schema_sha256'],'raw_stdout_sha256':digest(attempt/'stdout.txt'),'raw_stderr_sha256':digest(attempt/'stderr.txt'),'captured_stdout_bytes':len(raw),'cost_cents':0,'owner_installed':False,'github_delivered':False,'ai_e2e_verified':False,'research_evaluation_only':True,'model_license':'apache-2.0' if profile.name in ('7b','repair-7b') else 'qwen-research','phase':'MODEL_OUTPUT_CAPTURED' if captured['reason']=='COMPLETED' and captured['returncode']==0 and observed and raw else 'BLOCKED'}
 (attempt/'result.json').write_text(json.dumps(report,indent=2)+'\n')
 assert captured['reason']=='COMPLETED' and captured['returncode']==0 and observed and raw
 text=raw.decode();decoded,end=json.JSONDecoder(object_pairs_hook=ai._unique).raw_decode(text.lstrip())
 remaining=text.lstrip()[end:]
 assert remaining.strip() in ('','[end of text]')
 candidate=ai.candidate(text.lstrip()[:end],binding)
 candidate['contract_prompt_sha256']=candidate['input_sha256']
 candidate['input_sha256']=claim['input_sha256']
 candidate['schema_sha256']=claim['schema_sha256']
 candidate.update(provider='llama.cpp-cpu',model=profile.identity,model_identity_verified=True,model_call_verified=True,cost_cents=0,raw_output_sha256=report['raw_stdout_sha256'])
 (attempt/'candidate.json').write_text(json.dumps(candidate,indent=2)+'\n')
 (attempt/'intervals.py').write_text(candidate['files'][0]['content'])
 (attempt/'intervals.py').chmod(0o400)
 report.update(phase='CANDIDATE_AVAILABLE',model_response_complete=True,model_call_verified=True,source_sha256=candidate['files'][0]['sha256'])
 (attempt/'result.json').write_text(json.dumps(report,indent=2)+'\n')
 print(json.dumps({'candidate_available':True,'task_id':task_id,'model_identity_verified':True,'phase':'VALIDATION_REQUIRED'}))
if __name__=='__main__':main()
