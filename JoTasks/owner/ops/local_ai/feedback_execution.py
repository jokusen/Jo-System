"""Pinned feedback-task adapter for response_once, not an owner or a launcher.

Loading/parsing is offline. No approval is issued here. The existing driver must
check a separately supplied private approval and all preflight gates before claim.
"""
from dataclasses import dataclass
from pathlib import Path
import hashlib,json,re
import ai_software as ai
from ops.local_ai import response_contract as response, profiles, feedback, validate

SOURCE_PARENT='6d1c631d2375cdc054b2572bf0480cfa44083be6'
PACKET_ROOT=Path('/home/jo-operator/jotasks-feedback-contract-20261026')
EXECUTION_ROOT=Path('/home/jo-operator/jotasks-feedback-task-a0c03451687b6949f2cf94a208552f26')
TRANSACTION='feedback-task-a0c03451687b6949f2cf94a208552f26'
PROFILE_ID='feedback-bound-response-v1'
QUOTE='Freigabe für genau einen Modelllauf des feedbackgebundenen Vertrags 0d6448d9f5812363344dcb3b62bf9b52a60df6b0ce791616750f2805884f5639'
PINS={
 'contract.json':'0d6448d9f5812363344dcb3b62bf9b52a60df6b0ce791616750f2805884f5639',
 'feedback.json':'1783851ac1b85097f4f2a7d960bb781e99ffdb7c7ee440febb3d8363d05232f2',
 'prompt.txt':'31e95a417eab81d47c8968b4249010e9710f401c7725b1117bf477c71ce70fed',
 'request.json':'4c3840b93cea0145ae1e67f27aa04807a7ec7403a1e81c61d978a28827e1ac37',
 'response.gbnf':'f26f868d114ca8ed5503197a627f320ee053dd99c997f04cfabe0351a2a8f372',
}
def sha(raw):return hashlib.sha256(raw).hexdigest()
def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)

@dataclass(frozen=True)
class Context:
 contract:dict
 files:dict
 @property
 def root(self):return EXECUTION_ROOT
 @property
 def task(self):return self.contract['task_id']
 @property
 def parent(self):return self.contract['parent_sha']
 @property
 def prefix(self):return self.contract['response_contract']['prefix']
 @property
 def prompt_sha(self):return sha(self.files['prompt.txt'])
 @property
 def grammar_sha(self):return sha(self.files['response.gbnf'])
 @property
 def request(self):return feedback.strict_json(self.files['request.json'])
 def inputs(self):return dict(self.files)
 def receipt_binding(self):
  return dict(contract_sha256=sha(self.files['contract.json']),feedback_sha256=sha(self.files['feedback.json']),
   spec_sha256=self.request['spec_sha256'])
 def expected_approval(self,release,manifest):
  return dict(schema='jotasks-feedback-task-live-approval-v1',operator_quote=QUOTE,
   task_id=self.task,parent_sha=self.parent,source_parent=SOURCE_PARENT,
   execution_release=release,execution_files=manifest,transaction_id=TRANSACTION,
   **self.receipt_binding(),prompt_sha256=self.prompt_sha,grammar_sha256=self.grammar_sha,
   engine_sha256=profiles.ENGINE_SHA,model_sha256=profiles.SEVEN.model_sha,
   response_profile=PROFILE_ID,native_transport_suffix=' [end of text]\n\n\n',
   functional_attempts=1,model_calls=1,retry=False,production_changes=False,paid_services=False)
 def require_approval_file(self):
  # Fail before git, host checks, claim or any subprocess when no new approval exists.
  try:
   from ops.local_ai.evaluate import regular
   regular(self.root/'approval.json')
   raw=validate._feedback_read(self.root,'approval.json',65536)
   feedback.strict_json(raw)
   return raw
  except (OSError,AssertionError,ValueError,TypeError):raise ValueError('SEPARATE_FEEDBACK_APPROVAL_REQUIRED') from None
 def parse(self,raw):
  try:
   if type(raw) is not str or not 1<=len(raw.encode())<=8192 or not raw.startswith(self.prefix) or not raw.endswith('}'):
    raise ValueError('frame')
   value=feedback.strict_json(raw.encode())
   if list(value)!=['task_id','parent_sha','spec_sha256','path','content']:raise ValueError('keys')
   source=value['content']
   if type(source) is not str or not 1<=len(source.encode())<=2048:raise ValueError('size')
   response.verifier.audit(source) # AST/compile only; never verifier.verify.
   candidate=ai.candidate(raw,self.request)
   candidate['legacy_contract_prompt_sha256']=candidate['input_sha256']
   candidate.update(input_sha256=self.prompt_sha,response_prompt_sha256=self.prompt_sha,
    response_grammar_sha256=self.grammar_sha,response_profile=PROFILE_ID,**self.receipt_binding())
   return candidate
  except (ValueError,KeyError,TypeError,SyntaxError,UnicodeError,RecursionError):
   raise ValueError('INVALID_FEEDBACK_RESPONSE') from None
 def check_functional_binding(self,candidate,claim):
  expected=dict(task_id=self.task,parent_sha=self.parent,input_sha256=self.prompt_sha,
   grammar_sha256=self.grammar_sha,verifier_sha256=self.contract['intended_execution']['verifier_sha256'],**self.receipt_binding())
  if any(type(claim.get(k)) is not type(v) or claim.get(k)!=v for k,v in expected.items()):raise ValueError('FUNCTIONAL_FEEDBACK_CLAIM_BINDING')
  expected.pop('grammar_sha256');expected.pop('verifier_sha256');expected['response_grammar_sha256']=self.grammar_sha
  if any(type(candidate.get(k)) is not type(v) or candidate.get(k)!=v for k,v in expected.items()):raise ValueError('FUNCTIONAL_FEEDBACK_CANDIDATE_BINDING')

def expected_token_fit(context,prompt_tokens):
 return dict(schema='jotasks-feedback-token-fit-v1',measurement='PINNED_ENGINE_TOKENIZER_NO_INFERENCE',
  prompt_sha256=context.prompt_sha,engine_sha256=profiles.ENGINE_SHA,model_sha256=profiles.SEVEN.model_sha,
  prompt_tokens=prompt_tokens,special_tokens_included=True,generation_tokens=1536,context_tokens=3072)

def check_token_fit(value,context):
 # This is an operator-approved external measurement, not tokenizer authentication.
 # Its exact bytes are additionally bound by the fresh execution approval manifest.
 if (type(value) is not dict or type(value.get('prompt_tokens')) is not int
     or not 0<value['prompt_tokens']<=1536
     or canonical(value)!=canonical(expected_token_fit(context,value['prompt_tokens']))):
  raise ValueError('BOUND_TOKEN_FIT_REQUIRED')

def check_shared(shared):
 try:
  quota,period=map(int,shared['cpu.max'].split())
  if not (0<quota and 0<period and quota*4<=period and shared['memory.max']=='8589934592'
      and shared['memory.swap.max']=='0' and 0<int(shared['pids.max'])<=64):raise ValueError('SHARED_BUDGET')
 except (ValueError,TypeError,KeyError):raise ValueError('SHARED_BUDGET') from None

def load_context():
 """Read only the exact prepared packet and original sealed evidence; no slot."""
 try:
  files={name:validate._feedback_read(PACKET_ROOT,name,65536) for name in PINS}
  if any(sha(files[name])!=pin for name,pin in PINS.items()):raise ValueError('packet')
  contract=feedback.strict_json(files['contract.json']);old=feedback.strict_json(files['feedback.json'])
  root=Path('/home/jo-operator/jotasks-bound-response1-20261026')
  seal_raw=validate._feedback_read(root,'evidence-seal.json',65536)
  if sha(seal_raw)!=validate.FEEDBACK_SEAL_SHA256:raise ValueError('seal')
  seal=feedback.strict_json(seal_raw)
  if len(seal)!=46:raise ValueError('seal size')
  selected={}
  for path,pin in seal.items():
   data=validate._feedback_read(root,path,1048576)
   if sha(data)!=pin:raise ValueError('original evidence')
   if path in feedback.EVIDENCE_PATHS:selected[path]=data
  verified=feedback.build_failure_feedback(selected,trusted_hashes={p:seal[p] for p in feedback.EVIDENCE_PATHS},
   binding=old['binding'],current_head=SOURCE_PARENT,expected_head=SOURCE_PARENT)
  if canonical(old)!=canonical(verified):raise ValueError('feedback')
  ctx=Context(contract,files)
  if canonical(ctx.request)!=canonical(ai.request(ctx.task,ctx.parent,evaluation_profile='local-qwen7b-v1')):
   raise ValueError('request')
  return ctx
 except (OSError,ValueError,KeyError,TypeError,UnicodeError,RecursionError):
  raise ValueError('FEEDBACK_PACKET_REJECTED') from None

def check_backup(value,release):
 import time,math
 try:
  heads=dict(original='2c42f831e9140578562ac3c04e97078c0a3a1340',
   installed='4e10901681baa67a489bbf62a596630ef5d15786',
   control='38a1c0f494d3724b3cd56c0d649b77b5dfec5cb9',source=release)
  stamp=value['created_at_unix']
  if type(stamp) not in (int,float) or not math.isfinite(stamp) or not 0<=time.time()-stamp<=1800:raise ValueError('freshness')
  if value['sqlite']['integrity']!='ok' or type(value['sqlite']['jobs']) is not int or value['sqlite']['jobs']!=25 or value['sqlite']['isolated_restore'] is not True:raise ValueError('restore')
  if set(value['repos'])!=set(heads):raise ValueError('four repositories required')
  for name,head in heads.items():
   item=value['repos'][name]
   if (item['head']!=head or item['restored_fsck'] is not True or type(item['sha256']) is not str
       or re.fullmatch('[0-9a-f]{64}',item['sha256']) is None):raise ValueError('repository restore')
 except (ValueError,TypeError,KeyError):raise ValueError('FRESH_FOUR_REPO_RESTORE_REQUIRED') from None
