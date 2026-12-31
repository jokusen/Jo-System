"""Schema-specific checks for sealed feedback-task failures. No execution path."""
import re
import ai_software as ai
from ops.local_ai import feedback as f

EXTRA_BINDING = {'contract_sha256', 'feedback_sha256', 'input_sha256', 'grammar_sha256'}
EVIDENCE_PATHS = (*f.EVIDENCE_PATHS, 'evaluation/functional-claim.json',
                  'evaluation/functional-limits.json')
FINDINGS = {
    'ADJACENCY_NOT_MERGED': f.FINDINGS['adjacent_closed_integer_intervals_not_merged'],
    'BOOLEAN_ENDPOINT_ACCEPTED': f.FINDINGS['booleans_accepted'],
    'OUTER_TYPE_AND_EXCEPTION_CONTRACT':
        ('OUTER_INPUT', 'Require an outer list; reject every other input with ValueError.'),
}
SEAL_SHA256 = 'ac566ccc902513e65227558bee3e10f634572741b2432d12e9a8ac6030ba70f5'
REVIEW_DIRECTORY = '/home/jo-operator/jotasks-feedback-liveprep-20261026'


def archive_receipt(root, *, expected_head):
    """Authenticate the entire fixed seal; file paths never become commands."""
    from pathlib import Path
    import subprocess
    from ops.local_ai import validate as v
    try:
        root = Path(root)
        raw = v._feedback_read(root, 'evidence-seal.json', 65536)
        if f.digest(raw) != SEAL_SHA256:
            raise ValueError('seal')
        seal = f.strict_json(raw)
        f._match(seal, dict(schema='jotasks-feedback-task-evidence-seal-v1', status='REJECT'))
        if len(seal['files']) != 26 or len(seal['external_files']) != 5:
            raise ValueError('seal count')
        evidence = {}
        pins = {}
        for path, pin in seal['files'].items():
            data = v._feedback_read(root, path, 1048576)
            if f.digest(data) != pin:
                raise ValueError('changed evidence')
            if path in EVIDENCE_PATHS:
                evidence[path], pins[path] = data, pin
        names = {'execution.log', 'host-after.json', 'host-before.json',
                 'independent-readiness.json', 'independent-result-review.json'}
        if set(seal['external_files']) != {REVIEW_DIRECTORY + '/' + n for n in names}:
            raise ValueError('external path')
        for name in names:
            pin = seal['external_files'][REVIEW_DIRECTORY + '/' + name]
            data = v._feedback_read(Path(REVIEW_DIRECTORY), name, 1048576)
            if f.digest(data) != pin:
                raise ValueError('changed external evidence')
            if name == 'independent-result-review.json':
                evidence[name], pins[name] = data, pin
        binding = retained_binding()
        return f.build_feedback_task_failure(evidence, trusted_hashes=pins, binding=binding,
                                             current_head=v._feedback_head(expected_head), expected_head=expected_head)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError,
            UnicodeError, RecursionError, AttributeError):
        raise ValueError('FEEDBACK_EVIDENCE_REJECTED') from None


def retained_binding():
    """Independently fixed historical identity, never derived from a receipt."""
    return dict(task_id='a0c03451687b6949f2cf94a208552f26',
        parent_sha='d71e825f868e7e878ef3b00307ede5cd6ce2baaf',
        execution_release='f605f588020a841de36f04568439d9730f79001c',
        transaction_id='feedback-task-a0c03451687b6949f2cf94a208552f26',
        source_sha256='7876f6d6c63f86526f70d6bb0ea3f8bb8e346515c2f0db5d462459bf0ffa17f7',
        verifier_sha256='7b5d2d35897083ab2aeeead09f0ed692074b12631ca91714144ef62039efb991',
        spec_sha256='7236fe946997958a072d3173db0fd12afcb0991d2346c1fec1090ace798d637a',
        contract_sha256='0d6448d9f5812363344dcb3b62bf9b52a60df6b0ce791616750f2805884f5639',
        feedback_sha256='1783851ac1b85097f4f2a7d960bb781e99ffdb7c7ee440febb3d8363d05232f2',
        input_sha256='31e95a417eab81d47c8968b4249010e9710f401c7725b1117bf477c71ce70fed',
        grammar_sha256='f26f868d114ca8ed5503197a627f320ee053dd99c997f04cfabe0351a2a8f372',
        engine_sha256='ed14e5c972aeeffa30ba4c08dd18a87c323a65353904238883f2762770da17c6',
        model_sha256='509287f78cb4d4cf6b3843734733b914b2c158e43e22a7f4bf5e963800894d3c')


def build(evidence, pins, binding, current_head, expected_head):
    if (type(evidence) is not dict or type(pins) is not dict or type(binding) is not dict
            or set(evidence) != set(EVIDENCE_PATHS) or set(pins) != set(EVIDENCE_PATHS)
            or set(binding) != f.BINDING_FIELDS | EXTRA_BINDING):
        raise ValueError('contract')
    for key, value in binding.items():
        size = 32 if key == 'task_id' else 40 if key in ('parent_sha', 'execution_release') else 64
        pattern = r'[a-zA-Z0-9_-]{1,128}' if key == 'transaction_id' else '[0-9a-f]{%d}' % size
        if type(value) is not str or re.fullmatch(pattern, value) is None:
            raise ValueError('binding')
    if (type(current_head) is not str or re.fullmatch('[0-9a-f]{40}', current_head) is None
            or type(expected_head) is not str or current_head != expected_head):
        raise ValueError('stale producer')
    for path in EVIDENCE_PATHS:
        raw = evidence[path]
        if (type(raw) is not bytes or not 1 <= len(raw) <= 65536
                or type(pins[path]) is not str or re.fullmatch('[0-9a-f]{64}', pins[path]) is None
                or f.digest(raw) != pins[path]):
            raise ValueError('unauthenticated evidence')
    data = {p: f.strict_json(raw) for p, raw in evidence.items() if p.endswith('.json')}
    # Contradictory copies are rejected even when the field is optional there.
    def copies(value):
        if type(value) is dict:
            f._match(value, {k: v for k, v in binding.items() if k in value})
            for key in ('execution_authorized', 'retry_authorized', 'retry_allowed', 'reset_allowed'):
                if key in value:
                    f._match(value, {key: False})
            for child in value.values():
                copies(child)
        elif type(value) is list:
            for child in value:
                copies(child)
    for document in data.values():
        copies(document)
    def bound(document, keys):
        f._match(document, {k: binding[k] for k in keys})
    common = set(binding) - {'source_sha256'}
    claim = data['evaluation/claim.json']
    bound(claim, common)
    f._match(claim, dict(schema='jotasks-feedback-task-live-claim-v1', model_calls=1,
                        launch_attempts=1, retry=False))
    request = ai.request(binding['task_id'], binding['parent_sha'], evaluation_profile='local-qwen7b-v1')
    if (ai._json(request) != ai._json(data['evaluation/request.json'])
            or f.digest(ai.SPECIFICATION.encode()) != binding['spec_sha256']
            or f.digest(evidence['evaluation/intervals.py']) != binding['source_sha256']):
        raise ValueError('spec or source')
    result = data['evaluation/result.json']
    bound(result, set(binding) - {'verifier_sha256'})
    f._match(result, dict(schema='jotasks-feedback-task-result-v1', actual_model_invocation_verified=True,
                         model_response_complete=True, model_calls_started=1, launch_attempts=1,
                         production_installed=False, ai_e2e_verified=False,
                         functional_test='PENDING_BOUND_SANDBOX_ONCE'))
    f._match(result['capture'], dict(reason='COMPLETED', returncode=0))
    capture = data['evaluation/functional-capture.json']
    f._match(capture, dict(reason='COMPLETED', returncode=1))
    from ops.local_ai.validate import functional_receipt
    receipt = functional_receipt(evidence['evaluation/functional-stdout.txt'], capture, claim,
                                 binding['source_sha256'])
    receipt.update({k: binding[k] for k in EXTRA_BINDING | {'spec_sha256', 'execution_release',
                                                         'engine_sha256', 'model_sha256'}})
    if (ai._json(receipt) != ai._json(data['evaluation/functional-result.json'])
            or receipt.get('error_class') != 'AssertionError' or receipt['functional_pass'] is not False):
        raise ValueError('negative original receipt')
    fc = data['evaluation/functional-claim.json']
    bound(fc, set(binding) - {'transaction_id', 'execution_release', 'engine_sha256', 'model_sha256'})
    f._match(fc, dict(attempts=1))
    if data['evaluation/functional-limits.json'] != dict(MemoryMax='268435456', MemorySwapMax='0',
                                                       TasksMax='16', NoNewPrivileges='yes'):
        raise ValueError('functional limits')
    review = data['independent-result-review.json']
    acceptance = data['evaluation/acceptance.json']
    nested = {k: v for k, v in binding.items() if k not in ('transaction_id', 'verifier_sha256')}
    if ai._json(review['binding']) != ai._json(nested) or ai._json(acceptance['binding']) != ai._json(nested):
        raise ValueError('nested binding')
    f._match(review, dict(schema='independent-feedback-live-result-review-v1', status='REJECT'))
    f._match(review['observed'], dict(model_calls_started=1, native_exit=0, functional_attempts=1,
                                     functional_exit=1, functional_pass=False, functional_error_class='AssertionError'))
    if review['observed']['native_raw_stdout_sha256'] != result['raw_stdout_sha256']:
        raise ValueError('review native stdout')
    for document in (review['observed'], result, review):
        for key, expected in dict(case_id=None, runtime_cause='UNDETERMINED',
                                  cases_passed=None, passed_case_count=None,
                                  retry_authorized=False, execution_authorized=False).items():
            if key in document:
                f._match(document, {key: expected})
    if review['observed']['functional_stdout_sha256'] != pins['evaluation/functional-stdout.txt']:
        raise ValueError('review stdout')
    for key in ['all_receipt_bindings_and_raw_hashes_match', 'source_exactly_matches_decoded_model_response',
                'original_46_evidence_hashes_unchanged', 'execution_manifest_unchanged',
                'single_claim_and_launch_evidence_consistent']:
        f._match(review['checks'], {key: True})
    for path in EVIDENCE_PATHS:
        if path in ('evaluation/acceptance.json', 'independent-result-review.json'):
            continue
        if review['artifact_sha256'].get(path.removeprefix('evaluation/')) != pins[path]:
            raise ValueError('review artifact')
    f._match(review['artifact_sha256'], {
        'prompt.txt': binding['input_sha256'], 'contract.json': binding['contract_sha256'],
        'feedback.json': binding['feedback_sha256'], 'response.gbnf': binding['grammar_sha256'],
        'stdout.txt': result['raw_stdout_sha256']})
    f._match(acceptance, dict(schema='jotasks-feedback-task-acceptance-v1', status='REJECT',
                             slot_permanently_consumed=True, retry_allowed=False, reset_allowed=False,
                             production_installed=False, ai_e2e_verified=False,
                             review_sha256=pins['independent-result-review.json'],
                             result_sha256=pins['evaluation/result.json'],
                             functional_receipt_sha256=pins['evaluation/functional-result.json']))
    f._match(acceptance['native'], dict(exit_code=0, complete=True, model_calls=1))
    expected_functional = dict(attempts=1, case_id=None, error_class='AssertionError', exit_code=1,
                               functional_pass=False, passed_case_count=None, runtime_cause='UNDETERMINED')
    if ai._json(acceptance['functional']) != ai._json(expected_functional):
        raise ValueError('unproven runtime detail')
    findings = review['findings']
    if (type(findings) is not list or not 1 <= len(findings) <= len(FINDINGS)
            or ai._json(findings) != ai._json(acceptance['static_findings'])):
        raise ValueError('findings')
    names = []
    for finding in findings:
        f._match(finding, dict(basis='STATIC_REASONING_ONLY'))
        name = finding.get('class')
        if type(name) is not str or name not in FINDINGS or name in names:
            raise ValueError('finding class')
        names.append(name)
    observations = [dict(phase='FUNCTIONAL', status='FAILED', error_class='AssertionError',
                         basis='ORIGINAL_VERIFIER_RECEIPT', exit_code=1, case_id=None,
                         runtime_cause='UNDETERMINED', cases_passed=None)]
    observations.extend(dict(phase='REVIEW', status='REJECT', error_class=FINDINGS[n][0],
                             basis='INDEPENDENT_STATIC_REVIEW', case_id=None,
                             requirement=FINDINGS[n][1]) for n in FINDINGS if n in names)
    return dict(schema='jotasks-failure-feedback-v1', evidence_profile='feedback-task-v1',
                status='FEEDBACK_READY_REJECTED_CANDIDATE', producer_head=current_head,
                binding=binding.copy(), evidence_sha256=pins.copy(), observations=observations,
                required_cases=157, next_use='INPUT_ONLY_FOR_SEPARATELY_AUTHORIZED_FUTURE_SINGLE_MODEL_TASK',
                execution_authorized=False, retry_authorized=False, slot_status='CONSUMED_UNCHANGED',
                source_modified=False, model_success=False, ai_e2e_verified=False)
