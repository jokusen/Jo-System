"""Bounded private native-stderr tee for an explicitly launched local process.

Based on JoLight's runtime_diagnostics stderr pump and 2 MiB limit. Unlike
installing a process-global stderr redirect, the child owns the pipe; failure
to open the log never changes the parent's stderr or starts the child.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
from typing import BinaryIO, Sequence

MAX_RUNTIME_LOG_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class CaptureResult:
    returncode: int
    observed_bytes: int
    captured_bytes: int
    console_write_failed: bool
    log_write_failed: bool

    @property
    def truncated(self):
        return self.captured_bytes < self.observed_bytes


def _write_all(handle, data):
    remaining = memoryview(data)
    while remaining:
        n = handle.write(remaining)
        if type(n) is not int or not 0 < n <= len(remaining):
            raise OSError("Incomplete write")
        remaining = remaining[n:]
    handle.flush()


def capture_runtime_stderr(argv: Sequence[str], log: Path,
                           *, console: BinaryIO, max_bytes=MAX_RUNTIME_LOG_BYTES):
    """Run one explicitly supplied command, no shell, and tee its stderr.

    Stdout and stdin are inherited normally. The caller must provide a
    trusted command and a new path in an existing private directory.
    No timeout, detached-child support or process isolation is claimed.
    The child must close stderr for capture to finish. Console forwarding
    continues beyond the log cap; a failed sink is reported, not silently
    treated as success. The parent stderr descriptor is never altered.
    """
    if (isinstance(argv, (str, bytes)) or not argv
            or any(not isinstance(arg, str) or "\x00" in arg for arg in argv)
            or not argv[0]):
        raise ValueError("An explicit command argument sequence is required")
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_RUNTIME_LOG_BYTES:
        raise ValueError("Invalid capture budget")
    # Open before launch, exclusive and private. Never truncate an old log.
    fd = os.open(log, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    observed = captured = 0
    console_failed = log_failed = False
    with os.fdopen(fd, "wb", buffering=0) as handle:
        with subprocess.Popen(list(argv), stderr=subprocess.PIPE,
                              shell=False) as child:
            assert child.stderr is not None
            while True:
                data = child.stderr.read1(8192)
                if not data:
                    break
                observed += len(data)
                if not console_failed:
                    try:
                        _write_all(console, data)
                    except (OSError, ValueError):
                        console_failed = True
                if not log_failed and captured < max_bytes:
                    try:
                        _write_all(handle, data[:max_bytes-captured])
                    except (OSError, ValueError):
                        log_failed = True
                    # Actual file position, including partial writes.
                    try:
                        captured = handle.tell()
                    except OSError:
                        log_failed = True
            returncode = child.wait()
    return CaptureResult(returncode, observed, captured, console_failed, log_failed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="new private stderr log")
    parser.add_argument("command", nargs=argparse.REMAINDER,
                        help="explicit command and arguments after --")
    args = parser.parse_args(argv)
    command = args.command
    if command and command[0] == "--":
        command = command[1:]
    # Use an unbuffered duplicate for CLI forwarding and diagnostics.
    # A broken pipe then cannot leave data in sys.stderr's shutdown buffer.
    def report(console, message):
        try:
            _write_all(console, (message + "\n").encode("utf-8"))
        except (OSError, ValueError):
            pass

    try:
        console = os.fdopen(os.dup(2), "wb", buffering=0)
    except OSError:
        return 2
    with console:
        try:
            result = capture_runtime_stderr(command, args.log, console=console)
        except (OSError, ValueError):
            report(console, "Capture could not start or complete; check the local command and log.")
            return 2
        if result.console_write_failed or result.log_write_failed:
            report(console, "Capture incomplete: stderr forwarding or log write failed.")
        elif result.truncated:
            report(console, "Private stderr log reached its capture limit.")
    if result.returncode:
        # POSIX signal exits are negative; use corresponding shell status.
        return result.returncode if result.returncode >= 0 else 128-result.returncode
    return 2 if result.console_write_failed or result.log_write_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
