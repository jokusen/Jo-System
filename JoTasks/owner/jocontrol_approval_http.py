"""Session-scoped B1c UI gate for the existing JoTasks HTTPS owner.

No new login, listener, queue, database, provider or hardware authority.
A trusted OS-user-owned 32-byte key must be provisioned separately by the
operator; this module NEVER creates it and fails shut if absent/unsafe.
"""
from __future__ import annotations

import os
import hashlib
import hmac
import secrets
from pathlib import Path
import re
import stat
import threading
import time

from software_change_issuer_b1b import _TrustedPreviewState

KEY_BASENAME = "approval-b1c.key"
PREVIEW_SECONDS = 120
MAX_PREVIEWS = 32
REQUEST = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)

_LOCK = threading.RLock()
_PREVIEWS = {}
_CORRECTION_PREVIEWS = {}


class ApprovalUnavailable(ValueError):
    """Uninformative failure; no untrusted input or private material."""

    pass


def _deny(code):
    raise ApprovalUnavailable(code)


def read_key(config_dir: Path) -> bytes:
    """Read only an already-provisioned private key (never create/rotate).

    Open the parent directory and file with O_NOFOLLOW. Verify ownership,
    regular-file shape and file permissions via fstat on the actual fds.
    Use nonblocking open to ensure a swapped FIFO/device never hangs the server.
    """
    if not isinstance(config_dir, Path):
        _deny("APPROVAL_CONFIG_INVALID")
    dirfd = None
    fd = None
    try:
        dirfd = os.open(config_dir,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        ds = os.fstat(dirfd)
        if (not stat.S_ISDIR(ds.st_mode) or ds.st_uid != os.geteuid()
                or stat.S_IMODE(ds.st_mode) & 0o077):
            _deny("APPROVAL_CONFIG_PERMISSIONS")
        fd = os.open(KEY_BASENAME, os.O_RDONLY | os.O_NOFOLLOW |
                     os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dirfd)
        fs = os.fstat(fd)
        if (not stat.S_ISREG(fs.st_mode) or fs.st_uid != os.geteuid()
                or fs.st_nlink != 1 or fs.st_size != 32
                or stat.S_IMODE(fs.st_mode) not in (0o400, 0o600)):
            _deny("APPROVAL_KEY_PERMISSIONS")
        key = os.read(fd, 33)
        if len(key) != 32:
            _deny("APPROVAL_KEY_INVALID")
        return key
    except (OSError, ValueError):
        _deny("APPROVAL_KEY_UNAVAILABLE")
    finally:
        if fd is not None:
            os.close(fd)
        if dirfd is not None:
            os.close(dirfd)


def ready(config_dir: Path) -> bool:
    try:
        return len(read_key(config_dir)) == 32
    except ApprovalUnavailable:
        return False


def _validate_session(session_token: str, request_id: str):
    if (type(session_token) is not str or not 32 <= len(session_token) <= 256
            or type(request_id) is not str or not REQUEST.fullmatch(request_id)):
        _deny("APPROVAL_SESSION_OR_REQUEST_INVALID")


def store(session_token: str, request_id: str, trusted_session: object,
          preview: dict, *, clock=None):
    """Keep private B1b trusted_preview_state strictly inside this process."""
    _validate_session(session_token, request_id)
    if (type(trusted_session) is not object or type(preview) is not dict
            or type(preview.get("trusted_preview_state")) is not _TrustedPreviewState
            or preview["trusted_preview_state"].session is not trusted_session
            or preview.get("decision") != "PREVIEW_ONLY_NO_APPROVAL"
            or type(preview.get("confirmation")) is not str):
        _deny("APPROVAL_PREVIEW_INVALID")
    stamp = time.monotonic() if clock is None else clock
    with _LOCK:
        for token, state in list(_PREVIEWS.items()):
            if state[0] <= stamp:
                _PREVIEWS.pop(token, None)
        if session_token not in _PREVIEWS and len(_PREVIEWS) >= MAX_PREVIEWS:
            _deny("APPROVAL_PREVIEW_LIMIT")
        _PREVIEWS[session_token] = (
            stamp + PREVIEW_SECONDS, request_id, trusted_session, preview)


def view(session_token: str, request_id: str, *, clock=None) -> dict | None:
    """Return only safe presentation fields, not opaque session/B1b state."""
    _validate_session(session_token, request_id)
    stamp = time.monotonic() if clock is None else clock
    with _LOCK:
        state = _PREVIEWS.get(session_token)
        if state is None:
            return None
        if state[0] <= stamp:
            _PREVIEWS.pop(session_token, None)
            return None
        if state[1] != request_id:
            return None
        preview = state[3]
        return {
            "request_id": request_id,
            "issue_id": preview["issue_id"],
            "repository": preview["repository"],
            "base_sha": preview["base_sha"],
            "proposal_sha256": preview["proposal_sha256"],
            "intent": preview["intent"],
            "paths": list(preview["paths"]),
            "confirmation": preview["confirmation"],
            "decision": "PREVIEW_ONLY_NO_APPROVAL",
        }


def take(session_token: str, request_id: str, *, clock=None) -> tuple[object, dict]:
    """Consume the pending preview before reauthentication attempt.

    Wrong passwords need a fresh preview; retries cannot replay an already
    issued or partially confirmed state, and concurrent clicks race once.
    """
    _validate_session(session_token, request_id)
    stamp = time.monotonic() if clock is None else clock
    with _LOCK:
        state = _PREVIEWS.pop(session_token, None)
        if state is None or state[0] <= stamp or state[1] != request_id:
            _deny("APPROVAL_PREVIEW_EXPIRED")
        return state[2], state[3]["trusted_preview_state"]


def discard(session_token: str):
    with _LOCK:
        _PREVIEWS.pop(session_token, None)
        _CORRECTION_PREVIEWS.pop(session_token, None)
        _PROJECT_PREVIEWS.pop(session_token, None)

def store_correction(session_token, draft, key, *, clock=None):
    """Server-only draft preview, bounded by the existing session lifetime."""
    _validate_session(session_token,draft["request_id"])
    if (type(key) is not bytes or len(key)!=32
            or type(draft["job_id"]) is not int or draft["job_id"]<1
            or not re.fullmatch(r"[a-f0-9]{64}",draft["draft_sha256"])):
        _deny("CORRECTION_PREVIEW_INVALID")
    stamp=time.monotonic() if clock is None else clock
    confirmation="ZUSTIMMUNG #%d %s %s" % (
        draft["job_id"],draft["draft_sha256"][:12],secrets.token_hex(4))
    with _LOCK:
        for token,state in list(_CORRECTION_PREVIEWS.items()):
            if state[0]<=stamp:
                _CORRECTION_PREVIEWS.pop(token,None)
        if session_token not in _CORRECTION_PREVIEWS and len(_CORRECTION_PREVIEWS)>=MAX_PREVIEWS:
            _deny("APPROVAL_PREVIEW_LIMIT")
        _CORRECTION_PREVIEWS[session_token]=(stamp+PREVIEW_SECONDS,draft["job_id"],
            draft["draft_sha256"],hashlib.sha256(key).digest(),confirmation)
    return confirmation


def take_correction(session_token, job_id, key, *, clock=None):
    """Consume before reauthentication; no replay on failure or key change."""
    stamp=time.monotonic() if clock is None else clock
    with _LOCK:
        state=_CORRECTION_PREVIEWS.pop(session_token,None)
    if (state is None or state[0]<=stamp or state[1]!=job_id
            or type(key) is not bytes or len(key)!=32
            or not hmac.compare_digest(state[3],hashlib.sha256(key).digest())):
        _deny("CORRECTION_PREVIEW_EXPIRED")
    return state[2],state[4],state[0]


_PROJECT_PREVIEWS = {}


def store_project(token, draft, key, *, clock=None):
    _validate_session(token, draft["request_id"])
    if (type(key) is not bytes or len(key)!=32 or type(draft["job_id"]) is not int
            or not re.fullmatch(r"[a-f0-9]{64}",draft["scope_sha256"])):
        _deny("PROJECT_PREVIEW_INVALID")
    stamp=time.monotonic() if clock is None else clock
    confirmation="UMFANG #%d %s %s" % (
        draft["job_id"],draft["scope_sha256"][:12],secrets.token_hex(4))
    with _LOCK:
        for t,state in list(_PROJECT_PREVIEWS.items()):
            if state[0]<=stamp:
                _PROJECT_PREVIEWS.pop(t,None)
        if token not in _PROJECT_PREVIEWS and len(_PROJECT_PREVIEWS)>=MAX_PREVIEWS:
            _deny("PROJECT_PREVIEW_LIMIT")
        _PROJECT_PREVIEWS[token]=(stamp+PREVIEW_SECONDS,dict(draft),
                                  hashlib.sha256(key).digest(),confirmation)
    return confirmation


def take_project(token, job_id, key, *, clock=None):
    stamp=time.monotonic() if clock is None else clock
    with _LOCK:
        state=_PROJECT_PREVIEWS.pop(token,None)
    if (state is None or state[0]<=stamp or state[1]["job_id"]!=job_id
            or type(key) is not bytes or len(key)!=32
            or not hmac.compare_digest(state[2],hashlib.sha256(key).digest())):
        _deny("PROJECT_PREVIEW_EXPIRED")
    return state[1],state[3],state[0]
