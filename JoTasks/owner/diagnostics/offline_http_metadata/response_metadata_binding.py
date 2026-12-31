"""Offline-only bridge for already collected HTTP metadata and a local job.

Does not collect headers, execute requests, mutate receipts or grant authority.
The existing transport acceptance must remain wholly independent of this view.
"""
from datetime import datetime
import re
if __package__:
    from .response_metadata import summarize, MAX_HEADERS, MAX_VALUE
else:
    from response_metadata import summarize, MAX_HEADERS, MAX_VALUE

MAX_BLOCKS = 8
MAX_TOTAL_CHARS = 32768
KEY = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}\Z", re.ASCII)
CURL_META = re.compile(rb"([1-5][0-9]{2})\t([^\r\n]{0,256})\n\Z")
ENDPOINT = 'https://api.openai.com/v1/responses'
# Scope is the single known test profile; arbitrary model text is not logged.
MODELS = frozenset({'gpt-6.2-sol'})


def _final_block(blocks, expected_status):
    """Strict adapter contract: ordered parsed response blocks, no body/trailers.

    Reject ambiguity instead of guessing which headers belong to the response.
    Caller must provide parsed blocks from the same existing transfer. This
    cannot itself prove the provenance of those blocks.
    """
    if blocks is None:
        return 'UNAVAILABLE', None
    if type(blocks) not in (tuple,list) or not 1 <= len(blocks) <= MAX_BLOCKS:
        return 'INVALID', None
    total = 0
    for i, block in enumerate(blocks):
        if type(block) is not dict or set(block) != {'status','headers'}:
            return 'INVALID', None
        status, headers = block['status'], block['headers']
        if type(status) is not int or not 100 <= status <= 599:
            return 'INVALID', None
        if type(headers) not in (tuple,list) or len(headers) > MAX_HEADERS:
            return 'INVALID', None
        # No proxy CONNECT, redirect chains or multiple terminal blocks allowed.
        if i < len(blocks)-1 and not (100 <= status < 200 and status != 101):
            return 'AMBIGUOUS', None
        for pair in headers:
            if type(pair) not in (tuple,list) or len(pair) != 2:
                return 'INVALID', None
            name, value = pair
            if type(name) is not str or not KEY.fullmatch(name):
                return 'INVALID', None
            if type(value) is not str or len(value) > MAX_VALUE:
                return 'INVALID', None
            if any(not 32 <= ord(ch) <= 126 for ch in value):
                return 'INVALID', None
            total += len(name) + len(value)
            if total > MAX_TOTAL_CHARS:
                return 'INVALID', None
    final = blocks[-1]
    if final['status'] < 200:
        return 'INCOMPLETE', None
    if expected_status is None or expected_status != final['status']:
        return 'STATUS_UNBOUND', None
    return 'MATCHED', final['headers']


def private_diagnostic(*, job_id, observed_at, model, endpoint, curl_metadata,
                       response_blocks=None, client_request_id=None):
    """Separate private diagnostic projection; never an acceptance decision.

    job_id, model, endpoint, timestamp and optional client ID are supplied
    by the local caller. The caller must bind them to the same job/transfer.
    No request ID is recovered from a historical missing capture.
    """
    if type(job_id) is not int or not 1 <= job_id <= 2**63-1:
        raise ValueError('INVALID_LOCAL_JOB')
    if type(model) is not str or model not in MODELS:
        raise ValueError('UNKNOWN_LOCAL_MODEL')
    if type(endpoint) is not str or endpoint != ENDPOINT:
        raise ValueError('UNKNOWN_LOCAL_ENDPOINT')
    if type(observed_at) is not datetime:
        raise ValueError('UTC_TIMESTAMP_REQUIRED')
    match = (CURL_META.fullmatch(curl_metadata)
             if type(curl_metadata) is bytes and len(curl_metadata)<=1024 else None)
    status = int(match[1]) if match else None
    try:
        curl_type = match[2].decode('ascii') if match else None
    except UnicodeError:
        curl_type = None
    binding, headers = _final_block(response_blocks,status)
    result = summarize(observed_at=observed_at,http_status=status,
        curl_content_type=curl_type,headers=headers if headers is not None else [],
        client_request_id=client_request_id)
    if binding != 'MATCHED':
        # Distinguish an unavailable capture from a genuinely missing header.
        result.update(header_content_type_state='UNVERIFIED',header_content_type=None,
                      request_id_state='UNVERIFIED',x_request_id=None)
    if match is None:
        result.update(curl_content_type_state='UNVERIFIED',curl_content_type=None)
    return {'schema':'jotasks-private-http-diagnostic-v1','job_id':job_id,
            'endpoint':ENDPOINT,'model':model,'response_block_binding':binding,**result}
