"""Single isolated functional check of the retained model candidate; no retries."""
import os,sys,json,subprocess,hashlib,time,re
from pathlib import Path
REPO=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(REPO))
def functional_receipt(raw,captured,claim,source_sha):
 """Check verifier transport and exact result shape, never execute candidate source.

 A pass is only a bound functional result. It does not attest model provenance,
 independent review, resource enforcement or delivery; those remain separate gates.
 """
 receipt=dict(schema='jotasks-functional-gate-v1',task_id=claim['task_id'],
  parent_sha=claim['parent_sha'],verifier_sha256=claim['verifier_sha256'],
  source_sha256=source_sha,functional_pass=False)
 def unique(pairs):
  value={}
  for key,item in pairs:
   if key in value:raise ValueError('duplicate key')
   value[key]=item
  return value
 def invalid_constant(unused):raise ValueError('nonfinite JSON')
 try:
  if (type(raw) is not bytes or not 1<=len(raw)<=8192
      or type(captured) is not dict or captured.get('reason')!='COMPLETED'
      or type(captured.get('returncode')) is not int
      or type(source_sha) is not str or re.fullmatch('[0-9a-f]{64}',source_sha) is None):
   return receipt
  value=json.loads(raw.decode('utf-8'),object_pairs_hook=unique,parse_constant=invalid_constant)
  if type(value) is not dict or value.get('schema')!='jotasks-interval-functional-v1':return receipt
  # Exact original verifier success shape: contradictory/extra fields cannot pass.
  passed=(captured['returncode']==0
   and set(value)=={'schema','functional_pass','source_sha256','cases'}
   and value['functional_pass'] is True and value['source_sha256']==source_sha
   and type(value['cases']) is int and value['cases']==157)
  receipt['functional_pass']=bool(passed)
  if passed:receipt['cases']=157
  elif (captured['returncode']!=0 and set(value)=={'schema','functional_pass','error_class'}
        and value['functional_pass'] is False
        and value['error_class'] in ('AssertionError','ValueError','TypeError')):
   receipt['error_class']=value['error_class']
 except (ValueError,TypeError,UnicodeError,RecursionError):pass
 return receipt

# Trust anchor for the retained original evidence, independent of caller data.
FEEDBACK_SEAL_SHA256='e4c13a4d9b323f921fa627f0a4615edb7b981707a7e12643b42be238bc7f8329'

def _feedback_read(root, relative, limit):
 """Bounded openat reads: no followed symlinks, FIFOs, devices or path escapes."""
 import stat
 parts=Path(relative).parts
 if not parts or Path(relative).is_absolute() or '..' in parts:raise ValueError('path')
 fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
 try:
  for part in parts[:-1]:
   child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
   os.close(fd);fd=child
  child=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
  with os.fdopen(child,'rb') as stream:
   info=os.fstat(stream.fileno())
   if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid():raise ValueError('file')
   raw=stream.read(limit+1)
  if len(raw)>limit:raise ValueError('limit')
  return raw
 except OSError:
  raise ValueError('file') from None
 finally:os.close(fd)

def _feedback_head(expected_head):
 head=subprocess.check_output(['git','-C',str(REPO),'rev-parse','HEAD'],text=True,timeout=10).strip()
 dirty=subprocess.check_output(['git','-C',str(REPO),'status','--porcelain','--untracked-files=normal'],text=True,timeout=10)
 if dirty or head!=expected_head:raise ValueError('unsealed producer')
 return head

def feedback_receipt(root, *, expected_head, evidence_profile='bound-response-v1'):
 """Read-only adapter in the existing verifier transport; never call main/run once.

 expected_head is the caller's freshly checked PR44 remote SHA. The local HEAD
 must match it. This authenticates only the pinned historical evidence set.
 """
 if evidence_profile=='feedback-task-v1':
  from ops.local_ai.feedback_task import archive_receipt
  return archive_receipt(root,expected_head=expected_head)
 if evidence_profile!='bound-response-v1':raise ValueError('FEEDBACK_EVIDENCE_REJECTED')
 from ops.local_ai.feedback import build_failure_feedback,strict_json,EVIDENCE_PATHS
 try:
  root=Path(root)
  def read(relative,limit=1048576):return _feedback_read(root,relative,limit)
  seal_raw=read('evidence-seal.json',65536)
  if hashlib.sha256(seal_raw).hexdigest()!=FEEDBACK_SEAL_SHA256:raise ValueError('seal')
  seal=strict_json(seal_raw)
  if len(seal)!=46:raise ValueError('seal count')
  evidence={}
  for path,pin in seal.items():
   if type(path) is not str or Path(path).is_absolute() or '..' in Path(path).parts:raise ValueError('path')
   raw=read(path)
   if hashlib.sha256(raw).hexdigest()!=pin:raise ValueError('changed evidence')
   if path in EVIDENCE_PATHS:evidence[path]=raw
  head=_feedback_head(expected_head)
  binding=dict(task_id='84bd0ecc0db8bf15ddff77128e176db2',parent_sha='d71e825f868e7e878ef3b00307ede5cd6ce2baaf',
   execution_release='a4ab10cc49324476bfc44a3c3cad1e7cc6772974',
   transaction_id='compact-bound-response1-84bd0ecc0db8bf15ddff77128e176db2',
   spec_sha256='7236fe946997958a072d3173db0fd12afcb0991d2346c1fec1090ace798d637a',
   source_sha256=seal['evaluation/intervals.py'],
   verifier_sha256=seal['executed-sources/ops/local_ai/interval_verifier.py'],
   engine_sha256='ed14e5c972aeeffa30ba4c08dd18a87c323a65353904238883f2762770da17c6',
   model_sha256='509287f78cb4d4cf6b3843734733b914b2c158e43e22a7f4bf5e963800894d3c')
  return build_failure_feedback(evidence,trusted_hashes={p:seal[p] for p in EVIDENCE_PATHS},
   binding=binding,current_head=head,expected_head=expected_head)
 except (OSError,subprocess.SubprocessError,ValueError,TypeError,KeyError,UnicodeError,RecursionError):
  raise ValueError('FEEDBACK_EVIDENCE_REJECTED') from None

def feedback_main(args):
 import argparse
 parser=argparse.ArgumentParser(description='Read-only sealed failure feedback; no execution authority.')
 parser.add_argument('--expected-head',required=True)
 parser.add_argument('--evidence-profile',choices=['bound-response-v1','feedback-task-v1'],default='bound-response-v1')
 options=parser.parse_args(args)
 if options.evidence_profile=='feedback-task-v1':
  root=Path('/home/jo-operator/jotasks-feedback-task-a0c03451687b6949f2cf94a208552f26')
  result=feedback_receipt(root,expected_head=options.expected_head,evidence_profile=options.evidence_profile)
 else:result=feedback_receipt(Path('/home/jo-operator/jotasks-bound-response1-20261026'),expected_head=options.expected_head)
 print(json.dumps(result,sort_keys=True))

def main():
 if sys.argv[1:2]==['--feedback-only']:
  return feedback_main(sys.argv[2:])
 from ops.local_ai.evaluate import sandbox,digest,TOOLS,profile_for_cli
 profile=profile_for_cli(sys.argv[1:]);R=profile.root
 from ops.local_ai.bounded_capture import capture
 attempt=R/'evaluation'
 claim=json.loads((attempt/'claim.json').read_text())
 assert digest(Path(__file__))==claim['functional_coordinator_sha256']
 result=json.loads((attempt/'result.json').read_text())
 assert result['phase']=='CANDIDATE_AVAILABLE' and result['model_call_verified']
 assert digest(TOOLS/'interval_verifier.py')==claim['verifier_sha256']
 assert digest(TOOLS/'bounded_capture.py')==claim['capture_sha256']
 assert digest(attempt/'intervals.py')==result['source_sha256']
 with (attempt/'functional-claim.json').open('x') as f:
  json.dump({'source_sha256':result['source_sha256'],'verifier_sha256':claim['verifier_sha256'],'attempts':1},f);f.flush();os.fsync(f.fileno())
 fd=os.open(attempt,os.O_RDONLY|os.O_DIRECTORY);os.fsync(fd);os.close(fd)
 unit='jotasks-ai-functional-'+claim['task_id']+('-repair1' if profile.name=='repair-7b' else '')+'.service'
 argv=['/usr/bin/systemd-run','--user','--wait','--pipe','--slice=jotasks-ai-budget.slice','--unit='+unit,'--property=MemoryMax=256M','--property=MemorySwapMax=0','--property=TasksMax=16','--property=RuntimeMaxSec=30','--property=NoNewPrivileges=yes','--property=UMask=0077',*sandbox(),'--ro-bind',str(TOOLS/'interval_verifier.py'),'/harness.py','--ro-bind',str(attempt/'intervals.py'),'/candidate.py','--remount-ro','/','/usr/bin/prlimit','--as=268435456','--cpu=5','--fsize=8192','--nofile=32','--','/usr/bin/python3','-I','/harness.py','/candidate.py']
 (attempt/'functional-argv.json').write_text(json.dumps(argv,indent=2)+'\n')
 p=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 def stop():subprocess.run(['systemctl','--user','stop',unit],check=True,timeout=5,capture_output=True)
 r=capture(p,stop=stop,observe=lambda:None,wall_seconds=30,stdout_limit=8192,stderr_limit=8192)
 (attempt/'functional-stdout.txt').write_bytes(r.pop('stdout'))
 (attempt/'functional-stderr.txt').write_bytes(r.pop('stderr'))
 (attempt/'functional-capture.json').write_text(json.dumps(r,indent=2)+'\n')
 verification=functional_receipt((attempt/'functional-stdout.txt').read_bytes(),r,claim,result['source_sha256'])
 (attempt/'functional-result.json').write_text(json.dumps(verification,indent=2)+'\n')
 print(json.dumps(verification))
 assert verification['functional_pass']
if __name__=="__main__":main()
