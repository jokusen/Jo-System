"""Independent, non-authorizing observations of an exact running regression.

Read only procfs/cgroup metadata and the fixed systemd unit. Never open a
physical device, read private user files, or accept a workload's self-report.
A snapshot of a running sandbox is not a prelaunch certificate for a future
unit. No issuer or admission caller is provided.
"""
from contextlib import contextmanager
from dataclasses import asdict
from copy import deepcopy
import os
from pathlib import Path
import re
import stat
import time
import select

import project_development as owner
import project_regression as regression
import project_pinned_launcher as pinned_launcher
import project_test_suite as suite
import project_prelaunch_contract as prelaunch

MAX_METADATA = 128*1024
MAX_PIDS = 64
SYSTEM_READ = {"/bin","/etc","/lib","/lib64","/sbin","/usr"}
PSEUDO = {"/dev/null","/dev/zero","/dev/full","/dev/random","/dev/urandom","/dev/tty","/dev/pts"}
MASKS = {".git",".agents",".codex",".aws",".ssh",".env"}
NAMESPACES = ("mnt","net","user","pid")
OCTAL = re.compile(r"\\([0-7]{3})")

def read_limited(path):
    with path.open("rb") as f:raw=f.read(MAX_METADATA+1)
    if len(raw)>MAX_METADATA:raise ValueError("METADATA_LIMIT")
    return raw

def unescape(text):
    return OCTAL.sub(lambda m:chr(int(m[1],8)),text)

def mount_records(text):
    rows=[]
    for line in text.splitlines():
        left,sep,right=line.partition(" - ")
        l,r=left.split(),right.split()
        if not sep or len(l)<6 or len(r)<3 or len(rows)>=128:
            raise ValueError("MOUNT_FORMAT")
        rows.append((unescape(l[4]),frozenset(l[5].split(",")),r[0]))
    if not rows:raise ValueError("MOUNT_EMPTY")
    return rows

def assess_mounts(rows,source,scratch,runtime,arg0_parent):
    """Explicit allowlist for this observed native sandbox layout.

    The system read-only tree is allowed; this does not assert that every
    non-project path is unreadable. Unknown mounts deny the observation.
    """
    required={"/","/dev",str(source),str(scratch),"/proc"}
    seen=set()
    writable_scratch=0
    arg0_count=0
    for target,flags,fs in rows:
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
        elif Path(target).parent==scratch and Path(target).name in MASKS:
            if not ro or fs!="tmpfs":raise ValueError("SCRATCH_MASK")
        elif Path(target).parent==arg0_parent and re.fullmatch(r"codex-arg0[A-Za-z0-9]+",Path(target).name):
            if not ro or "nodev" not in flags:raise ValueError("RUNTIME_HELPER")
            arg0_count+=1
        else:raise ValueError("UNEXPECTED_MOUNT")
    if not required<=seen or writable_scratch!=1 or arg0_count>1:
        raise ValueError("MOUNT_COVERAGE")

def status_fields(raw,uid):
    fields={}
    for line in raw.splitlines():
        if ":" in line:
            key,value=line.split(":",1)
            if key in ("Uid","CapEff","NoNewPrivs","Seccomp"):
                if key in fields:raise ValueError("STATUS_DUPLICATE")
                fields[key]=value.strip()
    if (fields.get("Uid","").split()!=[str(uid)]*4 or fields.get("NoNewPrivs")!="1"
            or fields.get("Seccomp")!="2" or int(fields.get("CapEff","-1"),16)!=0):
        raise ValueError("PROCESS_PRIVILEGES")

def verify_cgroup(group):
    expected={"memory.max":"1073741824","pids.max":"64"}
    for name,value in expected.items():
        if read_limited(group/name).decode().strip()!=value:
            raise ValueError("CGROUP_LIMIT")
    quota,period=map(int,read_limited(group/"cpu.max").split())
    if not 0<quota<=period//5:raise ValueError("CPU_LIMIT")

# Deliberately inert: even an unsolicited resume cannot load a workload.
HELD_EXECUTOR = "import os, signal\nos.kill(os.getpid(), signal.SIGSTOP)\nraise SystemExit(75)\n"

def held_probe_argv(unit,project):
    """Build only a diagnostic command; no dispatch or grant."""
    if not owner.UNIT.fullmatch(unit) or project.parallel is not True or project.regression is not True:
        raise ValueError("HELD_PROBE_SCOPE")
    scratch=suite.scratch_path(unit)
    expected=["/usr/bin/python3","-I","-B","-c",regression.EXECUTOR,
              str(project.device),str(project.inode),unit,str(scratch)]
    argv=owner.sandbox_argv(unit,project,candidate=(regression.CASE,None))
    if argv[-len(expected):]!=expected or str(pinned_launcher.PATH) not in argv:
        raise ValueError("HELD_PROBE_ARGV")
    return argv[:-len(expected)]+expected[:4]+[HELD_EXECUTOR]+expected[5:]

def require_stopped(raw):
    states=[line.split(":",1)[1].strip().split() for line in raw.splitlines()
            if line.startswith("State:")]
    if len(states)!=1 or not states[0] or states[0][0]!="T":
        raise ValueError("PROBE_NOT_STOPPED")

def start_ticks(raw,pid):
    """Linux /proc/PID/stat field 22; comm can itself contain parentheses."""
    prefix=f"{pid} (".encode("ascii")
    left,separator,right=raw.rpartition(b") ")
    fields=right.split()
    if (not raw.startswith(prefix) or not separator or len(left)<len(prefix)
            or len(fields)<20 or len(fields[0])!=1 or not fields[19].isdigit()
            or len(fields[19])>20):
        raise ValueError("PROCESS_STAT")
    ticks=int(fields[19])
    if not prelaunch.integer(ticks,1):
        raise ValueError("PROCESS_START")
    return ticks


def check_pidfd(pid,fd):
    # A numeric PID is not a stable handle. The fd must still refer to the
    # expected live process in the observer's PID namespace.
    if select.select([fd],[],[],0)[0]:
        raise ValueError("PROCESS_EXITED")
    raw=read_limited(Path("/proc/self/fdinfo")/str(fd))
    values=[line.split(b":",1)[1].strip() for line in raw.splitlines()
            if line.startswith(b"Pid:")]
    if values!=[str(pid).encode("ascii")]:
        raise ValueError("PIDFD_BINDING")
    if select.select([fd],[],[],0)[0]:
        raise ValueError("PROCESS_EXITED")


def namespace_ids(proc):
    result=[]
    for name in NAMESPACES:
        target=os.readlink(proc/"ns"/name)
        match=re.fullmatch(re.escape(name)+r":\[([0-9]{1,20})\]",target)
        if match is None or not prelaunch.integer(int(match.group(1)),1):
            raise ValueError("NAMESPACE_ID")
        result.append(int(match.group(1)))
    return tuple(result)


def invocation_id(unit,scope):
    if not prelaunch.matches(prelaunch.UNIT,unit) or scope!=owner.scope(unit):
        raise ValueError("INVOCATION_SCOPE")
    result=owner.cgroup_command(owner.SYSTEMCTL,"--user","show",unit,
            "-pId","-pInvocationID","-pControlGroup","-pTransient")
    if result.returncode!=0 or len(result.stdout)>4096:
        raise ValueError("INVOCATION_READBACK")
    pairs=[line.split("=",1) for line in result.stdout.splitlines()]
    if any(len(pair)!=2 for pair in pairs):
        raise ValueError("INVOCATION_READBACK")
    props=dict(pairs)
    if (len(pairs)!=4 or set(props)!={"Id","InvocationID","ControlGroup","Transient"}
            or props["Id"]!=unit or props["ControlGroup"]!=scope
            or props["Transient"]!="yes"
            or not prelaunch.matches(prelaunch.REQUEST,props["InvocationID"])
            or props["InvocationID"]=="0"*32):
        raise ValueError("INVOCATION_BINDING")
    return props["InvocationID"]


def identity_sample(unit,proc,fd,group,scope,expected):
    """Read metadata for the exact existing diagnostic; never signal it."""
    pid=int(proc.name)
    if (not prelaunch.integer(pid,2) or proc!=Path("/proc")/str(pid)
            or scope!=owner.scope(unit) or group!=Path("/sys/fs/cgroup"+scope)):
        raise ValueError("IDENTITY_SCOPE")
    check_pidfd(pid,fd)
    first=group.lstat()
    if not stat.S_ISDIR(first.st_mode):
        raise ValueError("CGROUP_IDENTITY")
    invocation=invocation_id(unit,scope)
    if (read_limited(proc/"cmdline").rstrip(b"\0").split(b"\0")!=expected
            or read_limited(proc/"cgroup").decode().splitlines()!=["0::"+scope]
            or str(pid).encode("ascii") not in read_limited(group/"cgroup.procs").split()):
        raise ValueError("PROCESS_SCOPE")
    ticks=start_ticks(read_limited(proc/"stat"),pid)
    namespaces=namespace_ids(proc)
    after=group.lstat()
    if (not stat.S_ISDIR(after.st_mode) or (first.st_dev,first.st_ino)
            !=(after.st_dev,after.st_ino)):
        raise ValueError("CGROUP_CHANGED")
    check_pidfd(pid,fd)
    record=prelaunch.Process(invocation,pid,ticks,first.st_dev,first.st_ino,namespaces)
    if not record.valid():
        raise ValueError("PROCESS_IDENTITY")
    return record


def observe_held_identity(unit,project):
    """Observe the old inert diagnostic, with additional identity evidence.

    The pidfd is held through both samples and closed before return. The
    returned identity is diagnostic only; it is not a live process handle,
    a held-workload certificate or permission to resume any process.
    """
    if project.parallel is not True or project.regression is not True:
        raise ValueError("HELD_PROBE_SCOPE")
    return _observe(unit,project,held=True,include_identity=True)


def _absent(path):
    try:path.lstat()
    except FileNotFoundError:return True
    return False


class _HeldIdentitySession:
    """Private, read-only handle custody. Not an issuer or release mechanism."""

    def __init__(self,unit,project,fd,identity,report,boot,deadline):
        self._unit,self._project=unit,project
        self._fd,self._identity=fd,identity
        self._report=deepcopy(report)
        self._boot,self._deadline=boot,deadline
        self._invalid=False
        self._ended=False

    def _active(self):
        if self._fd is None or self._invalid or self._ended:
            raise ValueError("SESSION_RETIRED")
        if (owner.boot_id()!=self._boot
                or time.clock_gettime(time.CLOCK_BOOTTIME)>=self._deadline):
            raise ValueError("SESSION_EXPIRED")
        check_pidfd(self._identity.pid,self._fd)

    def recheck(self):
        """Re-run full isolation checks using the original live pidfd.

        Failure retires the review, but retains the handle until context exit
        so the caller can still independently observe cleanup. No retry.
        """
        try:
            self._active()
            report=_observe(self._unit,self._project,held=True,include_identity=True,
                            _bound=(self._fd,self._identity))
            self._active()
            if report!=self._report:
                raise ValueError("SESSION_OBSERVATION_CHANGED")
            return deepcopy(report)
        except BaseException:
            self._invalid=True
            raise

    def confirm_exit(self):
        """Read-only confirmation AFTER the existing owner stop path.

        No stop/resume/signal is issued here. An old PID's absence alone is
        not sufficient. Require the retained pidfd to indicate exit and the
        exact unit, cgroup and scratch to be absent. A retired review may
        still be reconciled, but cannot be reactivated.
        """
        if self._fd is None or self._ended or owner.boot_id()!=self._boot:
            raise ValueError("SESSION_RETIRED")
        self._invalid=True
        group=Path("/sys/fs/cgroup"+owner.scope(self._unit))
        scratch=suite.scratch_path(self._unit)
        props=owner.unit_props(self._unit)
        if (not select.select([self._fd],[],[],0)[0]
                or props.get("LoadState")!="not-found"
                or props.get("ActiveState")!="inactive"
                or props.get("ControlGroup") not in ("",None)
                or not _absent(group) or not _absent(scratch)
                or owner.unit_props(self._unit)!=props
                or not select.select([self._fd],[],[],0)[0]
                or not _absent(group) or not _absent(scratch)):
            raise ValueError("SESSION_EXIT_UNVERIFIED")
        self._ended=True
        return dict(mode="inert_exit_observation_only",cleanup_verified=True,
                    authorizes_execution=False,prelaunch_qualification=False)

    def _close(self):
        if self._fd is not None:
            fd,self._fd=self._fd,None
            os.close(fd)
        self._invalid=True


@contextmanager
def held_identity_session(unit,project):
    """Retain the exact inert probe's pidfd across checks and exit readback.

    Only the existing fixed stopped diagnostic is supported. A 30-second
    boottime deadline is a review bound, not an execution lease. The caller
    owns the existing unit cleanup; closing this context never signals it.
    """
    if project.parallel is not True or project.regression is not True:
        raise ValueError("HELD_PROBE_SCOPE")
    boot=owner.boot_id()
    deadline=time.clock_gettime(time.CLOCK_BOOTTIME)+prelaunch.MAX_AGE
    report,fd,identity=_observe(unit,project,held=True,include_identity=True,
                                _retain=True)
    session=None
    try:
        session=_HeldIdentitySession(unit,project,fd,identity,report,boot,deadline)
        session._active()
        yield session
    finally:
        if session is None:os.close(fd)
        else:session._close()


def observe(unit,project):
    return _observe(unit,project,held=False)

def observe_held(unit,project):
    """Inspect an inert stopped diagnostic, not a held real workload."""
    if project.parallel is not True or project.regression is not True:
        raise ValueError("HELD_PROBE_SCOPE")
    return _observe(unit,project,held=True)

def _observe(unit,project,*,held,include_identity=False,_retain=False,_bound=None):
    """Observe an exact already-running fixed workload in its own cgroup.

    Called by development diagnostics only. No queue entry, receipt,
    privilege transition, root operation, or action on the observed process.
    """
    if ((_retain or _bound is not None) and (not held or not include_identity
            or project.parallel is not True or (_retain and _bound is not None))):
        raise ValueError("SESSION_SCOPE")
    if not owner.UNIT.fullmatch(unit) or not project.regression:
        raise ValueError("OBSERVATION_SCOPE")
    if project.recheck()!=project:
        raise ValueError("SOURCE_DRIFT")
    uid=os.getuid()
    scope=owner.scope(unit)
    group=Path("/sys/fs/cgroup"+scope)
    scratch=suite.scratch_path(unit)
    runtime=(pinned_launcher.verify() if project.parallel else owner.CODEX.resolve(strict=True)).parent
    arg0_parent=Path.home()/".codex/tmp/arg0-linux"
    expected=[b"/usr/bin/python3",b"-I",b"-B",b"-c",(HELD_EXECUTOR if held else regression.EXECUTOR).encode(),
              str(project.device).encode(),str(project.inode).encode(),unit.encode(),str(scratch).encode()]
    start=time.monotonic()
    p=owner.unit_props(unit)
    owner.bound_unit(unit,p)
    if p.get("ActiveState")!="active" or p.get("SubState")!="running":
        raise ValueError("UNIT_NOT_RUNNING")
    verify_cgroup(group)
    pids=read_limited(group/"cgroup.procs").split()
    if not 0<len(pids)<=MAX_PIDS:raise ValueError("CGROUP_PIDS")
    matches=[]
    for n in pids:
        pid=int(n)
        if pid<=1:raise ValueError("PID")
        proc=Path("/proc")/str(pid)
        try:
            if read_limited(proc/"cmdline").rstrip(b"\0").split(b"\0")==expected:
                matches.append(pid)
        except FileNotFoundError:continue
    if len(matches)!=1:raise ValueError("EXACT_WORKLOAD_NOT_RUNNING")
    proc=Path("/proc")/str(matches[0])
    if _bound is not None:
        fd,original_identity=_bound
        if matches[0]!=original_identity.pid:
            raise ValueError("SESSION_PID_CHANGED")
        check_pidfd(original_identity.pid,fd)
    else:
        fd=os.pidfd_open(matches[0])
    transferred=False
    try:
        first_identity=identity_sample(unit,proc,fd,group,scope,expected) if include_identity else None
        if _bound is not None and first_identity!=original_identity:
            raise ValueError("SESSION_IDENTITY_CHANGED")
        # Re-read identity after opening the pidfd.
        if read_limited(proc/"cmdline").rstrip(b"\0").split(b"\0")!=expected:
            raise ValueError("PROCESS_CHANGED")
        if read_limited(proc/"cgroup").decode().splitlines()!=["0::"+scope]:
            raise ValueError("PROCESS_SCOPE")
        status=read_limited(proc/"status").decode()
        status_fields(status,uid)
        if held:require_stopped(status)
        namespaces={name:os.readlink(proc/"ns"/name) for name in NAMESPACES}
        if any(value==os.readlink("/proc/self/ns/"+name) for name,value in namespaces.items()):
            raise ValueError("NAMESPACE_SHARED")
        mounts=read_limited(proc/"mountinfo").decode()
        assess_mounts(mount_records(mounts),project.root,scratch,runtime,arg0_parent)
        source=proc/"root"/str(project.root).lstrip("/")
        if ((source.stat().st_dev,source.stat().st_ino)!=(project.device,project.inode)
                or not os.statvfs(source).f_flag&os.ST_RDONLY):
            raise ValueError("SOURCE_IDENTITY")
        dev=proc/"root/dev"
        # Metadata only; do not open any character/block devices.
        if any(stat.S_ISBLK(path.lstat().st_mode) for path in dev.rglob("*")) or os.path.lexists(dev/"kmsg"):
            raise ValueError("DEVICE_EXPOSURE")
        if select.select([fd],[],[],0)[0] or read_limited(proc/"mountinfo").decode()!=mounts:
            raise ValueError("PROCESS_CHANGED")
        if any(os.readlink(proc/"ns"/name)!=value for name,value in namespaces.items()):
            raise ValueError("NAMESPACE_CHANGED")
        verify_cgroup(group)
        if owner.unit_props(unit)!=p or time.monotonic()-start>2:
            raise ValueError("OBSERVATION_CHANGED_OR_SLOW")
        if held:
            if read_limited(proc/"cmdline").rstrip(b"\0").split(b"\0")!=expected:
                raise ValueError("PROCESS_CHANGED")
            if read_limited(proc/"cgroup").decode().splitlines()!=["0::"+scope]:
                raise ValueError("PROCESS_SCOPE")
            status=read_limited(proc/"status").decode()
            status_fields(status,uid)
            require_stopped(status)
            if select.select([fd],[],[],0)[0] or time.monotonic()-start>2:
                raise ValueError("OBSERVATION_CHANGED_OR_SLOW")
        if include_identity:
            if identity_sample(unit,proc,fd,group,scope,expected)!=first_identity:
                raise ValueError("PROCESS_IDENTITY_CHANGED")
            final_status=read_limited(proc/"status").decode()
            status_fields(final_status,uid)
            require_stopped(final_status)
            check_pidfd(first_identity.pid,fd)
            if time.monotonic()-start>2:
                raise ValueError("OBSERVATION_CHANGED_OR_SLOW")
        report=dict(mode="held_probe_observation_only" if held else "observation_only",
                    exact_running_workload=not held,
                    mount_allowlist_matches=True,private_devices=True,
                    separate_namespaces=True,no_effective_privileges=True,
                    source_readonly=True,resource_limits_verified=True,
                    authorizes_execution=False,prelaunch_qualification=False,
                    **({"held_inert_probe":True} if held else {}),
                    **({"process_identity":asdict(first_identity)} if include_identity else {}))
        if _retain:
            transferred=True
            return report,fd,first_identity
        return report
    finally:
        if _bound is None and not transferred:os.close(fd)
