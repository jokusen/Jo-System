"""Private Linux exec trampoline; called only with owner-built argv.

Popen has already created the child's session. Attach its private PTY as the
controlling terminal, then replace this process with the existing watchdog.
No shell, fork, secrets, policy edits, database access or executable fallback.
Kept out of preexec_fn so the threaded JoTasks owner cannot deadlock after fork.
"""
import fcntl
import os
import signal
import sys
import termios


def main():
    if len(sys.argv) < 2 or not os.path.isabs(sys.argv[1]):
        return 125
    try:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        if os.tcgetpgrp(0) != os.getpgrp():
            return 125
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
        os.execv(sys.argv[1], sys.argv[1:])
    except OSError:
        return 125


if __name__ == '__main__':
    raise SystemExit(main())
