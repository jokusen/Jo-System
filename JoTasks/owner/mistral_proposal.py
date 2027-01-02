"""Bounded native Mistral Vibe proposal contract, not execution authority.

The pinned CLI was qualified using an included Free Vibe session with
pay-as-you-go disabled. Its JSON conversation export is not proof of account
entitlement, cost, model identity, sandboxing or quota exhaustion. The owner
must separately establish those facts before dispatching. Only the final
untrusted JSON proposal is returned; the conversation and reasoning are not.
"""
import json
import uuid

CLI_VERSION = '3.2.10'
MAX_PROMPT = 102400
MAX_CAPTURE = 1024 * 1024
MAX_REPLY = 65536
KEYRING_NOTICE = b'Reading API keys from the system keyring (set them as environment variables to skip this)\n'
COMMON = frozenset(('type', 'id', 'sessionId', 'turnId', 'inputEntryId',
                    'relatedEntryId', 'generationStatus', 'createdAt',
                    'updatedAt', 'outcome'))
MESSAGE = COMMON | {'role', 'source', 'content', 'userDisplayContent'}
REASONING = COMMON | {'summary', 'text'}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def identifier(value):
    return type(value) is str and 0 < len(value) <= 256


def unique(pairs):
    result = {}
    for key, value in pairs:
        need(key not in result, 'MISTRAL_DUPLICATE_KEY')
        result[key] = value
    return result


def invalid_number(_):
    raise ValueError('MISTRAL_JSON_FORMAT')


def decode(raw):
    try:
        return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_number)
    except (UnicodeError, RecursionError, TypeError, json.JSONDecodeError):
        raise ValueError('MISTRAL_JSON_FORMAT') from None


def argv(prompt, session_id):
    need(type(prompt) is str and 0 < len(prompt.encode('utf-8')) <= MAX_PROMPT
         and '\0' not in prompt, 'MISTRAL_PROMPT')
    try:
        valid = type(session_id) is str and str(uuid.UUID(session_id)) == session_id
    except (ValueError, AttributeError):
        valid = False
    need(valid, 'MISTRAL_SESSION_ID')
    # Fresh session; do not resume, trust folders, allow tools, select arbitrary
    # models or modify provider configuration or checkout state.
    return ('/payload/vibe', '--session-id', session_id, '--prompt', prompt,
            '--output', 'json', '--disabled-tools', '*', '--approval-policy',
            'ask', '--max-turns', '1')


def text_content(row, size):
    content = row.get('content')
    need(type(content) is list and len(content) == 1
         and type(content[0]) is dict and set(content[0]) == {'type', 'text'}
         and content[0]['type'] == 'text' and type(content[0]['text']) is str
         and 0 < len(content[0]['text'].encode('utf-8')) <= size
         and row.get('userDisplayContent') is None, 'MISTRAL_TEXT_CONTENT')
    return content[0]['text']


def parse(rc, stdout, stderr, prompt, session_id):
    argv(prompt, session_id)
    need(type(rc) is int and rc == 0 and type(stdout) is bytes
         and 0 < len(stdout) <= MAX_CAPTURE and type(stderr) is bytes
         and stderr in (b'', KEYRING_NOTICE), 'MISTRAL_TURN_UNCONFIRMED')
    rows = decode(stdout)
    need(type(rows) is list and len(rows) in (2, 3)
         and all(type(row) is dict for row in rows), 'MISTRAL_EVENT_FORMAT')
    expected = ('message', 'reasoning', 'message') if len(rows) == 3 else ('message', 'message')
    need(tuple(row.get('type') for row in rows) == expected, 'MISTRAL_EVENT_ORDER')
    user, final = rows[0], rows[-1]
    turn = user.get('turnId')
    ids = [row.get('id') for row in rows]
    need(identifier(turn) and all(identifier(entry) for entry in ids)
         and len(set(ids)) == len(ids), 'MISTRAL_ENTRY_BINDING')
    for index, row in enumerate(rows):
        need(set(row) == (REASONING if row['type'] == 'reasoning' else MESSAGE)
             and row.get('sessionId') == session_id and row.get('turnId') == turn
             and row.get('generationStatus') == 'completed'
             and row.get('relatedEntryId') is None
             and row.get('inputEntryId') == (None if index == 0 else ids[0])
             and row.get('outcome') == (None if index == 0 else {'type': 'committed'}),
             'MISTRAL_ENTRY_BINDING')
    need(user.get('role') == 'user' and user.get('source') == 'turn_start'
         and text_content(user, MAX_PROMPT) == prompt
         and final.get('role') == 'assistant' and final.get('source') == 'harness',
         'MISTRAL_REQUEST_BINDING')
    proposal = decode(text_content(final, MAX_REPLY))
    need(type(proposal) is dict, 'MISTRAL_RESPONSE_FORMAT')
    return proposal
