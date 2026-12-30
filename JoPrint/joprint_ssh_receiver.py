#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""SSH forced-command receiver: create-only, no OctoPrint/printer commands."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

MAX_FILE = 16 * 1024 * 1024
MAX_HEADER = 1024
BLOCKED = re.compile(rb"NOT[\s_-]+PRINT[\s_-]+RELEASED|CANDIDATE", re.I)

class Refused(Exception):
    pass

def open_folder(root):
    root = Path(root)
    if not root.is_absolute() or any(p.is_symlink() for p in (root, *root.parents)):
        raise Refused("unsafe_directory")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    s = os.fstat(fd)
    if s.st_uid != os.getuid() or s.st_mode & 0o022:
        os.close(fd)
        raise Refused("unsafe_directory")
    return fd

def read_request(stream):
    header = stream.readline(MAX_HEADER + 1)
    if len(header) > MAX_HEADER or not header.endswith(b"\n"):
        raise Refused("invalid_header")
    def unique(pairs):
        d = {}
        for k, v in pairs:
            if k in d:
                raise Refused("invalid_header")
            d[k] = v
        return d
    try:
        h = json.loads(header, object_pairs_hook=unique)
    except (ValueError, UnicodeError):
        raise Refused("invalid_header") from None
    if not isinstance(h, dict) or set(h) != {"name", "size", "sha256", "schema"}:
        raise Refused("invalid_header")
    n, size, digest = h["name"], h["size"], h["sha256"]
    if (type(h["schema"]) is not int or h["schema"] != 1
        or not isinstance(n, str) or len(n) > 100 or ".." in n
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.gcode", n)
        or "disabled" in n.lower() or BLOCKED.search(n.encode("ascii"))
        or type(size) is not int or not 0 < size <= MAX_FILE
        or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
        raise Refused("invalid_header")
    data = stream.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest or BLOCKED.search(data):
        raise Refused("integrity_failed")
    return h, data

def receive(stream, root):
    h, data = read_request(stream)
    fd = open_folder(root)
    tmp = ".joprint-" + secrets.token_hex(16) + ".tmp"
    target = h["name"]
    made = False
    try:
        f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        made = True
        with os.fdopen(f, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        # Atomic create-only publication, never rename/replace or overwrite.
        try:
            os.link(tmp, target, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        except FileExistsError:
            raise Refused("file_exists") from None
        os.fsync(fd)
        check = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(check, "rb") as f:
            s = os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_size != h["size"]:
                raise Refused("readback_failed")
            result = f.read(MAX_FILE + 1)
        if hashlib.sha256(result).hexdigest() != h["sha256"]:
            raise Refused("readback_failed")
        return {"result":"stored", **h, "print_started":False}
    finally:
        if made:
            os.unlink(tmp, dir_fd=fd)
            os.fsync(fd)
        os.close(fd)

def main():
    if len(sys.argv) != 2:
        return 2
    root = Path(sys.argv[1])
    cmd = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    try:
        if cmd == "joprint-probe-v1":
            os.close(open_folder(root))
            answer = {"result":"ready", "schema":1, "print_started":False}
        elif cmd == "joprint-upload-v1":
            answer = receive(sys.stdin.buffer, root)
        else:
            raise Refused("command_denied")
    except (Refused, OSError) as exc:
        print(json.dumps({"result":"refused","reason":str(exc) if isinstance(exc, Refused) else "storage_error"}))
        return 2
    print(json.dumps(answer))
    return 0
if __name__ == "__main__":
    sys.exit(main())
