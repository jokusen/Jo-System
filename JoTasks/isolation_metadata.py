# SPDX-License-Identifier: EUPL-1.2
"""Read-only format checks lifted from the existing JoTasks isolation observer.

The caller supplies independently obtained trusted metadata. These pure
checks never inspect a live process, hold a handle, run a command or grant
execution/prelaunch permission. A matching record is not a sandbox proof.
"""
from pathlib import PurePosixPath as Path
import re

MAX_METADATA = 128*1024
SYSTEM_READ = {"/bin","/etc","/lib","/lib64","/sbin","/usr"}
PSEUDO = {"/dev/null","/dev/zero","/dev/full","/dev/random","/dev/urandom","/dev/tty","/dev/pts"}
MASKS = {".git",".agents",".codex",".aws",".ssh",".env"}
NAMESPACES = ("mnt","net","user","pid")
OCTAL = re.compile(r"\\([0-7]{3})")

def _text(raw,limit=MAX_METADATA):
    try:
        if type(raw) is str and len(raw)<=limit and len(raw.encode("utf-8"))<=limit and "\x00" not in raw:
            return raw
    except UnicodeError:
        pass
    raise ValueError("METADATA_FORMAT_OR_LIMIT")


def _bytes(raw,limit=MAX_METADATA):
    if type(raw) is not bytes or len(raw)>limit or b"\x00" in raw:
        raise ValueError("METADATA_FORMAT_OR_LIMIT")
    return raw


def _integer(value,minimum,maximum=2**63-1):
    return type(value) is int and minimum<=value<=maximum


def _canonical_path(value):
    if type(value) is not str or len(value)>4096 or not value.startswith("/") or any(ord(c)<32 for c in value):
        raise ValueError("MOUNT_PATH")
    path=Path(value)
    if ".." in path.parts or str(path)!=value or value.startswith("//"):
        raise ValueError("MOUNT_PATH")
    return path


def unescape(text):
    # The kernel uses these four octal escapes in mountinfo paths.
    if type(text) is not str or re.search(r"\\(?!040|011|012|134)",text):
        raise ValueError("MOUNT_ESCAPE")
    return OCTAL.sub(lambda m:chr(int(m[1],8)),text)


def mount_records(text):
    rows=[];ids=set()
    for line in _text(text).splitlines():
        left,sep,right=line.partition(" - ")
        l,r=left.split(),right.split()
        if (not sep or len(l)<6 or len(r)!=3 or len(rows)>=128
                or not re.fullmatch(r"[1-9][0-9]{0,18}",l[0])
                or not re.fullmatch(r"[0-9]{1,19}",l[1])
                or not re.fullmatch(r"[0-9]{1,10}:[0-9]{1,10}",l[2])
                or l[0] in ids or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}",r[0])):
            raise ValueError("MOUNT_FORMAT")
        ids.add(l[0])
        target=unescape(l[4])
        _canonical_path(target)
        flags=l[5].split(",")
        if any(not f for f in flags) or len(flags)!=len(set(flags)):
            raise ValueError("MOUNT_FLAGS")
        rows.append((target,frozenset(flags),r[0]))
    if not rows:raise ValueError("MOUNT_EMPTY")
    return rows

def assess_mounts(rows,source,scratch,runtime,arg0_parent):
    """Explicit allowlist for this observed native sandbox layout.

    The system read-only tree is allowed; this does not assert that every
    non-project path is unreadable. Unknown mounts deny the observation.
    """
    source,scratch,runtime,arg0_parent=(_canonical_path(str(value)) for value in (source,scratch,runtime,arg0_parent))
    if (len({source,scratch,runtime,arg0_parent})!=4 or str(source) in SYSTEM_READ|{"/","/dev","/proc"}
            or str(scratch) in SYSTEM_READ|{"/","/dev","/proc"}
            or type(rows) not in (list,tuple) or not 1<=len(rows)<=128):
        raise ValueError("MOUNT_SCOPE")
    required={"/","/dev",str(source),str(scratch),str(runtime),"/proc"}
    seen=set()
    writable_scratch=0
    readonly_scratch=0
    arg0_count=0
    for row in rows:
        if type(row) not in (list,tuple) or len(row)!=3:
            raise ValueError("MOUNT_FORMAT")
        target,flags,fs=row
        _canonical_path(target)
        if (type(flags) not in (set,frozenset) or len(flags)>64
                or any(type(f) is not str or len(f)>128 for f in flags)
                or type(fs) is not str or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}",fs)):
            raise ValueError("MOUNT_FORMAT")
        if target in seen and target!=str(scratch):
            raise ValueError("MOUNT_DUPLICATE")
        seen.add(target)
        ro="ro" in flags and "rw" not in flags
        rw="rw" in flags and "ro" not in flags
        if not (ro or rw) or "nosuid" not in flags:
            raise ValueError("MOUNT_FLAGS")
        if target=="/" or target=="/dev":
            if not (ro and fs=="tmpfs" and "nodev" in flags):raise ValueError("ROOT_DEVICE_MOUNT")
        elif target in PSEUDO:
            if fs not in ("devtmpfs","devpts"):raise ValueError("PSEUDO_DEVICE")
        elif target=="/proc":
            if fs!="proc" or not {"nodev","noexec"}<=flags:raise ValueError("PROC_MOUNT")
        elif target in SYSTEM_READ or target in (str(source),str(runtime)):
            if not ro or "nodev" not in flags:raise ValueError("READONLY_BIND")
        elif target==str(scratch):
            if fs!="tmpfs" or "nodev" not in flags:raise ValueError("SCRATCH_MOUNT")
            writable_scratch+=int(rw)
            readonly_scratch+=int(ro)
        elif Path(target).parent==scratch and Path(target).name in MASKS:
            if not ro or fs!="tmpfs" or "nodev" not in flags:raise ValueError("SCRATCH_MASK")
        elif Path(target).parent==arg0_parent and re.fullmatch(r"codex-arg0[A-Za-z0-9]+",Path(target).name):
            if not ro or "nodev" not in flags:raise ValueError("RUNTIME_HELPER")
            arg0_count+=1
        else:raise ValueError("UNEXPECTED_MOUNT")
    if not required<=seen or writable_scratch!=1 or readonly_scratch>1 or arg0_count>1:
        raise ValueError("MOUNT_COVERAGE")

def status_fields(raw,uid):
    if not _integer(uid,1,2**32-2):raise ValueError("PROCESS_PRIVILEGES")
    fields={}
    for line in _text(raw).splitlines():
        if ":" in line:
            key,value=line.split(":",1)
            if key in ("Uid","CapEff","NoNewPrivs","Seccomp"):
                if key in fields:raise ValueError("STATUS_DUPLICATE")
                fields[key]=value.strip()
    if (fields.get("Uid","").split()!=[str(uid)]*4 or fields.get("NoNewPrivs")!="1"
            or fields.get("Seccomp")!="2" or not re.fullmatch(r"[0-9a-fA-F]{1,16}",fields.get("CapEff",""))
            or int(fields["CapEff"],16)!=0):
        raise ValueError("PROCESS_PRIVILEGES")

def verify_cgroup(values):
    expected={"memory.max":b"1073741824","pids.max":b"64"}
    if type(values) is not dict or set(values)!={"memory.max","pids.max","cpu.max"}:
        raise ValueError("CGROUP_LIMIT")
    for name,value in expected.items():
        if _bytes(values[name],128).strip()!=value:
            raise ValueError("CGROUP_LIMIT")
    cpu=_bytes(values["cpu.max"],128).split()
    if len(cpu)!=2 or any(not re.fullmatch(rb"[0-9]{1,19}",v) for v in cpu):
        raise ValueError("CPU_LIMIT")
    quota,period=map(int,cpu)
    if not _integer(period,1) or not _integer(quota,1) or quota>period//5:
        raise ValueError("CPU_LIMIT")

def require_stopped(raw):
    states=[line.split(":",1)[1].strip().split() for line in _text(raw).splitlines()
            if line.startswith("State:")]
    if len(states)!=1 or not states[0] or states[0][0]!="T":
        raise ValueError("PROBE_NOT_STOPPED")

def start_ticks(raw,pid):
    """Linux /proc/PID/stat field 22; comm can itself contain parentheses."""
    if not _integer(pid,2,2**31-1):raise ValueError("PROCESS_STAT")
    raw=_bytes(raw)
    prefix=f"{pid} (".encode("ascii")
    left,separator,right=raw.rpartition(b") ")
    fields=right.split()
    if (not raw.startswith(prefix) or not separator or len(left)<len(prefix)
            or len(fields)<20 or fields[0] not in tuple(bytes([c]) for c in b"RSDZTtXxKWPI") or not fields[19].isdigit()
            or len(fields[19])>20):
        raise ValueError("PROCESS_STAT")
    ticks=int(fields[19])
    if not 1<=ticks<=2**63-1:
        raise ValueError("PROCESS_START")
    return ticks


def namespace_ids(records):
    if type(records) is not dict or set(records)!=set(NAMESPACES):raise ValueError("NAMESPACE_ID")
    result=[]
    for name in NAMESPACES:
        target=records[name]
        if type(target) is not str or len(target)>64:raise ValueError("NAMESPACE_ID")
        match=re.fullmatch(re.escape(name)+r":\[([0-9]{1,20})\]",target)
        if match is None or not 1<=int(match.group(1))<=2**63-1:
            raise ValueError("NAMESPACE_ID")
        result.append(int(match.group(1)))
    return tuple(result)


def separate_namespace_records(observed,observer):
    """Compare supplied namespace identifiers, not live namespaces."""
    if any(left==right for left,right in zip(namespace_ids(observed),namespace_ids(observer))):
        raise ValueError("NAMESPACE_SHARED")


def invocation_id(unit,scope,raw,*,uid,returncode):
    if not _integer(uid,1,2**32-2) or type(unit) is not str or not re.fullmatch(r"jotasks-project-[0-9a-f]{32}\.service",unit) or scope!=f"/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/{unit}":
        raise ValueError("INVOCATION_SCOPE")
    if type(returncode) is not int or returncode!=0:
        raise ValueError("INVOCATION_READBACK")
    pairs=[line.split("=",1) for line in _text(raw,4096).splitlines()]
    if any(len(pair)!=2 for pair in pairs):
        raise ValueError("INVOCATION_READBACK")
    props=dict(pairs)
    if (len(pairs)!=4 or set(props)!={"Id","InvocationID","ControlGroup","Transient"}
            or props["Id"]!=unit or props["ControlGroup"]!=scope
            or props["Transient"]!="yes"
            or not re.fullmatch(r"[a-f0-9]{32}",props["InvocationID"])
            or props["InvocationID"]=="0"*32):
        raise ValueError("INVOCATION_BINDING")
    return props["InvocationID"]

def pidfd_record(raw,pid):
    """Check only an already supplied fdinfo PID field, not live handle identity."""
    if not _integer(pid,2,2**31-1):raise ValueError("PIDFD_BINDING")
    values=[line.split(b":",1)[1].strip() for line in _bytes(raw).splitlines()
            if line.startswith(b"Pid:")]
    if values!=[str(pid).encode("ascii")]:
        raise ValueError("PIDFD_BINDING")
    return pid
