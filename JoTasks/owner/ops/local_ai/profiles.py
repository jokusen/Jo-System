"""Closed operator-approved evaluation profiles; never selected by a prompt."""
from dataclasses import dataclass, replace
from pathlib import Path
import json
from ops.local_ai import repair
SOURCE_COMMIT='2280f0fd163b03d4331d49e08460f66502e35854'
ENGINE_SHA='ed14e5c972aeeffa30ba4c08dd18a87c323a65353904238883f2762770da17c6'
ASSETS=Path('/home/jo-operator/jotasks-local-ai-20261025')
@dataclass(frozen=True)
class Profile:
 name:str
 root:Path
 model_name:str
 model_sha:str
 model_bytes:int
 revision:str
 wall_seconds:int
 cpu_seconds:int
 generation_tokens:int
 native_profile:str="legacy-v1"
 @property
 def assets(self):return ASSETS
 @property
 def request_profile(self):return 'local-qwen7b-v1' if self.name in ('7b','repair-7b') else None
 @property
 def model_path(self):return (SEVEN.root if self.name=='repair-7b' else self.root)/self.model_name
 @property
 def identity(self):
  return 'Qwen/Qwen2.5-Coder-'+('7B' if self.name=='repair-7b' else self.name.upper())+'-Instruct-GGUF@'+self.revision+'/q4_k_m'
 def expected_approval(self):
  a=dict(operator_quote='du hast meine freigabe',scope='isolated_cpu_provision_and_one_bounded_evaluation',source_commit=SOURCE_COMMIT,model_sha256=self.model_sha,production_changes=False,paid_services=False,autostart=False)
  if self.name in ('7b','repair-7b'):
   a.update(operator_quote='ist genemiggt',scope='isolated_cpu_7b_provision_and_one_bounded_evaluation',model_revision=self.revision,model_bytes=self.model_bytes,engine_sha256=ENGINE_SHA,transfer_limit_bytes=5000000000,wall_seconds=3600,cpu_seconds=900,generation_tokens=1536,model_calls=1,repair_iterations=0,reviews=1)
  if self.name=='repair-7b':
   a.update(operator_quote='du hast die freigabe',scope='one_error_bound_7b_repair',transfer_limit_bytes=0,repair_iterations=1,task_id=repair.TASK,predecessor_source_sha256=repair.SOURCE,predecessor_receipts=repair.PINS,production_changes=False)
  if self.native_profile=="compact-7b-v1":a.update(native_allocation_profile=self.native_profile)
  elif self.native_profile!="legacy-v1":raise ValueError("INVALID_NATIVE_PROFILE")
  return a
 def check_approval(self,value):
  if type(value) is not dict or json.dumps(value,sort_keys=True)!=json.dumps(self.expected_approval(),sort_keys=True):raise ValueError('APPROVAL_PROFILE_MISMATCH')
LEGACY=Profile('3b',ASSETS,'qwen2.5-coder-3b-instruct-q4_k_m.gguf','724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7',2104932800,'f74adce6aa16316c625447af059dbebe4983757c',600,150,768)
SEVEN=Profile('7b',Path('/home/jo-operator/jotasks-local-ai-7b-20261026'),'qwen2.5-coder-7b-instruct-q4_k_m.gguf','509287f78cb4d4cf6b3843734733b914b2c158e43e22a7f4bf5e963800894d3c',4683073536,'13fb94bfda8c8cf22497dc57b78f391a9acb426a',3600,900,1536)
REPAIR=Profile('repair-7b',Path('/home/jo-operator/jotasks-local-ai-7b-repair1-20261026'),SEVEN.model_name,SEVEN.model_sha,SEVEN.model_bytes,SEVEN.revision,3600,900,1536)
def profile_for_cli(args):
 if len(args)==3 and args[1:]==["--native-profile","compact-7b-v1"] and args[0] in ("--run-once-7b","--repair-once-7b"):
  return replace(SEVEN if args[0]=="--run-once-7b" else REPAIR,native_profile="compact-7b-v1")
 if args==['--repair-once-7b']:return REPAIR
 if args==['--run-once']:return LEGACY
 if args==['--run-once-7b']:return SEVEN
 raise ValueError('FIXED_EVALUATION_PROFILE_REQUIRED')
