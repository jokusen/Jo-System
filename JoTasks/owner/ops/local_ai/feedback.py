"""Offline negative feedback from authenticated receipts, never a retry authority.

The owner supplies trusted_hashes and binding from an independently trusted record,
NOT from the evidence being assessed. Hash equality alone is not authentication.
This v1 accepts a completed native response followed by a failed original verifier
and an independent static REJECT. Earlier transport/parser/AST failures cannot be
promoted into functional findings. No candidate parsing, compilation or execution.
"""
import hashlib
import json
import re
import ai_software as ai

EVIDENCE_PATHS = (
    'evaluation/claim.json', 'evaluation/request.json', 'evaluation/result.json',
    'evaluation/intervals.py', 'evaluation/functional-capture.json',
    'evaluation/functional-stdout.txt', 'evaluation/functional-result.json',
    'evaluation/acceptance.json', 'independent-result-review.json',
)
FINDINGS = {
    'adjacent_closed_integer_intervals_not_merged':
        ('ADJACENCY', 'Merge adjacent closed integer intervals as required by the original specification.'),
    'booleans_accepted':
        ('BOOLEAN_ENDPOINT', 'Reject boolean endpoints with ValueError.'),
    'reversed_endpoints_not_rejected':
        ('ENDPOINT_ORDER', 'Require start <= end; reject reversed endpoints with ValueError.'),
    'out_of_range_endpoints_not_rejected':
        ('COORDINATE_RANGE', 'Require endpoints within -1000000..1000000; otherwise raise ValueError.'),
}
BINDING_FIELDS = {'task_id', 'parent_sha', 'execution_release', 'transaction_id',
                  'spec_sha256', 'source_sha256', 'verifier_sha256',
                  'engine_sha256', 'model_sha256'}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def strict_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate')
            result[key] = value
        return result
    def nonfinite(value):
        raise ValueError('nonfinite')
    if type(raw) is not bytes or not 1 <= len(raw) <= 65536:
        raise ValueError('size')
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique, parse_constant=nonfinite)
    if type(value) is not dict:
        raise ValueError('object required')
    return value


def _match(value, expected):
    if type(value) is not dict or any(
            key not in value or type(value[key]) is not type(item) or value[key] != item
            for key, item in expected.items()):
        raise ValueError('mismatch')


def build_failure_feedback(evidence, *, trusted_hashes, binding, current_head, expected_head):
    """Return bounded enums/guidance, or one non-disclosing ValueError.

    expected_head must come from a fresh remote check by the owner, current_head
    from its source checkout. Historical execution_release is a separate identity;
    accepting historical evidence never authorizes reusing its consumed slot.
    """
    try:
        return _build(evidence, trusted_hashes, binding, current_head, expected_head)
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
        raise ValueError('FEEDBACK_EVIDENCE_REJECTED') from None


def build_feedback_task_failure(evidence, *, trusted_hashes, binding, current_head, expected_head):
    """Read-only sibling profile for the separately sealed feedback-task receipts."""
    from ops.local_ai.feedback_task import build
    try:
        return build(evidence, trusted_hashes, binding, current_head, expected_head)
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError, AttributeError):
        raise ValueError('FEEDBACK_EVIDENCE_REJECTED') from None


def _build(evidence, pins, binding, current_head, expected_head):
    if (type(evidence) is not dict or type(pins) is not dict or type(binding) is not dict
            or set(binding) != BINDING_FIELDS or set(evidence) != set(EVIDENCE_PATHS)
            or set(pins) != set(EVIDENCE_PATHS)):
        raise ValueError('contract')
    for key, value in binding.items():
        size = 32 if key == 'task_id' else 40 if key in ('parent_sha', 'execution_release') else 64
        pattern = r'[a-zA-Z0-9_-]{1,128}' if key == 'transaction_id' else '[0-9a-f]{%d}' % size
        if type(value) is not str or re.fullmatch(pattern, value) is None:
            raise ValueError('binding')
    if (type(current_head) is not str or type(expected_head) is not str
            or re.fullmatch('[0-9a-f]{40}', current_head) is None or current_head != expected_head):
        raise ValueError('stale producer')
    for path in EVIDENCE_PATHS:
        raw = evidence[path]
        if (type(raw) is not bytes or not 1 <= len(raw) <= 65536
                or type(pins[path]) is not str or re.fullmatch('[0-9a-f]{64}', pins[path]) is None
                or digest(raw) != pins[path]):
            raise ValueError('unauthenticated evidence')
    data = {path: strict_json(raw) for path, raw in evidence.items() if path.endswith('.json')}
    claim = data['evaluation/claim.json']
    result = data['evaluation/result.json']
    receipt = data['evaluation/functional-result.json']
    acceptance = data['evaluation/acceptance.json']
    review = data['independent-result-review.json']
    # Check every binding field present, including unexpected contradictory copies.
    for document in data.values():
        _match(document, {k: binding[k] for k in binding if k in document})
    def bound(document, keys):
        _match(document, {k: binding[k] for k in keys.split()})
    bound(claim, 'task_id parent_sha transaction_id execution_release engine_sha256 model_sha256 verifier_sha256')
    _match(claim, dict(schema='jotasks-bound-response-live-claim-v1', model_calls=1, launch_attempts=1, retry=False))
    request = data['evaluation/request.json']
    expected_request = ai.request(binding['task_id'], binding['parent_sha'], evaluation_profile='local-qwen7b-v1')
    if ai._json(request) != ai._json(expected_request) or digest(ai.SPECIFICATION.encode()) != binding['spec_sha256']:
        raise ValueError('original specification required')
    if digest(evidence['evaluation/intervals.py']) != binding['source_sha256']:
        raise ValueError('candidate changed')
    bound(result, 'task_id parent_sha transaction_id execution_release engine_sha256 model_sha256 source_sha256')
    _match(result, dict(schema='jotasks-bound-response-result-v1', actual_model_invocation_verified=True,
                       model_response_complete=True, model_calls_started=1, launch_attempts=1,
                       production_installed=False, ai_e2e_verified=False,
                       functional_test='PENDING_BOUND_SANDBOX_ONCE'))
    _match(result['capture'], dict(reason='COMPLETED', returncode=0))
    capture = data['evaluation/functional-capture.json']
    if type(capture.get('returncode')) is not int or capture['returncode'] != 1:
        raise ValueError('negative capture required')
    from ops.local_ai.validate import functional_receipt
    reconstructed = functional_receipt(evidence['evaluation/functional-stdout.txt'], capture, claim, binding['source_sha256'])
    if ai._json(receipt) != ai._json(reconstructed) or receipt.get('error_class') != 'AssertionError' or receipt.get('functional_pass') is not False:
        raise ValueError('original negative receipt required')
    bound(acceptance, 'task_id parent_sha execution_release source_sha256')
    _match(acceptance, dict(schema='jotasks-bound-response-acceptance-v1', decision='REJECT', actual_model_calls=1,
                           actual_model_invocation_verified=True, complete_bound_response=True, model_exit_code=0,
                           functional_attempts=1, functional_pass=False, functional_error_class='AssertionError',
                           all_157_cases_passed=False, static_review='REJECT', ai_e2e_verified=False,
                           model_task_success=False, production_installed=False, retries=0))
    bound(review, 'execution_release')
    _match(review, dict(schema='jotasks-independent-bound-response-result-review-v1',
                       review_mode='STATIC_ONLY_NO_GENERATED_SOURCE_EXECUTION', model_calls_by_reviewer=0,
                       generated_source_executions_by_reviewer=0, source_repaired=False,
                       judgment='REJECT_FUNCTIONAL_ASSERTION_ERROR', ai_e2e_verified=False, retry_authorized=False))
    _match(review['model_result'], dict(one_actual_call_verified=True, exit=0,
                                      response_complete_and_bound=True, source_sha256=binding['source_sha256']))
    _match(review['receipt_sha256'], {'intervals.py': binding['source_sha256'],
                                    'functional-result.json': pins['evaluation/functional-result.json']})
    for name, pin in review['receipt_sha256'].items():
        path = 'evaluation/' + name
        if path in pins and pin != pins[path]:
            raise ValueError('review references different evidence')
    if ai._json(review['functional_result']) != ai._json(receipt):
        raise ValueError('contradictory review')
    findings = review['static_findings']
    if type(findings) is not list or not 1 <= len(findings) <= len(FINDINGS):
        raise ValueError('review findings required')
    names = []
    for finding in findings:
        if type(finding) is not dict or type(finding.get('defect')) is not str or finding['defect'] not in FINDINGS:
            raise ValueError('unknown finding')
        names.append(finding['defect'])
    if len(set(names)) != len(names):
        raise ValueError('duplicate finding')
    observations = [dict(phase='FUNCTIONAL', status='FAILED', error_class='AssertionError',
                         basis='ORIGINAL_VERIFIER_RECEIPT', exit_code=capture['returncode'],
                         case_id=None, runtime_cause='UNDETERMINED', cases_passed=None)]
    observations.extend(dict(phase='REVIEW', status='REJECT', error_class=FINDINGS[name][0],
                             basis='INDEPENDENT_STATIC_REVIEW', case_id=None,
                             requirement=FINDINGS[name][1]) for name in FINDINGS if name in names)
    return dict(schema='jotasks-failure-feedback-v1', status='FEEDBACK_READY_REJECTED_CANDIDATE',
                producer_head=current_head, binding=binding.copy(), evidence_sha256=pins.copy(),
                observations=observations, required_cases=157,
                next_use='INPUT_ONLY_FOR_SEPARATELY_AUTHORIZED_FUTURE_SINGLE_MODEL_TASK',
                execution_authorized=False, retry_authorized=False, slot_status='CONSUMED_UNCHANGED',
                source_modified=False, model_success=False, ai_e2e_verified=False)
