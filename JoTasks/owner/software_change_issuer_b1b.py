"""JoControl B1b-1: offline-only, explicitly gated receipt issuer.

Not a web endpoint or production feature. Only a trusted local authenticated
adapter may pass session/CSRF observations, reauthentication callback, GitHub
head, current host time and protected host key. NEVER return receipts to a
browser/GitHub issue, and NEVER execute or consume a receipt from this module.
"""
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass

from software_change_contract import ContractRejected, validate_proposal
from software_change_approval_b1 import (
    ACTION, SCHEMA, SIGNED_FIELDS, ApprovalRejected, verify_approval_receipt,
)

OPERATOR_ID = 'jo-operator-local-operator'
DEFAULT_TTL = 300
MAX_TTL = 600


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _TrustedPreviewState:
    """Opaque in-process state; retain on the server, never accept from JSON."""

    session: object
    proposal_sha256: str


class IssuerRejected(ValueError):
    """Safe reason code: never include credentials, proposals or key values."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _deny(code):
    raise IssuerRejected(code)


def _plan(proposal, expected_base_sha):
    try:
        return validate_proposal(proposal, expected_base_sha=expected_base_sha)
    except (ContractRejected, TypeError, ValueError, OverflowError):
        _deny('PROPOSAL_INVALID')


def prepare_approval_preview(proposal, *, expected_base_sha, trusted_session=None):
    """Return inert information that local UI must show before reauthentication.

    Not permission evidence. The server MUST fetch the exact trusted GitHub head
    independently of all request/issue content and MUST show the entire scope.
    Keep trusted_preview_state server-side; only the other fields are display.
    trusted_session must be the server-owned object for this active session.
    """
    if type(trusted_session) is not object:
        _deny('PREVIEW_SESSION_REQUIRED')
    plan = _plan(proposal, expected_base_sha)
    return {
        'trusted_preview_state': _TrustedPreviewState(
            trusted_session, plan['proposal_sha256']),
        'issue_id': plan['source_issue_id'],
        'repository': plan['repository'],
        'base_sha': plan['expected_base_sha'],
        'proposal_sha256': plan['proposal_sha256'],
        'intent': plan['intent'],
        'paths': plan['paths'],
        'test_profile': plan['test_profile'],
        'confirmation': 'FREIGABE #%d %s' % (
            plan['source_issue_id'], plan['proposal_sha256'][:12]),
        'decision': 'PREVIEW_ONLY_NO_APPROVAL',
        'hardware_action': 'NONE',
        'code_execution': 'NONE',
    }


def _check_context(*, trusted_now, trusted_operator_id, trusted_key,
                   session_authenticated, csrf_origin_verified, ttl_seconds):
    # All of these are trusted server observations, not fields in a JSON body.
    if type(session_authenticated) is not bool or session_authenticated is not True:
        _deny('SESSION_REQUIRED')
    if type(csrf_origin_verified) is not bool or csrf_origin_verified is not True:
        _deny('CSRF_ORIGIN_REQUIRED')
    if (type(trusted_operator_id) is not str or trusted_operator_id != OPERATOR_ID
            or type(trusted_now) is not int or trusted_now <= 0
            or type(trusted_key) is not bytes or len(trusted_key) < 32):
        _deny('TRUST_CONTEXT_INVALID')
    if (type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_TTL
            or trusted_now + ttl_seconds > 253402300799):
        _deny('TTL_INVALID')


def _check_preview(proposal, *, expected_base_sha, confirmation, trusted_session,
                   trusted_preview_state):
    plan = _plan(proposal, expected_base_sha)
    if type(trusted_preview_state) is not _TrustedPreviewState:
        _deny('PREVIEW_STATE_REQUIRED')
    if (type(trusted_session) is not object
            or trusted_preview_state.session is not trusted_session):
        _deny('PREVIEW_SESSION_MISMATCH')
    digest = trusted_preview_state.proposal_sha256
    if (type(digest) is not str or len(digest) != 64
            or any(c not in '0123456789abcdef' for c in digest)):
        _deny('PREVIEW_STATE_INVALID')
    if not hmac.compare_digest(digest, plan['proposal_sha256']):
        _deny('PREVIEW_PROPOSAL_MISMATCH')
    expected_confirmation = 'FREIGABE #%d %s' % (
        plan['source_issue_id'], plan['proposal_sha256'][:12])
    if (type(confirmation) is not str
            or not hmac.compare_digest(confirmation, expected_confirmation)):
        _deny('CONFIRMATION_REQUIRED')
    return plan


def _check_password(password, password_verifier):
    if not callable(password_verifier):
        _deny('TRUST_CONTEXT_INVALID')
    if type(password) is not str or not 12 <= len(password) <= 256:
        _deny('REAUTH_FAILED')
    try:
        verified = password_verifier(password)
    except Exception:
        _deny('REAUTH_FAILED')
    if verified is not True:
        _deny('REAUTH_FAILED')


def _make_receipt(proposal, plan, *, expected_base_sha, trusted_now,
                  trusted_operator_id, trusted_key, ttl_seconds):
    receipt = {
        'schema': SCHEMA,
        'approval_id': secrets.token_hex(16),
        'operator_id': OPERATOR_ID,
        'proposal_sha256': plan['proposal_sha256'],
        'repository': plan['repository'],
        'base_sha': plan['expected_base_sha'],
        'issued_at': trusted_now,
        'expires_at': trusted_now + ttl_seconds,
        'action': ACTION,
    }
    signed = json.dumps({key: receipt[key] for key in SIGNED_FIELDS},
                        sort_keys=True, ensure_ascii=True,
                        separators=(',', ':'), allow_nan=False).encode('ascii')
    receipt['mac_sha256'] = hmac.new(trusted_key, signed, hashlib.sha256).hexdigest()
    # Verifier compatibility check is intentionally blocking, never an execute token.
    try:
        checked = verify_approval_receipt(
            proposal, receipt, expected_base_sha=expected_base_sha,
            trusted_operator_id=trusted_operator_id,
            trusted_now=trusted_now, trusted_key=trusted_key)
    except (ApprovalRejected, TypeError, ValueError):
        _deny('VERIFIER_REJECTED')
    if checked['decision'] != 'BLOCKED_PENDING_TRUSTED_ATOMIC_CONSUMPTION':
        _deny('VERIFIER_REJECTED')
    return {
        # Private host-to-host handoff ONLY; do not serialize this to client UI.
        'private_receipt': receipt,
        'audit': {
            'approval_id_fingerprint': checked['approval_id_fingerprint'],
            'proposal_sha256': plan['proposal_sha256'],
            'expected_base_sha': plan['expected_base_sha'],
            'decision': 'ISSUED_BUT_NOT_CONSUMED',
            'allowed_next_state': 'waiting_for_trusted_atomic_consumption',
            'code_execution': 'NONE',
            'production_deployment': 'NONE',
            'hardware_action': 'NONE',
        },
    }


def issue_local_receipt(proposal, *, expected_base_sha, trusted_now,
                        trusted_operator_id, trusted_key, session_authenticated,
                        csrf_origin_verified, password, password_verifier,
                        confirmation, trusted_session=None,
                        trusted_preview_state=None, ttl_seconds=DEFAULT_TTL):
    """Existing individually reauthenticated, non-executable scope receipt."""
    _check_context(trusted_now=trusted_now, trusted_operator_id=trusted_operator_id,
        trusted_key=trusted_key, session_authenticated=session_authenticated,
        csrf_origin_verified=csrf_origin_verified, ttl_seconds=ttl_seconds)
    if not callable(password_verifier):
        _deny('TRUST_CONTEXT_INVALID')
    plan = _check_preview(proposal, expected_base_sha=expected_base_sha,
        confirmation=confirmation, trusted_session=trusted_session,
        trusted_preview_state=trusted_preview_state)
    _check_password(password, password_verifier)
    return _make_receipt(proposal, plan, expected_base_sha=expected_base_sha,
        trusted_now=trusted_now, trusted_operator_id=trusted_operator_id,
        trusted_key=trusted_key, ttl_seconds=ttl_seconds)


def issue_batch_receipts(items, *, trusted_now, trusted_operator_id, trusted_key,
                         session_authenticated, csrf_origin_verified,
                         trusted_session, password, password_verifier,
                         recent_login_check=None, standing_permission_check=None,
                         ttl_seconds=DEFAULT_TTL):
    """Individually scoped receipts after ONE genuine authentication.

    Called only by the trusted local batch adapter after explicit plan consent.
    A recently password-authenticated session may replace a duplicate password
    entry. The callback is a trusted server observation, never form data.
    Older sessions still require real password reauthentication. Receipts
    remain non-executable and separately bound to their exact full scopes.
    """
    _check_context(trusted_now=trusted_now, trusted_operator_id=trusted_operator_id,
        trusted_key=trusted_key, session_authenticated=session_authenticated,
        csrf_origin_verified=csrf_origin_verified, ttl_seconds=ttl_seconds)
    if not callable(password_verifier):
        _deny('TRUST_CONTEXT_INVALID')
    from ops.runner.native_systemd import MAX_BATCH_TASKS
    if type(items) is not list or not 1<=len(items)<=MAX_BATCH_TASKS:
        _deny('BATCH_SCOPE_COUNT')
    checked = []
    for item in items:
        if type(item) is not dict or set(item) != {
            'proposal','expected_base_sha','confirmation','trusted_preview_state'}:
            _deny('BATCH_SCOPE_FORMAT')
        plan = _check_preview(item['proposal'],
            expected_base_sha=item['expected_base_sha'],
            confirmation=item['confirmation'], trusted_session=trusted_session,
            trusted_preview_state=item['trusted_preview_state'])
        checked.append((item,plan))
    if len({p['proposal_sha256'] for _,p in checked}) != len(checked):
        _deny('BATCH_SCOPE_DUPLICATE')
    # An explicitly supplied wrong password must never be ignored.
    if standing_permission_check is not None:
        # Distinct authorization source, checked by the owner in the same
        # transaction as consumption. Never masquerade as a password login.
        if password is not None or not callable(standing_permission_check):
            _deny('BATCH_PERMISSION_CONTEXT')
        try:
            permitted = standing_permission_check() is True
        except Exception:
            permitted = False
        if not permitted:
            _deny('BATCH_PERMISSION_DENIED')
    elif password is None:
        try:
            fresh = callable(recent_login_check) and recent_login_check() is True
        except Exception:
            fresh = False
        if not fresh:
            _deny('REAUTH_FAILED')
    else:
        _check_password(password, password_verifier)
    return [_make_receipt(item['proposal'],plan,
                expected_base_sha=item['expected_base_sha'], trusted_now=trusted_now,
                trusted_operator_id=trusted_operator_id, trusted_key=trusted_key,
                ttl_seconds=ttl_seconds) for item,plan in checked]
