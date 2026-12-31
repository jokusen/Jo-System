"""Fixed read-only regression of a reviewed JoTasks source snapshot.

No user-supplied command, module, source hash, provider or delivery action.
The owner binds the approved root identity and exact reviewed content.
"""
import hashlib
import inspect
import json
import os
from pathlib import Path
import stat

import project_test_suite as suite
from routine_policy import decode

PROFILE = "jotasks-offline-regression-v1"
CASE = "jotasks_regression"
SOURCE_HEAD = "0dff246d013b49e1fb37ac63c23f91fcc3c3e596"
SOURCE_DIGEST = "f080bd07571d00f97c2af493db1e9012f97d4eed342d80a7e9650ef1ce842e38"
FILE_COUNT = 252
TEST_COUNT = 134
MODULES = ("test_agent_router", "test_development_readonly_page",
           "test_http_diagnostic_retention", "test_moved_jocontrol_planner",
           "test_organizer_policy", "test_planner_preview", "test_planning_batch",
           "test_resource_policy")
LIMITS = ("-pMemoryMax=1G", "-pTasksMax=64", "-pCPUQuota=20%",
          "-pRestrictAddressFamilies=AF_UNIX AF_NETLINK")
MAX_BYTES = 4 * 1024 * 1024


def tree_digest(root, file_count, max_bytes):
    """Bounded, exact file inventory; reject links and unsafe metadata."""
    root = Path(root)
    if root.resolve(strict=True) != root:
        raise ValueError("SOURCE_PATH")
    files, total, directories = {}, 0, 0
    def identity(info):
        return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink,
                info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    def error(exc):
        raise exc
    for directory, dirs, names in os.walk(root, followlinks=False, onerror=error):
        directories += 1
        if directories > 512 or len(files) + len(names) > file_count or len(dirs) > file_count:
            raise ValueError("SOURCE_COUNT")
        for d in [Path(directory), *(Path(directory) / n for n in dirs)]:
            s = d.lstat()
            if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o022:
                raise ValueError("SOURCE_DIRECTORY")
        for name in names:
            p = Path(directory) / name
            fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.geteuid()
                        or before.st_nlink != 1 or before.st_mode & 0o022
                        or not 0 <= before.st_size <= min(max_bytes-total, 1024*1024)):
                    raise ValueError("SOURCE_FILE")
                raw = stream.read(before.st_size + 1)
                after = os.fstat(stream.fileno())
                if (len(raw) != before.st_size or identity(before) != identity(after)
                        or identity(after) != identity(p.lstat())):
                    raise ValueError("SOURCE_CHANGED")
            total += len(raw)
            files[str(p.relative_to(root))] = hashlib.sha256(raw).hexdigest()
    if len(files) != file_count:
        raise ValueError("SOURCE_COUNT")
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verify_tree(root):
    if tree_digest(root, FILE_COUNT, MAX_BYTES) != SOURCE_DIGEST:
        raise ValueError("SOURCE_DIGEST")


def verify_containment():
    """Additional restrictive check inside the existing native sandbox.

    No raw block-device access, physical probe, host data reads or writes.
    Metadata and denied socket-creation checks only. This is not a host grant.
    """
    if os.geteuid() == 0:
        raise ValueError("ROOT_WORKLOAD")
    if any(stat.S_ISBLK(p.lstat().st_mode) for p in Path("/dev").rglob("*")):
        raise ValueError("BLOCK_DEVICE_VISIBLE")
    if os.path.lexists("/dev/kmsg"):
        raise ValueError("KMSG_VISIBLE")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
                  if ":" in line)
    if status["NoNewPrivs"].strip() != "1" or int(status["CapEff"].strip(), 16) != 0:
        raise ValueError("WORKLOAD_PRIVILEGES")
    if not os.statvfs(".").f_flag & os.ST_RDONLY:
        raise ValueError("SOURCE_WRITABLE")
    import socket
    for family in (socket.AF_INET, socket.AF_INET6):
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            try:
                probe = socket.socket(family, kind)
            except OSError:
                continue
            probe.close()
            raise ValueError("NETWORK_AVAILABLE")


# The identical trusted inventory function runs inside the existing local sandbox.
EXECUTOR = """import hashlib, json, os, stat, sys, tempfile, unittest, io, socket
from pathlib import Path
""" + inspect.getsource(tree_digest) + inspect.getsource(verify_containment) + """
device, inode, unit, directory = sys.argv[1:]
root = Path.cwd()
identity = root.stat()
if os.geteuid() == 0 or (identity.st_dev, identity.st_ino) != (int(device), int(inode)):
    raise SystemExit(1)
scratch = Path(directory)
# The fixed workload must remain within its independently reviewed sandbox.
verify_containment()
""" + f"""
expected = {SOURCE_DIGEST!r}
file_count = {FILE_COUNT!r}
max_bytes = {MAX_BYTES!r}
modules = {MODULES!r}
test_count = {TEST_COUNT!r}
""" + """
if tree_digest(root, file_count, max_bytes) != expected:
    raise SystemExit(1)
with tempfile.TemporaryDirectory(dir=scratch) as home:
    os.environ["HOME"] = home
    os.environ["TMPDIR"] = home
    tempfile.tempdir = None
    sys.path[:0] = [str(root), str(root / "tests")]
    tests = unittest.defaultTestLoader.loadTestsFromNames(modules)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(tests)
    if (not result.wasSuccessful() or result.testsRun != test_count
            or result.skipped or result.expectedFailures or result.unexpectedSuccesses):
        raise SystemExit(1)
    tempfile.tempdir = None
verify_containment()
if tree_digest(root, file_count, max_bytes) != expected:
    raise SystemExit(1)
with (scratch / "receipt.json").open("x") as stream:
    json.dump({"run":unit,"source":expected,"tests":test_count,"verified":True},stream)
"""


def read_receipt(unit):
    path = suite.scratch_path(unit)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    fd = os.open(path, flags | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        if (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700
                or set(os.listdir(fd)) != {"receipt.json"}):
            return False
        with os.fdopen(os.open("receipt.json", flags, dir_fd=fd), "rb") as stream:
            meta = os.fstat(stream.fileno())
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid()
                    or meta.st_nlink != 1 or stat.S_IMODE(meta.st_mode) != 0o600):
                return False
            raw = stream.read(513)
        if not os.path.samestat(os.fstat(fd), path.lstat()) or len(raw) > 512:
            return False
    finally:
        os.close(fd)
    obj = decode(raw)
    return (type(obj) is dict and obj.keys() == {"run", "source", "tests", "verified"}
            and obj["run"] == unit and obj["source"] == SOURCE_DIGEST
            and type(obj["tests"]) is int and obj["tests"] == TEST_COUNT and obj["verified"] is True)
