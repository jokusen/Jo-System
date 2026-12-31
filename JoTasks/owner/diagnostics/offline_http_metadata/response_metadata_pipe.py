"""Bounded in-memory capture of an already-open diagnostic pipe.

Offline candidate. No request creation, launch, credentials, acceptance,
persistence or authority. The caller owns both pipe ends and binds them to
one existing transfer. On overflow drain until EOF/deadline without retaining
more than MAX_TOTAL_CHARS bytes. A partial capture is never projected as MISSING.
"""
import math
import os
import select
import stat
import time
if __package__:
    from .response_metadata_binding import MAX_TOTAL_CHARS
else:
    from response_metadata_binding import MAX_TOTAL_CHARS


def collect(fd, *, timeout=5.0):
    """Return (state, raw) only after EOF. Caller closes the descriptor.

    Exclusive reader of a blocking pipe; never a regular file or socket.
    No successful partial result. Deadline covers all reads including overflow.
    """
    if type(fd) is not int or fd < 0:
        raise ValueError("PIPE_REQUIRED")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 121:
        raise ValueError("INVALID_CAPTURE_DEADLINE")
    if not stat.S_ISFIFO(os.fstat(fd).st_mode):
        raise ValueError("PIPE_REQUIRED")
    deadline = time.monotonic() + timeout
    data = bytearray()
    overflow = False
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "TIMEOUT", None
        try:
            readable, _, _ = select.select([fd], [], [], remaining)
            if not readable:
                return "TIMEOUT", None
            chunk = os.read(fd, 4096)
        except InterruptedError:
            continue
        except OSError:
            return "READ_ERROR", None
        if not chunk:
            if overflow:
                return "OVERFLOW", None
            if not data:
                return "EMPTY_CAPTURE", None
            return "COMPLETE", bytes(data)
        if not overflow:
            if len(data) + len(chunk) > MAX_TOTAL_CHARS:
                overflow = True
                data.clear()
            else:
                data.extend(chunk)
