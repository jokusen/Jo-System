"""Offline-only response metadata sanitizer, not an acceptance predicate.

Input is synthetic or already collected metadata. No network, file I/O,
credentials, request bodies, response bodies, execution or grant handling.
"""
from datetime import datetime, timezone
import re
from uuid import UUID

MAX_HEADERS = 64
MAX_VALUE = 256
KNOWN_MIME = frozenset({'text/event-stream','application/json','application/problem+json',
                        'text/plain','text/html','application/octet-stream'})
# Deliberately conservative; unfamiliar provider IDs are omitted, not logged raw.
REQUEST_ID = re.compile(r'req_[0-9a-f]{16,64}', re.ASCII)


def _selected(headers, name):
    if type(headers) not in (tuple, list) or len(headers) > MAX_HEADERS:
        return 'INVALID', None
    found = []
    for pair in headers:
        if type(pair) not in (tuple, list) or len(pair) != 2:
            return 'INVALID', None
        key, value = pair
        if type(key) is not str or len(key) > 128:
            return 'INVALID', None
        if key.lower() == name:
            found.append(value)
    if not found:
        return 'MISSING', None
    if len(found) != 1:
        return 'DUPLICATE', None
    value = found[0]
    if (type(value) is not str or len(value) > MAX_VALUE or
            any(not 32 <= ord(c) <= 126 for c in value)):
        return 'INVALID', None
    value = value.strip(' ')
    return ('PRESENT', value) if value else ('EMPTY', None)


def _mime(value):
    # Never retain arbitrary parameters or unknown MIME strings.
    parts = value.lower().split(';')
    media = parts[0].strip()
    if media not in KNOWN_MIME:
        return 'OTHER'
    if len(parts) == 1:
        return media
    if len(parts) == 2 and parts[1].strip() == 'charset=utf-8':
        return media + '; charset=utf-8'
    return media + '; PARAMETERS_OMITTED'


def summarize(*, observed_at, http_status, curl_content_type, headers,
              client_request_id=None):
    """Return bounded, sanitized metadata only; never authorize a response.

    ``headers`` contains name/value pairs, retaining duplicates. Caller must
    supply final-response metadata; this helper does not identify HTTP blocks.
    ``observed_at`` is a trusted local UTC timestamp. No raw fields are returned.
    """
    if type(observed_at) is not datetime or observed_at.tzinfo is None:
        raise ValueError('UTC_TIMESTAMP_REQUIRED')
    if observed_at.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError('UTC_TIMESTAMP_REQUIRED')
    if type(http_status) is not int or not (http_status == 0 or 100 <= http_status <= 599):
        http_status = None
    cstate, cvalue = _selected([('content-type', curl_content_type)], 'content-type')
    hstate, hvalue = _selected(headers, 'content-type')
    istate, ivalue = _selected(headers, 'x-request-id')
    if istate == 'PRESENT' and not REQUEST_ID.fullmatch(ivalue):
        istate, ivalue = 'INVALID', None
    client = None
    if type(client_request_id) is str and len(client_request_id) == 36:
        try:
            parsed = UUID(client_request_id)
            if parsed.version == 4 and str(parsed) == client_request_id:
                client = str(parsed)
        except ValueError:
            pass
    return {'timestamp_utc': observed_at.isoformat(timespec='milliseconds'),
            'http_status': http_status,
            'curl_content_type_state': cstate,
            'curl_content_type': _mime(cvalue) if cvalue is not None else None,
            'header_content_type_state': hstate,
            'header_content_type': _mime(hvalue) if hvalue is not None else None,
            'request_id_state': istate,
            'x_request_id': ivalue,
            'client_request_id': client}
