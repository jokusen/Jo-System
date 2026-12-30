# SPDX-License-Identifier: EUPL-1.2
"""Fixed AI software contract at the existing owner boundary.

This module supplies the fixed contract to the separately gated App Server adapter.
No inference, source execution, credentials, subprocesses or SQLite writes here.
Parsing does NOT attest a model call, functional correctness or review.
"""
import ast
import difflib
import hashlib
import json
import re

KIND = 'software_intervals_v1'
PATH = 'intervals.py'
# Shared pin for the existing functional verifier, not a new verification authority.
VERIFIER_SHA256 = '7b5d2d35897083ab2aeeead09f0ed692074b12631ca91714144ef62039efb991'
SPECIFICATION = (
    'Implement merge_intervals(intervals) in intervals.py. Accept a list of at most '
    '128 two-element lists of integers (booleans excluded), each -1000000 <= start '
    '<= end <= 1000000. Reject every other input with ValueError. Return a new '
    'outer list and new inner [start,end] lists sorted by start; no returned list may alias input. Merge overlapping or adjacent '
    'closed integer intervals. Do not mutate input. Empty input returns []. '
    'Handle unsorted, nested, duplicate, negative and touching intervals. '
    'No imports, I/O, global state, annotations, decorators or default arguments. '
    'Only one top-level function named merge_intervals with argument intervals.'
)


def _json(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)


def request(task_id,parent_sha,*,evaluation_profile=None):
    if (type(task_id) is not str or not re.fullmatch('[0-9a-f]{32}',task_id)
            or type(parent_sha) is not str or not re.fullmatch('[0-9a-f]{40}',parent_sha)):
        raise ValueError('INVALID_AI_TASK_BINDING')
    if evaluation_profile not in (None,'local-qwen7b-v1'):
        raise ValueError('INVALID_AI_EVALUATION_PROFILE')
    result = dict(schema='jotasks-ai-request-v1',task_id=task_id,parent_sha=parent_sha,
        specification=SPECIFICATION,spec_sha256=hashlib.sha256(SPECIFICATION.encode()).hexdigest(),
        allowed_files=[PATH],limits=dict(model_calls=1,repair_iterations=0,reviews=1,
            wall_seconds=600,cpu_seconds=150,memory_bytes=8589934592,generation_tokens=768,
            output_bytes=8192,max_cost_cents=0),
        required_gates=['provider_identity','actual_call_receipt','hard_resource_limits',
                        'isolated_functional_tests','independent_review','broker_scope'])
    if evaluation_profile=='local-qwen7b-v1':
        result['evaluation_profile']=evaluation_profile
        result['limits'].update(wall_seconds=3600,cpu_seconds=900,generation_tokens=1536)
    return result


def prompt(bound_request):
    # Rebuild instead of trusting a caller-controlled instruction/specification.
    if type(bound_request) is not dict:
        raise ValueError('AI_REQUEST_CHANGED')
    try:
        expected=request(bound_request['task_id'],bound_request['parent_sha'],
                         evaluation_profile=bound_request.get('evaluation_profile'))
        if bound_request != expected or _json(bound_request) != _json(expected):
            raise ValueError('AI_REQUEST_CHANGED')
    except (ValueError,TypeError,KeyError,RecursionError):
        raise ValueError('AI_REQUEST_CHANGED') from None
    return ('Use no tools or files. Respond only with a JSON object with exactly '
            'task_id,parent_sha,spec_sha256,path,content. content must be complete '
            'Python source; path must be intervals.py. Task: '+_json(expected))


def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError('DUPLICATE_AI_RESPONSE_KEY')
        result[key]=value
    return result


def _invalid_constant(_):
    raise ValueError("AI_RESPONSE_NONFINITE")

def candidate(text,bound_request):
    """Preserve the exact candidate; never execute or regenerate model source."""
    prompt(bound_request)  # validates the full immutable input contract
    try:
        if type(text) is not str or len(text)>8192 or len(text.encode('utf-8'))>8192:
            raise ValueError('AI_RESPONSE_LIMIT')
        reply=json.loads(text,object_pairs_hook=_unique,parse_constant=_invalid_constant)
        if (type(reply) is not dict or set(reply)!={'task_id','parent_sha','spec_sha256','path','content'}
                or any(reply[k]!=bound_request[k] for k in ('task_id','parent_sha','spec_sha256'))
                or reply['path']!=PATH or type(reply['content']) is not str
                or not 1<=len(reply['content'].encode('utf-8'))<=4096):
            raise ValueError('AI_RESPONSE_SCOPE_MISMATCH')
        source=reply['content']
        tree=ast.parse(source,filename=PATH)
        if len(list(ast.walk(tree)))>512 or len(tree.body)!=1:
            raise ValueError('AI_SOURCE_STRUCTURE')
        fn=tree.body[0]
        if (type(fn) is not ast.FunctionDef or fn.name!='merge_intervals'
                or fn.decorator_list or fn.returns or getattr(fn,'type_params',[])
                or ast.dump(fn.args)!=ast.dump(ast.parse('def merge_intervals(intervals): pass').body[0].args)
                or any(isinstance(n,(ast.Import,ast.ImportFrom,ast.Global,ast.Nonlocal,
                                     ast.ClassDef,ast.AsyncFunctionDef,ast.Yield,ast.YieldFrom)) for n in ast.walk(tree))):
            raise ValueError('AI_SOURCE_STRUCTURE')
        compile(tree,PATH,'exec')  # compile only; never exec/eval in the owner
    except (SyntaxError,RecursionError,UnicodeError,TypeError):
        raise ValueError('INVALID_AI_RESPONSE') from None
    digest=hashlib.sha256(source.encode()).hexdigest()
    return dict(schema='jotasks-ai-candidate-v1',phase='VALIDATION_REQUIRED',
        task_id=bound_request['task_id'],parent_sha=bound_request['parent_sha'],
        spec_sha256=bound_request['spec_sha256'],
        input_sha256=hashlib.sha256(prompt(bound_request).encode()).hexdigest(),
        output_sha256=hashlib.sha256(text.encode()).hexdigest(),
        files=[dict(path=PATH,content=source,sha256=digest)],
        diff=''.join(difflib.unified_diff([],source.splitlines(keepends=True),
                                        fromfile='/dev/null',tofile='b/'+PATH)),
        syntax_checked=True,functional_tests='NOT_RUN',independent_review='NOT_RUN',
        provider=None,model=None,model_identity_verified=False,model_call_verified=False,
        usage=None,cost_cents=None,delivery_status='NOT_DELIVERED',hardware_action='NONE')


def unavailable(bound_request):
    """Offline blocked fixture; never claim an actual provider quota or status."""
    prompt(bound_request)
    return dict(phase='BLOCKED',reason='PROVIDER_NOT_OBSERVED',
        task_id=bound_request['task_id'],parent_sha=bound_request['parent_sha'],
        spec_sha256=bound_request['spec_sha256'],
        input_sha256=hashlib.sha256(prompt(bound_request).encode()).hexdigest(),
        model_call_verified=False,model_identity_verified=False,
        provider=None,model=None,usage=None,cost_cents=None,
        provider_gates=dict(codex='NOT_OBSERVED',local_engine='NOT_OBSERVED',
                            desktop_cloud='NOT_OBSERVED'),
        delivery_status='NOT_DELIVERED')

def correction_draft(*, job_id, status, phase, request_id, source_ref,
                     cancelled, contract, proof):
    """Describe one bound rejected candidate; never create or authorize work.

    Only called with the matching owner receipt from the read-only projection.
    No source, provider grant, command or raw exception is returned. The draft
    ID is deterministic, not a consumed execution grant or a retry counter.
    """
    if (type(job_id) is not int or job_id < 1 or status != 'paused'
            or phase != 'VALIDATION_REQUIRED' or type(cancelled) is not int
            or cancelled != 0 or type(contract) is not dict or type(proof) is not dict
            or type(request_id) is not str or not re.fullmatch('[0-9a-f]{32}',request_id)
            or source_ref != 'codex-owner-v1:'+request_id
            or contract.get('request_id') != request_id or contract.get('kind') != KIND
            or proof.get('schema') != 'jotasks-codex-v1' or proof.get('phase') != phase
            or proof.get('reason') != 'APPSERVER_RESULT_REQUIRES_VALIDATION'
            or proof.get('hardware_action') != 'NONE'
            or proof.get('task_id') != request_id
            or proof.get('parent_sha') != contract.get('parent_sha')
            or proof.get('functional_tests') != 'FAILED'
            or proof.get('functional_reason') != 'FUNCTIONAL_TEST_REJECTED'
            or proof.get('delivery_status') != 'NOT_DELIVERED'
            or proof.get('syntax_checked') is not True):
        return None
    try:
        bound=request(request_id,contract.get('parent_sha'))
        if (proof.get('spec_sha256') != bound['spec_sha256']
                or proof.get('input_sha256') != hashlib.sha256(prompt(bound).encode()).hexdigest()):
            return None
        files=proof.get('files')
        if type(files) is not list or len(files)!=1 or type(files[0]) is not dict:
            return None
        item=files[0]
        if (set(item)!={'path','content','sha256'} or item['path']!=PATH
                or type(item['content']) is not str
                or not 1<=len(item['content'].encode('utf-8'))<=4096
                or item['sha256']!=hashlib.sha256(item['content'].encode('utf-8')).hexdigest()):
            return None
        receipt=proof.get('functional_receipt')
        if (type(receipt) is not dict or set(receipt)!={'schema','task_id','parent_sha',
                'verifier_sha256','source_sha256','functional_pass','error_class'}
                or receipt['schema']!='jotasks-functional-gate-v1'
                or receipt['task_id']!=request_id or receipt['parent_sha']!=bound['parent_sha']
                or receipt['source_sha256']!=item['sha256']
                or receipt['verifier_sha256']!=VERIFIER_SHA256
                or receipt['functional_pass'] is not False
                or receipt['error_class'] not in ('AssertionError','ValueError','TypeError')):
            return None
        draft=dict(schema='jotasks-correction-draft-v1',job_id=job_id,
            request_id=request_id,parent_sha=bound['parent_sha'],
            spec_sha256=bound['spec_sha256'],source_sha256=item['sha256'],
            verifier_sha256=VERIFIER_SHA256,allowed_files=[PATH],
            failure='FUNCTIONAL_TEST_REJECTED',error_class=receipt['error_class'],
            required_tests=['original_157_case_verifier','exact_head_ci'],
            decision='BLOCKED_OPERATOR_APPROVAL_REQUIRED',
            execution_authorized=False,retry_authorized=False,
            repair_iterations_authorized=0,hardware_action='NONE')
        draft['draft_sha256']=hashlib.sha256(_json(draft).encode()).hexdigest()
        return draft
    except (ValueError,TypeError,UnicodeError,RecursionError):
        return None

def correction_plan(draft):
    """Fixed manual candidate handoff, never an executable model request.

    Caller must independently check the registered draft and valid consent.
    No credentials, original source, raw errors or new permissions are exposed.
    """
    if (type(draft) is not dict or set(draft)!={'schema','job_id','request_id',
                'parent_sha','spec_sha256','source_sha256','verifier_sha256','allowed_files',
                'failure','error_class','required_tests','decision','execution_authorized',
                'retry_authorized','repair_iterations_authorized','hardware_action','draft_sha256'}
            or draft.get('decision')!='BLOCKED_OPERATOR_APPROVAL_REQUIRED'
            or draft.get('failure')!='FUNCTIONAL_TEST_REJECTED'
            or draft.get('error_class') not in ('AssertionError','ValueError','TypeError')
            or draft.get('required_tests')!=['original_157_case_verifier','exact_head_ci']
            or draft.get('schema')!='jotasks-correction-draft-v1'
            or draft.get('allowed_files')!=[PATH]
            or draft.get('verifier_sha256')!=VERIFIER_SHA256
            or draft.get('execution_authorized') is not False
            or draft.get('retry_authorized') is not False
            or type(draft.get('repair_iterations_authorized')) is not int
            or draft.get('repair_iterations_authorized')!=0
            or draft.get('hardware_action')!='NONE'
            or type(draft.get('draft_sha256')) is not str
            or not re.fullmatch('[a-f0-9]{64}',draft['draft_sha256'])
            or type(draft.get('source_sha256')) is not str
            or not re.fullmatch('[a-f0-9]{64}',draft['source_sha256'])
            or type(draft.get('job_id')) is not int or draft['job_id']<1):
        raise ValueError('CORRECTION_PLAN_DRAFT_INVALID')
    if hashlib.sha256(_json({k:v for k,v in draft.items() if k!='draft_sha256'}).encode()).hexdigest()!=draft['draft_sha256']:
        raise ValueError('CORRECTION_PLAN_DRAFT_INVALID')
    original=request(draft['request_id'],draft['parent_sha'])
    if original['spec_sha256']!=draft['spec_sha256']:
        raise ValueError('CORRECTION_PLAN_DRAFT_INVALID')
    child=hashlib.sha256(('jotasks-correction-manual-v1:'+draft['draft_sha256']).encode()).hexdigest()[:32]
    if child==draft['request_id']:
        raise ValueError('CORRECTION_PLAN_ID_CONFLICT')
    plan=dict(schema='jotasks-correction-plan-v1',job_id=draft['job_id'],
        original_request_id=draft['request_id'],candidate_request_id=child,
        draft_sha256=draft['draft_sha256'],parent_sha=draft['parent_sha'],
        rejected_source_sha256=draft['source_sha256'],spec_sha256=original['spec_sha256'],
        specification=SPECIFICATION,allowed_files=[PATH],verifier_sha256=VERIFIER_SHA256,
        required_tests=['original_157_case_verifier','exact_head_ci'],
        manual_candidate_slots=1,execution_attempts_authorized=0,
        provider_dispatch='NONE',hardware_action='NONE')
    plan['plan_sha256']=hashlib.sha256(_json(plan).encode()).hexdigest()
    return plan


def correction_candidate(raw, draft):
    """Compile and bind a manual submission only; no source execution."""
    plan=correction_plan(draft)
    try:
        if type(raw) is not str or len(raw.encode('utf-8'))>8192:
            raise ValueError('CORRECTION_RESPONSE_LIMIT')
        reply=json.loads(raw,object_pairs_hook=_unique,parse_constant=_invalid_constant)
        if (type(reply) is not dict or set(reply)!={'plan_sha256','task_id','parent_sha',
                'spec_sha256','path','content'} or reply['plan_sha256']!=plan['plan_sha256']):
            raise ValueError('CORRECTION_RESPONSE_BINDING')
        parsed=candidate(_json({k:v for k,v in reply.items() if k!='plan_sha256'}),
            request(plan['candidate_request_id'],plan['parent_sha']))
        if parsed['files'][0]['sha256']==plan['rejected_source_sha256']:
            raise ValueError('CORRECTION_SOURCE_UNCHANGED')
        return dict(schema='jotasks-manual-correction-candidate-v1',
            job_id=plan['job_id'],draft_sha256=plan['draft_sha256'],
            plan_sha256=plan['plan_sha256'],candidate_request_id=plan['candidate_request_id'],
            parent_sha=plan['parent_sha'],candidate=parsed,
            submission_sha256=hashlib.sha256(raw.encode()).hexdigest(),
            decision='STORED_PENDING_SEPARATE_VALIDATION',
            execution_authorized=False,provider_dispatch='NONE',hardware_action='NONE')
    except (TypeError,UnicodeError,RecursionError):
        raise ValueError('CORRECTION_RESPONSE_INVALID') from None
