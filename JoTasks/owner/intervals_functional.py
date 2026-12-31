"""Fail-closed B2 functional gate for an existing App Server intervals candidate.

The owner never executes model source. This launches only the pinned, existing
157-case verifier in a new, unprivileged no-network bubblewrap scope. A passing
functional receipt NEVER grants provider-cost or GitHub-write authority.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile

import ai_software
import codex_provider
from ops.local_ai.bounded_capture import capture
from ops.local_ai.validate import functional_receipt

VERIFIER = Path(__file__).resolve().parent / 'ops/local_ai/interval_verifier.py'
# SHA-256 of the separately reviewed original 157-case verifier (not caller data).
VERIFIER_SHA256 = ai_software.VERIFIER_SHA256
WALL_SECONDS = 12


def _blocked(reason):
    return {'functional_tests': 'BLOCKED', 'functional_reason': reason}


def _verify_source(candidate, task_id, parent_sha):
    if (type(candidate) is not dict or candidate.get('task_id') != task_id
            or candidate.get('parent_sha') != parent_sha
            or candidate.get('spec_sha256') != hashlib.sha256(ai_software.SPECIFICATION.encode()).hexdigest()
            or type(candidate.get('files')) is not list or len(candidate['files']) != 1):
        raise ValueError('CANDIDATE_BINDING_INVALID')
    item = candidate['files'][0]
    if type(item) is not dict or set(item) != {'path', 'content', 'sha256'}:
        raise ValueError('CANDIDATE_FILES_INVALID')
    source = item['content']
    if (item['path'] != ai_software.PATH or type(source) is not str
            or not 1 <= len(source.encode('utf-8')) <= 4096
            or type(item['sha256']) is not str
            or hashlib.sha256(source.encode()).hexdigest() != item['sha256']):
        raise ValueError('CANDIDATE_HASH_INVALID')
    if not re.fullmatch('[0-9a-f]{32}', task_id) or not re.fullmatch('[0-9a-f]{40}', parent_sha):
        raise ValueError('TASK_BINDING_INVALID')
    return source, item['sha256']


def _argv(candidate_path, verifier_path):
    # No HOME, auth, network, source checkout, plugins, Git, shell or writable
    # host mounts. Never fall back to host Python if bubblewrap fails.
    return [
        '/usr/bin/prlimit', '--as=268435456', '--cpu=8',
        '--fsize=8192', '--nofile=32', '--',
        '/usr/bin/bwrap', '--die-with-parent', '--new-session',
        '--unshare-all', '--unshare-user', '--disable-userns',
        '--cap-drop', 'ALL', '--ro-bind', '/usr', '/usr',
        '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
        '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc',
        '--dev', '/dev', '--size', '16777216', '--tmpfs', '/tmp',
        '--dir', '/work',
        '--ro-bind', str(verifier_path), '/work/verifier.py',
        '--ro-bind', str(candidate_path), '/work/intervals.py',
        '--remount-ro', '/', '--chdir', '/work',
        '--clearenv', '--setenv', 'PATH', '/usr/bin:/bin',
        '--setenv', 'PYTHONDONTWRITEBYTECODE', '1',
        '--', '/usr/bin/python3', '-I', '/work/verifier.py', '/work/intervals.py',
    ]


def run(candidate, *, task_id, parent_sha, scratch_root, cancel=None):
    """Run one bounded functional verification; return sanitized, non-authorizing status."""
    if cancel is not None and cancel.is_set():
        return _blocked('FUNCTIONAL_CANCELLED')
    try:
        source, source_sha = _verify_source(candidate, task_id, parent_sha)
        root = Path(scratch_root)
        if not codex_provider._private_root(root):
            return _blocked('FUNCTIONAL_UNTRUSTED_ROOT')
        if not VERIFIER.is_file() or VERIFIER.is_symlink():
            return _blocked('FUNCTIONAL_VERIFIER_UNAVAILABLE')
        verifier_bytes = VERIFIER.read_bytes()
        verifier_sha = hashlib.sha256(verifier_bytes).hexdigest()
        if verifier_sha != VERIFIER_SHA256:
            return _blocked('FUNCTIONAL_VERIFIER_HASH_CHANGED')
    except (ValueError, TypeError, KeyError, AttributeError, OSError, UnicodeError):
        return _blocked('FUNCTIONAL_CANDIDATE_OR_VERIFIER_INVALID')

    try:
        with tempfile.TemporaryDirectory(prefix='jotasks-interval-functional-', dir=root) as directory:
            target = Path(directory) / 'intervals.py'
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(source.encode('utf-8'))
                    stream.flush()
                    os.fsync(stream.fileno())
            except BaseException:
                raise
            # Bind the verified bytes, not the mutable original path (TOCTOU).
            verifier_copy = Path(directory) / 'verifier.py'
            verifier_fd = os.open(verifier_copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
            with os.fdopen(verifier_fd, 'wb') as verifier_out:
                verifier_out.write(verifier_bytes)
                verifier_out.flush()
                os.fsync(verifier_out.fileno())
            if cancel is not None and cancel.is_set():
                return _blocked('FUNCTIONAL_CANCELLED')
            proc = subprocess.Popen(
                _argv(target, verifier_copy), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd='/', env={'PATH': '/usr/bin:/bin', 'LANG': 'C'},
                start_new_session=True, close_fds=True,
            )

            def stop():
                os.killpg(proc.pid, signal.SIGKILL)

            def observe():
                if cancel is not None and cancel.is_set():
                    raise RuntimeError('cancelled')  # fixed-code report only

            result = capture(proc, stop=stop, observe=observe,
                             wall_seconds=WALL_SECONDS, stdout_limit=4096,
                             stderr_limit=1024)
    except (OSError, ValueError, subprocess.SubprocessError):
        return _blocked('FUNCTIONAL_SANDBOX_UNAVAILABLE')

    if cancel is not None and cancel.is_set():
        return _blocked('FUNCTIONAL_CANCELLED')
    if result['reason'] != 'COMPLETED':
        return _blocked('FUNCTIONAL_RUNTIME_BOUNDARY')
    claim = dict(task_id=task_id, parent_sha=parent_sha,
                 verifier_sha256=verifier_sha)
    parsed = functional_receipt(result['stdout'],
                                {'reason': result['reason'], 'returncode': result['returncode']},
                                claim, source_sha)
    if parsed['functional_pass']:
        return {'functional_tests': 'PASSED', 'functional_reason': 'FUNCTIONAL_157_CASES',
                'functional_receipt': parsed}
    if 'error_class' in parsed:
        return {'functional_tests': 'FAILED', 'functional_reason': 'FUNCTIONAL_TEST_REJECTED',
                'functional_receipt': parsed}
    # A nonzero child exit with no correctly bound verifier receipt cannot
    # be called a functional failure; it is an unverified sandbox/transport.
    return _blocked('FUNCTIONAL_SANDBOX_OR_RECEIPT_UNVERIFIED')
