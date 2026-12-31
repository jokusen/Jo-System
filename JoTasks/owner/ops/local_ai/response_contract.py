"""Fixed offline prompt/response preparation. No launcher, approval or source execution."""
import hashlib,json
import ai_software as ai
from ops.local_ai import allocation_contract as c,profiles,interval_verifier as verifier
PROFILE_ID='compact-bound-response-v1'
SOURCE_PARENT='371e7fbb3a13bf1f8ff7d104859292d57fca46b7'
TASK=c.repair.TASK
PARENT=c.PARENT
NATIVE_INTENT_SHA='83b23a599c077dcf9763400e896411392f89eb671dafdeab6acfae322070d257'
SPEC_SHA='7236fe946997958a072d3173db0fd12afcb0991d2346c1fec1090ace798d637a'
MAX_SOURCE_BYTES=2048
MAX_WIRE_BYTES=8192
FAILURE_PINS={'evaluation/stdout.txt': '8d8746ff4ac20dc3135fa06d8702d3ad501598ff969a5d4811c48605ea0be75e', 'evaluation/result.json': '347299a8bc888c9f49539dbc7ffb5e60c22b4811f3a273252d8149d7b7f870d1', 'evaluation/acceptance.json': 'b6de712c36496a9d0cd0b05976e2439e5bc339fe95b9af40699c96cf423f1c30', 'independent-result-review.json': '2682b2fee4f66ab7d5dae5273d41044bd09fd2f10f2f141a343688f1c9f72f45'}

def binding():
 if hashlib.sha256(ai.SPECIFICATION.encode()).hexdigest()!=SPEC_SHA:raise ValueError('RESPONSE_SPECIFICATION_CHANGED')
 return ai.request(TASK,PARENT,evaluation_profile='local-qwen7b-v1')

def validate_binding(value):
 if type(value) is not dict or c.canonical(value)!=c.canonical(binding()):raise ValueError('RESPONSE_REQUEST_CHANGED')

def response_prefix():
 b=binding()
 return json.dumps({**{k:b[k] for k in ['task_id','parent_sha','spec_sha256']},'path':ai.PATH},separators=(',',':'))[:-1]+',"content":'

def prompt():
 # Full original specification; recorded defects only, no replacement algorithm.
 return ('<|im_start|>system\nReturn only one JSON object. No tools, prose, tests or examples.<|im_end|>\n'
  '<|im_start|>user\n'+ai.SPECIFICATION+
  '\nPrevious REJECT: shallow-copy aliases/mutation; bool and outer-type validation; adjacency; repeated print demos. Fix all.'
  '\nKeep complete source within 2048 UTF-8 bytes. Start exactly with '+response_prefix()+
  ' then one JSON string containing only the function, then }. Stop immediately.<|im_end|>\n<|im_start|>assistant\n')

def grammar():
 # Fixed literal header enforces binding before content, unlike property ordering.
 return 'root ::= '+json.dumps(response_prefix())+' string "}"\n'+GRAMMAR_STRING

GRAMMAR_STRING = 'string ::= "\\"" char+ "\\""\nchar ::= [^"\\\\\\x7F\\x00-\\x1F] | "\\\\" (["\\\\bfnrt] | "u" [0-9a-fA-F]{4})\n'

def parse(raw):
 try:
  if type(raw) is not str or not 1<=len(raw.encode('utf-8'))<=MAX_WIRE_BYTES:raise ValueError('RESPONSE_WIRE_LIMIT')
  if not raw.startswith(response_prefix()) or not raw.endswith('}'):raise ValueError('RESPONSE_PREFIX_OR_TRAILING_DATA')
  value=json.loads(raw,object_pairs_hook=ai._unique)
  if type(value) is not dict or list(value)!=['task_id','parent_sha','spec_sha256','path','content']:raise ValueError('RESPONSE_KEYS_OR_ORDER')
  source=value['content']
  if type(source) is not str or not 1<=len(source.encode('utf-8'))<=MAX_SOURCE_BYTES:raise ValueError('RESPONSE_SOURCE_LIMIT')
  verifier.audit(source) # AST and compile only, never verifier.verify/exec/eval.
  candidate=ai.candidate(raw,binding())
  candidate['legacy_contract_prompt_sha256']=candidate['input_sha256']
  candidate['input_sha256']=_sha(prompt())
  candidate.update(response_profile=PROFILE_ID,response_prompt_sha256=_sha(prompt()),response_grammar_sha256=_sha(grammar()))
  return candidate
 except (SyntaxError,RecursionError,UnicodeError,TypeError,KeyError):raise ValueError('INVALID_BOUND_RESPONSE') from None

def _sha(text):return hashlib.sha256(text.encode('utf-8')).hexdigest()

def bundle():
 native=c.intent()
 if c.intent_sha256(native)!=NATIVE_INTENT_SHA:raise ValueError('NATIVE_INTENT_CHANGED')
 proposed=list(native['engine_argv']);index=proposed.index('-jf')
 proposed[index:index+2]=['--grammar-file','/response.gbnf']
 return dict(schema='jotasks-offline-response-contract-v1',profile=PROFILE_ID,
  source_parent=SOURCE_PARENT,task_id=TASK,parent_sha=PARENT,
  specification=ai.SPECIFICATION,spec_sha256=binding()['spec_sha256'],
  request=binding(),request_sha256=_sha(c.canonical(binding())),
  prompt=prompt(),prompt_sha256=_sha(prompt()),prompt_bytes=len(prompt().encode()),
  grammar=grammar(),grammar_sha256=_sha(grammar()),response_prefix=response_prefix(),
  failure_receipts=FAILURE_PINS.copy(),native_intent_sha256=NATIVE_INTENT_SHA,
  engine_sha256=profiles.ENGINE_SHA,model_sha256=profiles.SEVEN.model_sha,
  model_revision=profiles.SEVEN.revision,native_profile='compact-7b-v1',
  proposed_engine_argv=proposed,limits=native['limits'],max_source_bytes=MAX_SOURCE_BYTES,max_wire_bytes=MAX_WIRE_BYTES,
  live_enabled=False,selected_by_launcher=False,approval_issued=False,
  tokenizer_or_model_tested=False,model_success_proven=False)

def verify_failure_evidence(root=None):
 if root is None:root=profiles.REPAIR.root.parent/'jotasks-allocation-diag1-20261026'
 c.verify_files(root,FAILURE_PINS)
 return 'SEALED_FAILURE_EVIDENCE_VERIFIED_READ_ONLY'
