"""Bound data fixtures and fixed executor for the repeatable local test scope."""
import json
import os
from pathlib import Path
import stat

from routine_policy import decode

PROFILE = "repeatable-software-tests-v1"
CANDIDATES = (("check", 1), ("repair", 0))
QUEUE_LIMIT = 3
RUNTIME_SECONDS = 60
EXECUTOR = """\
import json
import os
import sys
from pathlib import Path

device, inode, case, value, run, retry, directory = sys.argv[1:]
root = os.stat(".")
if os.geteuid() == 0 or (root.st_dev, root.st_ino) != (int(device), int(inode)):
    raise SystemExit(1)
scratch = Path(directory)
fixture = scratch / "fixture.json"
with fixture.open("x") as stream:
    json.dump({"value": int(value)}, stream)

def check():
    return json.loads(fixture.read_text()) == {"value": 1}

try:
    first = check()
    if not first:
        if case != "repair" or value != "0" or not retry:
            raise SystemExit(1)
        fixture.write_text('{"value":1}')
    if not check() or first != (case == "check"):
        raise SystemExit(1)
finally:
    fixture.unlink()
with (scratch / "receipt.json").open("x") as stream:
    json.dump({"run": run, "retry": retry, "case": case, "first_passed": first,
               "verified": True}, stream)
"""


def known_candidate(case, value):
    return type(case) is str and type(value) is int and (case, value) in CANDIDATES


def scratch_path(unit):
    return Path("/run/user") / str(os.getuid()) / unit.removesuffix(".service")


def read_receipt(unit, case, retry):
    path = scratch_path(unit)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    fd = os.open(path, flags | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700 or set(os.listdir(fd)) != {"receipt.json"}:
            return False
        with os.fdopen(os.open("receipt.json", flags, dir_fd=fd), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
                return False
            data = stream.read(513)
        same_directory = os.path.samestat(os.fstat(fd), path.lstat())
    finally:
        os.close(fd)
    if not same_directory or len(data) > 512:
        return False
    record = decode(data)
    return (type(record) is dict and record.keys() == {"run", "retry", "case", "first_passed", "verified"}
            and record["run"] == unit and record["retry"] == (retry or "") and record["case"] == case
            and record["first_passed"] is (case == "check") and record["verified"] is True)
