"""Project already captured HTTP headers and persist only private diagnostics.

No network, credential access, live adapter import or authority to accept,
retry or dispatch a response. Capture provenance is a caller prerequisite.
"""
import json
import os
import re
import stat
from uuid import uuid4

if __package__:
    from .response_metadata import MAX_HEADERS, MAX_VALUE
    from .response_metadata_binding import (KEY, MAX_BLOCKS, MAX_TOTAL_CHARS, private_diagnostic)
else:
    from response_metadata import MAX_HEADERS, MAX_VALUE
    from response_metadata_binding import (KEY, MAX_BLOCKS, MAX_TOTAL_CHARS, private_diagnostic)

STATUS = re.compile(rb'HTTP/(?:1\.[01]|2|3) ([1-5][0-9]{2})(?: [ -~]{0,256})?\Z')
SELECTED = frozenset({'content-type', 'x-request-id'})
MAX_RECORD = 2048


def parse_capture(raw):
    """Strict bounded curl-style header blocks, not a wire-protocol parser.

    None means no capture. Reject truncated, folded or ambiguous syntax.
    All lines are checked, but only selected header values leave this parser.
    """
    if raw is None:
        return None
    if (type(raw) is not bytes or not 1 <= len(raw) <= MAX_TOTAL_CHARS
            or not raw.endswith(b'\r\n\r\n')):
        raise ValueError('INVALID_HEADER_CAPTURE')
    chunks = raw[:-4].split(b'\r\n\r\n')
    if not 1 <= len(chunks) <= MAX_BLOCKS:
        raise ValueError('INVALID_HEADER_CAPTURE')
    blocks = []
    for chunk in chunks:
        lines = chunk.split(b'\r\n')
        match = STATUS.fullmatch(lines[0])
        if not match or len(lines) - 1 > MAX_HEADERS:
            raise ValueError('INVALID_HEADER_CAPTURE')
        headers = []
        for line in lines[1:]:
            name, sep, value = line.partition(b':')
            try:
                key = name.decode('ascii')
            except UnicodeError:
                raise ValueError('INVALID_HEADER_CAPTURE') from None
            if (not sep or not KEY.fullmatch(key) or
                    any(c != 9 and not 32 <= c <= 126 for c in value)):
                raise ValueError('INVALID_HEADER_CAPTURE')
            key = key.lower()
            if key in SELECTED:
                value = value.strip(b' \t')
                if len(value) > MAX_VALUE or b'\t' in value:
                    raise ValueError('INVALID_HEADER_CAPTURE')
                headers.append((key, value.decode('ascii')))
        blocks.append({'status': int(match[1]), 'headers': headers})
    return blocks


def project_capture(*, captured_headers, **local_metadata):
    """Never turn an unavailable or malformed capture into MISSING."""
    try:
        blocks = parse_capture(captured_headers)
    except ValueError:
        blocks = []  # Existing binding classifies this as INVALID.
    return private_diagnostic(response_blocks=blocks, **local_metadata)


def persist_capture(directory_fd, *, captured_headers, **local_metadata):
    """Create one private JSON record per job in a caller-opened directory.

    The caller owns the directory and keeps its ancestry private. The fd must
    refer to the current user's 0700 directory. Publication is atomic and
    exclusive; existing records are never replaced. I/O failure is reported
    to the caller, not interpreted as permission for another provider request.
    """
    record = project_capture(captured_headers=captured_headers, **local_metadata)
    raw = (json.dumps(record, sort_keys=True, ensure_ascii=True,
                      separators=(',', ':')) + '\n').encode('ascii')
    if len(raw) > MAX_RECORD:
        raise ValueError('DIAGNOSTIC_SIZE_LIMIT')
    if type(directory_fd) is not int or directory_fd < 0:
        raise ValueError('PRIVATE_DIRECTORY_REQUIRED')
    fd = os.dup(directory_fd)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError('PRIVATE_DIRECTORY_REQUIRED')
        final = 'job-%d.json' % record['job_id']
        temporary = '.pending-' + uuid4().hex
        out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                      os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=fd)
        try:
            with os.fdopen(out, 'wb') as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary, final, src_dir_fd=fd, dst_dir_fd=fd,
                    follow_symlinks=False)
        finally:
            os.unlink(temporary, dir_fd=fd)
        os.fsync(fd)
        return final
    finally:
        os.close(fd)
