"""Opt-in owner-only project policy and supervised local check.

Only the trusted owner builds the sandbox command. The wire format carries
neither commands nor app-server method names, paths or policy overrides.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import select
import sqlite3
import stat
import subprocess
import threading
import time

import project_test_suite as suite
import project_regression as regression
import project_host_evidence as host_evidence
import project_pinned_launcher as pinned_launcher
import project_resource_gate as resource_gate
import resource_tick_lock as tick_lock
import project_schedule as schedule_plan
import project_schedule_owner as scheduler
from routine_policy import Action, Decision, OwnerState, Routine, decide, boot_id, decode

KIND = "project_development_check_v1"
ORIGIN = "project_development"
CONFIG = "project-development.json"
NATIVE_PERMISSION_PROJECT = "native-gemini-development"
CODEX = Path.home() / ".codex/packages/app-server-daemon/current/bin/codex"
SYSTEMCTL = "/usr/bin/systemctl"
SYSTEMD_RUN = "/usr/bin/systemd-run"
PROJECT = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
REQUEST = re.compile(r"[0-9a-f]{32}\Z")
UNIT = re.compile(r"jotasks-project-[0-9a-f]{32}\.service\Z")
FIXED_TEST = "fixed-software-test-v1"
FIXED_TEST_CODE = """\
import hashlib
import json
import os
import sys

directory = os.stat(".")
expected_directory = tuple(map(int, sys.argv[1:]))
if os.geteuid() == 0 or (directory.st_dev, directory.st_ino) != expected_directory:
    raise SystemExit(1)
sample = json.loads('{"payload":"abc","version":1}')
if json.dumps(sample, sort_keys=True, separators=(",", ":")) != '{"payload":"abc","version":1}':
    raise SystemExit(1)
if hashlib.sha256(sample["payload"].encode()).hexdigest() != (
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
):
    raise SystemExit(1)
"""


def require(condition, code):
    if not condition:
        raise ValueError(code)


def credential_hash(token):
    require(type(token) is str and DIGEST.fullmatch(token), "AUTHORITY")
    return hashlib.sha256(bytes.fromhex(token)).hexdigest()


@dataclass(frozen=True)
class Project:
    root: Path
    device: int
    inode: int
    fixed_test: bool = False
    repeatable: bool = False
    regression: bool = False
    schedule: tuple | None = None
    parallel: bool = False

    @classmethod
    def inspect(cls, raw, *, fixed_test=False, repeatable=False, regression_test=False, schedule=None, parallel=False):
        require(type(raw) is str and 1 <= len(raw) <= 4096, "ROOT")
        path = Path(raw)
        require(path.is_absolute() and path == path.resolve(strict=True)
                and path != Path.home() and not path.is_relative_to("/etc")
                and not path.is_relative_to("/run"), "ROOT")
        info = path.stat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                and not info.st_mode & 0o022, "ROOT")
        if regression_test:
            require(fixed_test and not repeatable, "REGRESSION_PROFILE")
            regression.verify_tree(path)
        require(schedule is None or (regression_test and type(schedule) is tuple and len(schedule)==2
                and schedule_plan.Schedule('scope',1,'0'*64,*schedule).valid()), 'SCHEDULE_SCOPE')
        require(type(parallel) is bool and (not parallel or (regression_test and schedule is not None)),
                "PARALLEL_SCOPE")
        return cls(path, info.st_dev, info.st_ino, fixed_test, repeatable, regression_test, schedule, parallel)

    def recheck(self):
        return self.inspect(str(self.root), fixed_test=self.fixed_test, repeatable=self.repeatable,
                            regression_test=self.regression, schedule=self.schedule, parallel=self.parallel)

    def test_argv(self):
        return ["/usr/bin/python3", "-I", "-B", "-c", FIXED_TEST_CODE,
                str(self.device), str(self.inode)]

    def digest(self):
        bind = ["local-check-v1", str(self.root), self.device, self.inode]
        if self.repeatable:
            bind = [suite.PROFILE, str(self.root), self.device, self.inode,
                    suite.EXECUTOR, suite.CANDIDATES, suite.QUEUE_LIMIT, suite.RUNTIME_SECONDS]
        elif self.regression:
            bind = [regression.PROFILE, str(self.root), self.device, self.inode,
                    regression.SOURCE_HEAD, regression.SOURCE_DIGEST, regression.EXECUTOR,
                    regression.LIMITS, suite.QUEUE_LIMIT, suite.RUNTIME_SECONDS, resource_gate.binding()]
        elif self.fixed_test:
            bind = [FIXED_TEST, str(self.root), self.device, self.inode, self.test_argv()]
        if self.schedule is not None:
            bind.extend([scheduler.PROFILE, schedule_plan.PROFILE, self.schedule,
                         schedule_plan.INTERVAL, schedule_plan.MAX_EVIDENCE_AGE, scheduler.host_evidence.SCHEMA])
        if self.parallel:
            bind.extend([scheduler.scoped_evidence.PROFILE,scheduler.scoped_evidence.SCHEMA,
                         scheduler.scoped_evidence.MAX_AGE,pinned_launcher.binding(),tick_lock.PROFILE,tick_lock.BUSY_WAIT_SECONDS])
        return hashlib.sha256(json.dumps(
            bind, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Configuration:
    projects: dict
    submit: str = field(repr=False)
    operator: str = field(repr=False)
    mobile_operator: str | None = field(default=None, repr=False)
    mobile_projects: frozenset = field(default_factory=frozenset)


def load_config(directory, *, db_path):
    path = directory / CONFIG
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        parent, info = directory.lstat(), os.fstat(stream.fileno())
        require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.geteuid()
                and not parent.st_mode & 0o077 and stat.S_ISREG(info.st_mode)
                and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600
                and info.st_nlink == 1, "CONFIG_METADATA")
        raw = stream.read(16385)
    require(0 < len(raw) <= 16384, "CONFIG_SIZE")
    obj = decode(raw)
    fields = {"projects", "submit_sha256", "operator_sha256"}
    mobile_fields = {"mobile_operator_sha256", "mobile_projects"}
    require(type(obj) is dict and obj.keys() in (fields, fields | mobile_fields),
            "CONFIG_FIELDS")
    submit, operator = obj["submit_sha256"], obj["operator_sha256"]
    authorities = [submit, operator]
    if "mobile_operator_sha256" in obj:
        authorities.append(obj["mobile_operator_sha256"])
    require(all(type(key) is str and DIGEST.fullmatch(key) for key in authorities)
            and len(set(authorities)) == len(authorities), "AUTHORITY")
    require(type(obj["projects"]) is dict and 1 <= len(obj["projects"]) <= 24, "PROJECTS")
    projects = {}
    outside = (directory.resolve(), db_path.parent.resolve(), Path.home() / ".codex")
    for key, raw_root in obj["projects"].items():
        require(PROJECT.fullmatch(key) and key != NATIVE_PERMISSION_PROJECT, "PROJECT_ID")
        fixed_test = type(raw_root) is dict
        repeatable = regression_test = False
        schedule = None
        parallel = False
        if fixed_test:
            require(raw_root.keys() in ({"root", "routine"}, {"root", "routine", "schedule"}), "ROUTINE")
            if raw_root["routine"] in (scheduler.PROFILE,scheduler.scoped_evidence.PROFILE):
                parallel = raw_root["routine"] == scheduler.scoped_evidence.PROFILE
                raw_schedule = raw_root.get("schedule")
                require(type(raw_schedule) is dict and raw_schedule.keys()=={"begins","slots"}, "SCHEDULE_FIELDS")
                schedule = (raw_schedule["begins"], raw_schedule["slots"])
            else:
                require(raw_root.keys()=={"root","routine"} and raw_root["routine"] in
                        (FIXED_TEST,suite.PROFILE,regression.PROFILE), "ROUTINE")
            repeatable = raw_root["routine"] == suite.PROFILE
            regression_test = raw_root["routine"] in (regression.PROFILE,scheduler.PROFILE,scheduler.scoped_evidence.PROFILE)
            raw_root = raw_root["root"]
        project = Project.inspect(raw_root, fixed_test=fixed_test, repeatable=repeatable,
                                  regression_test=regression_test, schedule=schedule, parallel=parallel)
        require(all(not project.root.is_relative_to(other) and not other.is_relative_to(project.root)
                    for other in (*outside, *(p.root for p in projects.values()))), "ROOT_OVERLAP")
        projects[key] = project
    mobile = obj.get("mobile_projects", [])
    require(type(mobile) is list and len(mobile) <= len(projects)
            and all(type(key) is str and key in projects and projects[key].fixed_test
                    and projects[key].schedule is None for key in mobile)
            and len(set(mobile)) == len(mobile), "MOBILE_PROJECTS")
    return Configuration(projects, submit, operator, obj.get("mobile_operator_sha256"), frozenset(mobile))


def create_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS project_development_permissions(
        project TEXT PRIMARY KEY, generation INTEGER NOT NULL, active INTEGER NOT NULL,
        policy TEXT NOT NULL, revoke_pending INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS project_development_jobs(
        job_id INTEGER PRIMARY KEY, project TEXT NOT NULL, generation INTEGER NOT NULL,
        policy TEXT NOT NULL, unit TEXT, boot TEXT)""")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(project_development_jobs)")}
    for name, kind in (("case_name", "TEXT"), ("input_value", "INTEGER"), ("retry_id", "TEXT")):
        if name not in columns:
            conn.execute(f"ALTER TABLE project_development_jobs ADD COLUMN {name} {kind}")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS project_development_retry_id
                    ON project_development_jobs(retry_id) WHERE retry_id IS NOT NULL""")
    conn.execute("""CREATE TABLE IF NOT EXISTS project_development_audit(
        id INTEGER PRIMARY KEY, job_id INTEGER, project TEXT NOT NULL,
        generation INTEGER NOT NULL, policy TEXT NOT NULL, event TEXT NOT NULL,
        outcome TEXT NOT NULL, happened_at TEXT NOT NULL)""")


@contextmanager
def transaction(db):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def audit(conn, now, project, generation, policy, event, outcome, job_id=None):
    conn.execute("""INSERT INTO project_development_audit
                    (job_id,project,generation,policy,event,outcome,happened_at)
                    VALUES (?,?,?,?,?,?,?)""", (job_id, project, generation, policy, event, outcome, now()))


def project_state(conn, project):
    row = conn.execute("""SELECT generation,active,policy FROM project_development_permissions
                          WHERE project=?""", (project,)).fetchone()
    return tuple(row) if row else (0, 0, "")


def lock_project(conn, project, generation, policy, *, revoke_pending=0):
    conn.execute("""INSERT INTO project_development_permissions VALUES (?,?,0,?,?)
                    ON CONFLICT(project) DO UPDATE SET generation=excluded.generation,
                    active=0,policy=excluded.policy,revoke_pending=excluded.revoke_pending""",
                 (project, generation, policy, revoke_pending))


def clear_pending_revoke(conn, key):
    conn.execute("UPDATE project_development_permissions SET revoke_pending=0 WHERE project=?", (key,))


def finish(conn, now, job_id, status, code):
    conn.execute("""UPDATE jobs SET status=?,last_outcome=?,finished=?,result=?
                    WHERE id=? AND kind=? AND origin=?""", (status, status, now(), code, job_id, KIND, ORIGIN))


def cancel_queued(conn, now, project):
    rows = conn.execute("""SELECT j.id,p.generation,p.policy FROM jobs j
                       JOIN project_development_jobs p ON p.job_id=j.id
                       WHERE p.project=? AND j.kind=? AND j.status='queued'""",
                       (project, KIND)).fetchall()
    for job_id, generation, policy in rows:
        audit(conn, now, project, generation, policy, "result", "revoked_before_start", job_id)
        finish(conn, now, job_id, "cancelled", "REVOKED_BEFORE_START")


def cgroup_command(*args):
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
    return subprocess.run(args, env=env, cwd="/", stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=7, check=False)


def unit_props(unit):
    require(type(unit) is str and UNIT.fullmatch(unit), "UNIT")
    result = cgroup_command(SYSTEMCTL, "--user", "show", unit, "-pLoadState", "-pActiveState",
                           "-pSubState", "-pDescription", "-pControlGroup", "-pTransient", "-pResult")
    require(result.returncode == 0, "UNIT_READBACK")
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


def scope(unit):
    uid = os.getuid()
    return f"/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/{unit}"


def bound_unit(unit, props):
    require(props.get("Description") == unit and props.get("Transient") == "yes"
            and props.get("ControlGroup") in ("", scope(unit)), "UNIT_SCOPE")


def _path_absent(path):
    """Only a successful lstat or ENOENT can settle absence.

    Path.exists/lexists can hide access errors, and a dangling symlink is
    still a residual entry. Unknown evidence must not retire an intent.
    """
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def _empty_unit(unit, props, group, scratch, *, allow_failed=False):
    if props.get("LoadState") == "not-found":
        require(props.get("ActiveState") == "inactive", "STOP_READBACK")
    else:
        require(props.get("LoadState") == "loaded", "STOP_READBACK")
        bound_unit(unit, props)
        require(props.get("ActiveState") in (("inactive", "failed") if allow_failed
                                            else ("inactive",)), "STOP_READBACK")
    # Missing is not the same as an explicitly empty systemd property.
    require(props.get("ControlGroup") == "", "STOP_READBACK")
    require(_path_absent(group), "ORPHAN_GROUP")
    require(_path_absent(scratch), "ORPHAN_SCRATCH")


def stop_unit(unit):
    """Only the pre-reserved transient unit may be stopped. Verify independent exit."""
    props = unit_props(unit)
    group = Path("/sys/fs/cgroup" + scope(unit))
    scratch = suite.scratch_path(unit)
    if props.get("LoadState") == "not-found":
        _empty_unit(unit, props, group, scratch)
        # Re-read after the filesystem checks. A reappearing unit or changed
        # properties are uncertainty, not grounds to stop a different unit.
        current = unit_props(unit)
        require(current == props, "STOP_READBACK")
        _empty_unit(unit, current, group, scratch)
        return
    require(props.get("LoadState") == "loaded", "UNIT_SCOPE")
    bound_unit(unit, props)
    fds = []
    try:
        if not _path_absent(group):
            require(stat.S_ISDIR(group.lstat().st_mode), "UNIT_SCOPE")
            for pid in map(int, (group / "cgroup.procs").read_text().split()):
                try:
                    fd = os.pidfd_open(pid)
                except ProcessLookupError:
                    continue
                fds.append(fd)
                try:
                    current = Path(f"/proc/{pid}/cgroup").read_text()
                except FileNotFoundError:
                    require(select.select([fd], [], [], 0)[0], "PID_RACE")
                    continue
                require(f"0::{scope(unit)}" in current.splitlines(), "PID_SCOPE")
        require(cgroup_command(SYSTEMCTL, "--user", "stop", unit).returncode == 0, "UNIT_STOP")
        after = unit_props(unit)
        _empty_unit(unit, after, group, scratch, allow_failed=True)
        require(all(select.select([fd], [], [], 0)[0] for fd in fds), "STOP_READBACK")
        # A failed transient unit can retain its failure metadata after stop.
        # Clear only this exact, independently empty unit. The caller has
        # already observed the failed workload; this is not a success verdict.
        if after.get("ActiveState") == "failed":
            require(cgroup_command(SYSTEMCTL, "--user", "reset-failed", unit).returncode == 0,
                    "UNIT_RESET_FAILED")
            after = unit_props(unit)
            _empty_unit(unit, after, group, scratch)
    finally:
        for fd in fds:
            os.close(fd)


def sandbox_argv(unit, project, *, candidate=None, retry=None):
    current = project.recheck()
    require(current == project, "PROJECT_DRIFT")
    resources = []
    scratch_rule = ""
    runtime_seconds = 60
    if project.repeatable:
        case, value = candidate
        scratch = suite.scratch_path(unit)
        require(not os.path.lexists(scratch), "SCRATCH_COLLISION")
        resources = [f"-pRuntimeDirectory={scratch.name}", "-pRuntimeDirectoryMode=0700", "-pUMask=0077"]
        runtime_seconds = suite.RUNTIME_SECONDS
        scratch_rule = f'{json.dumps(str(scratch))}="write",'
        workload_argv = ["/usr/bin/python3", "-I", "-B", "-c", suite.EXECUTOR,
                         str(project.device), str(project.inode), case, str(value), unit, retry or "", str(scratch)]
    elif project.regression:
        require(candidate == (regression.CASE, None) and retry is None, "REGRESSION_SCOPE")
        scratch = suite.scratch_path(unit)
        require(not os.path.lexists(scratch), "SCRATCH_COLLISION")
        resources = [f"-pRuntimeDirectory={scratch.name}", "-pRuntimeDirectoryMode=0700",
                     "-pUMask=0077", *regression.LIMITS]
        scratch_rule = f'{json.dumps(str(scratch))}="write",'
        workload_argv = ["/usr/bin/python3", "-I", "-B", "-c", regression.EXECUTOR,
                         str(project.device), str(project.inode), unit, str(scratch)]
    elif project.fixed_test:
        workload_argv = project.test_argv()
    else:
        workload = project.root / "project-check.py"
        info = workload.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1, "WORKLOAD")
        workload_argv = ["/usr/bin/python3", "-I", "-B", str(workload)]
    binary = pinned_launcher.verify() if project.parallel else CODEX.resolve(strict=True)
    info = binary.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.getuid())
            and not info.st_mode & 0o022, "CODEX_BINARY")
    root = json.dumps(str(project.root))
    runtime = json.dumps(str(binary.parent))
    profile = "permissions.jo-owner-check"
    worktree_access = "read" if project.fixed_test else "write"
    permissions = (f'{profile}.filesystem={{"glob_scan_max_depth"=8,":root"="deny",":minimal"="read",{runtime}="read",'
                   f'{scratch_rule}'
                   f'{root}={{"."="{worktree_access}",".git"="read",".agents"="read",".codex"="read",'
                   '".env"="deny","**/.env"="deny","**/.env.*"="deny","**/*.env"="deny",'
                   '".aws/**"="deny",".ssh/**"="deny"}}')
    return [SYSTEMD_RUN, "--user", "--quiet", f"--unit={unit}", f"--description={unit}",
            "--slice=app.slice", "-pType=exec", "-pRemainAfterExit=yes", "-pKillMode=control-group",
            "-pTimeoutStopSec=2s", f"-pRuntimeMaxSec={runtime_seconds}s", "-pDelegate=no", "-pNoNewPrivileges=yes",
            "-pStandardOutput=null", "-pStandardError=null", *resources, f"--working-directory={project.root}",
            "/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "LANG=C.UTF-8",
            str(binary), "sandbox", "-c", 'approval_policy="never"', "-c", permissions,
            "-c", f"{profile}.network.enabled=false", "-P", "jo-owner-check",
            "-C", str(project.root), "--", *workload_argv]


def defer_resources(conn, now, key, generation, policy, job_id, reasons, clock):
    reason = "+".join(reasons)
    last = conn.execute("""SELECT outcome FROM project_development_audit
        WHERE job_id=? AND event='resource_defer' ORDER BY id DESC LIMIT 1""",
        (job_id,)).fetchone()
    if last is None or last[0] != reason:
        audit(conn, now, key, generation, policy, "resource_defer", reason, job_id)
    delay = (tick_lock.BUSY_WAIT_SECONDS if reasons == ("JODATA_TICK_BUSY",)
             else resource_gate.WAIT_SECONDS)
    conn.execute("UPDATE jobs SET due=? WHERE id=? AND status='queued'",
                 (clock + delay, job_id))


class Owner:
    def __init__(self, configuration, db, now):
        self.configuration = configuration
        self.db, self.now = db, now
        self.boot = boot_id()
        self.lock = threading.RLock()
        self.audit_blocked = False
        self.active = {}

    def close(self):
        with self.lock:
            for unit in tuple(self.active.values()):
                stop_unit(unit)

    def fixed_test_allowed(self, key, project, generation, binding, permission, *, eligible_job):
        try:
            current = project.recheck()
        except (OSError, ValueError):
            return False
        active_generation, active, active_binding = permission
        reviewed = Routine(key, Action.TEST, active_generation, active_binding)
        state = OwnerState(
            observed=Routine(key, Action.TEST, generation, binding),
            grant_active=active == 1,
            audit_available=not self.audit_blocked,
            eligible_job=eligible_job and project == current and current.digest() == binding
            and os.geteuid() != 0,
            # The fixed argv has no hardware or network operation.
            zero_cost=True,
            hardware_action_none=True,
        )
        return decide(reviewed, state) is Decision.ELIGIBLE

    def handle(self, envelope):
        require(type(envelope) is dict and envelope.keys() == {"action", "credential", "request"}
                and envelope["action"] == "project_development", "ENVELOPE")
        msg = envelope["request"]
        require(type(msg) is dict and type(msg.get("op")) is str, "FIELDS")
        op = msg["op"]
        mobile = op in ("mobile_list", "mobile_activate", "mobile_revoke")
        match = self.configuration.mobile_operator if mobile else (
            self.configuration.submit if op == "queue" else self.configuration.operator)
        token = envelope["credential"]
        authorized = (match is not None and type(token) is str and DIGEST.fullmatch(token)
                      and hmac.compare_digest(credential_hash(token), match))
        if op == "mobile_list":
            require(authorized and msg.keys() == {"op"}, "AUTHORITY")
            return self.mobile_permissions()
        key = msg.get("project")
        require(type(key) is str, "FIELDS")
        require(PROJECT.fullmatch(key), "PROJECT")
        project = self.configuration.projects.get(key)
        require(project is not None, "PROJECT")
        with self.lock:
            try:
                if not authorized:
                    with transaction(self.db) as conn:
                        generation, _, _ = project_state(conn, key)
                        audit(conn, self.now, key, generation, project.digest(), "decision", "authority_denied")
                    raise ValueError("AUTHORITY")
                if op == "queue":
                    return self.admit(key, project, msg)
                fields = {"op", "project", "generation"}
                if mobile:
                    require(key in self.configuration.mobile_projects and project.fixed_test
                            and msg.get("policy") == project.digest(), "MOBILE_SCOPE")
                    fields.add("policy")
                    op = op.removeprefix("mobile_")
                require(op in ("activate", "revoke") and msg.keys() == fields
                        and type(msg["generation"]) is int and msg["generation"] >= 0, "FIELDS")
                return {"generation": self.set_permission(key, project, op, msg["generation"], mobile=mobile)}
            except sqlite3.Error:
                self.fail_audit()
                raise

    def mobile_permissions(self):
        """Only opted-in routine descriptions leave the Owner, never a worktree path."""
        with self.lock:
            with self.db() as conn:
                result = []
                for key in sorted(self.configuration.mobile_projects):
                    project = self.configuration.projects[key]
                    generation, active, _ = project_state(conn, key)
                    result.append({"project": key, "generation": generation, "active": bool(active),
                                   "policy": project.digest(),
                                   "routine": (suite.PROFILE if project.repeatable else
                                               regression.PROFILE if project.regression else FIXED_TEST)})
        return {"projects": result}

    def admit(self, key, project, msg):
        denial = None
        job_id = None
        with transaction(self.db) as conn:
            permission = project_state(conn, key)
            generation, allowed, binding = permission
            fields = {"op", "project", "request_id"}
            case, value = msg.get("case"), msg.get("value")
            if project.repeatable:
                fields |= {"case", "value"}
            if project.schedule is not None:
                denial = 'scheduled_only'
            elif (msg.keys() != fields or type(msg.get("request_id")) is not str
                    or not REQUEST.fullmatch(msg["request_id"])
                    or (project.repeatable and not suite.known_candidate(case, value))):
                denial = "policy_fields"
            elif project.fixed_test:
                if not self.fixed_test_allowed(
                    key, project, generation, binding, permission, eligible_job=True
                ):
                    denial = "routine_denied"
            elif self.audit_blocked or not allowed or binding != project.digest():
                denial = "project_inactive"
            if denial is None:
                source = ORIGIN + ":" + msg["request_id"]
                old = conn.execute("SELECT id FROM jobs WHERE source_ref=?", (source,)).fetchone()
                if old:
                    denial = "request_consumed"
                elif (project.repeatable or project.regression) and conn.execute(
                    """SELECT count(*) FROM project_development_jobs p JOIN jobs j ON p.job_id=j.id
                       WHERE p.project=? AND j.status IN ('queued','running','paused')""", (key,)
                ).fetchone()[0] >= suite.QUEUE_LIMIT:
                    denial = "routine_queue_limit"
                else:
                    if project.regression:
                        case, value = regression.CASE, None
                    job_id = conn.execute("""INSERT INTO jobs(kind,title,origin,source_ref,created)
                                   VALUES(?,?,?,?,?)""", (KIND, "Lokale Projektprüfung", ORIGIN,
                                                          source, self.now())).lastrowid
                    conn.execute("""INSERT INTO project_development_jobs
                                     (job_id,project,generation,policy,case_name,input_value)
                                     VALUES(?,?,?,?,?,?)""",
                                 (job_id, key, generation, binding, case, value))
            audit(conn, self.now, key, generation, project.digest(), "decision", denial or "allowed", job_id)
        require(denial is None, "DENIED")
        return {"job_id": job_id}

    def schedule_tick(self):
        if self.configuration is None or self.audit_blocked or not any(
                p.schedule is not None for p in self.configuration.projects.values()):
            return None
        with self.lock:
            try:
                with transaction(self.db) as conn:
                    for key, project in sorted(self.configuration.projects.items()):
                        if project.schedule is not None:
                            job = scheduler.tick(conn,self,key,project,project_state(conn,key),
                                audit=audit,kind=KIND,origin=ORIGIN,case=regression.CASE)
                            if job is not None:
                                return job
            except sqlite3.Error:
                self.fail_audit()
                raise
        return None

    def set_permission(self, key, project, op, requested, *, mobile=False):
        policy = project.digest()
        audit_error = None
        outcome = "mobile_recorded" if mobile else "recorded"
        with transaction(self.db) as conn:
            generation, active, _ = project_state(conn, key)
            require(generation == requested, "STALE_GENERATION")
            generation += 1
            if op == "activate":
                if project.schedule is not None:
                    clock = scheduler.now_epoch()
                    schedule = scheduler.schedule_for(key,project,generation,policy)
                    require(schedule.valid() and clock < schedule.begins+schedule.slots*schedule_plan.INTERVAL
                            and scheduler.admission_evidence(key,project,generation,policy,clock) is not None, "SCHEDULE_HOST_EVIDENCE")
                pending = conn.execute("SELECT revoke_pending FROM project_development_permissions WHERE project=?",
                                       (key,)).fetchone()
                require(not self.audit_blocked and not active and not (pending and pending[0])
                        and project.recheck() == project
                        and (not project.fixed_test or os.geteuid() != 0)
                        and not self.unresolved(conn, key), "CUSTODY")
                conn.execute("""INSERT INTO project_development_permissions VALUES(?,?,1,?,0)
                        ON CONFLICT(project) DO UPDATE SET generation=excluded.generation,
                        active=1,policy=excluded.policy""", (key, generation, policy))
                audit(conn, self.now, key, generation, policy, op, outcome)
            else:
                # Commit the denial even if only the audit sink has failed.
                # Startup reconciliation must materialize the missing receipt.
                lock_project(conn, key, generation, policy, revoke_pending=1)
                conn.execute("SAVEPOINT revoke_audit")
                try:
                    cancel_queued(conn, self.now, key)
                    audit(conn, self.now, key, generation, policy, "revoke", outcome)
                    clear_pending_revoke(conn, key)
                except sqlite3.Error as exc:
                    conn.execute("ROLLBACK TO revoke_audit")
                    audit_error = exc
                conn.execute("RELEASE revoke_audit")
        if op == "revoke":
            self.stop_project(key)
        if audit_error is not None:
            raise audit_error
        return generation

    def fail_audit(self):
        self.audit_blocked = True
        self.close()

    @staticmethod
    def unresolved(conn, key):
        return conn.execute("""SELECT 1 FROM project_development_jobs p JOIN jobs j ON j.id=p.job_id
                       WHERE p.project=? AND p.unit IS NOT NULL
                       AND (j.status='running' OR j.status='paused')""", (key,)).fetchone()

    def stop_project(self, key):
        with self.db() as conn:
            units = conn.execute("""SELECT p.unit,p.boot FROM project_development_jobs p JOIN jobs j
                                ON j.id=p.job_id WHERE p.project=? AND p.unit IS NOT NULL
                                AND j.status IN ('running','paused')""", (key,)).fetchall()
        for unit, boot in units:
            if boot == self.boot:
                stop_unit(unit)

    def _parallel_start_check(self, job_id, key, generation, policy, unit, argv, *, coordination=None):
        """Post-reservation, pre-dispatch recheck of the exact scoped intent.

        No new authority: the existing independent receipt is mandatory.
        Once a launch intent was committed, denial consumes that intent,
        never silently requeues or replays it.
        """
        project = self.configuration.projects.get(key)
        with transaction(self.db) as conn:
            row = conn.execute("""SELECT j.status,j.attempts,j.source_ref,
                p.project,p.generation,p.policy,p.unit,p.boot,p.case_name,p.input_value
                FROM jobs j JOIN project_development_jobs p ON p.job_id=j.id
                WHERE j.id=? AND j.kind=? AND j.origin=?""",
                (job_id,KIND,ORIGIN)).fetchone()
            expected = ("running",1,key,generation,policy,unit,self.boot,regression.CASE,None)
            if row is None or tuple(row[:2])+tuple(row[3:])!=expected:
                raise ValueError("START_INTENT_DRIFT")
            try:
                allowed=(project is not None and project.parallel
                    and self.fixed_test_allowed(key,project,generation,policy,
                        project_state(conn,key),eligible_job=True)
                    and boot_id()==self.boot
                    and scheduler.claim_status(conn,key,project,generation,policy,row[2],
                        scheduler.now_epoch())=="eligible"
                    and not resource_gate.reasons()
                    and type(argv) is list
                    and argv==sandbox_argv(unit,project,candidate=(regression.CASE,None))
                    and scheduler.claim_status(conn,key,project,generation,policy,row[2],
                        scheduler.now_epoch())=="eligible"
                    and not resource_gate.reasons()
                    and (coordination is None or coordination.ready()))
            except (OSError,ValueError,TypeError):
                allowed=False
            if allowed:
                audit(conn,self.now,key,generation,policy,"decision","parallel_start_rechecked",job_id)
                return True
            # Verify custody before retiring the exact committed intent.
            stop_unit(unit)
            audit(conn,self.now,key,generation,policy,"decision","parallel_start_denied",job_id)
            audit(conn,self.now,key,generation,policy,"stop_confirmed","cancelled",job_id)
            finish(conn,self.now,job_id,"cancelled","PARALLEL_START_DENIED")
            return False

    def run(self, job_id):
        with tick_lock.TickWindow() as coordination:
            self._run(job_id, coordination)

    def _run(self, job_id, coordination):
        with self.lock:
            try:
                started = self.claim(job_id, coordination=coordination)
            except sqlite3.Error:
                self.fail_audit()
                raise
            if started is None:
                return
            key, generation, policy, unit, argv = started
            self.active[job_id] = unit
            try:
                project = self.configuration.projects.get(key)
                if project is not None and project.parallel:
                    if not self._parallel_start_check(job_id,key,generation,policy,unit,argv,coordination=coordination):
                        self.active.pop(job_id,None)
                        return
                require(cgroup_command(*argv).returncode == 0, "UNIT_START")
            except Exception:
                try:
                    self.recover()
                finally:
                    self.active.pop(job_id,None)
                raise
        try:
            self.watch(job_id, key, generation, policy, unit)
        finally:
            try:
                stop_unit(unit)
            finally:
                with self.lock:
                    self.active.pop(job_id, None)

    def claim(self, job_id, *, coordination=None):
        with transaction(self.db) as conn:
            row = conn.execute("""SELECT p.project,p.generation,p.policy,j.attempts,p.case_name,p.input_value FROM
                         project_development_jobs p JOIN jobs j ON j.id=p.job_id
                         WHERE j.id=? AND j.kind=? AND j.origin=? AND j.status='queued'""",
                         (job_id, KIND, ORIGIN)).fetchone()
            if row is None:
                return None
            key, generation, policy, attempts, case, value = row
            project = self.configuration.projects.get(key)
            permission = project_state(conn, key)
            window_acquired = False
            # Cheap contention-only recheck after a prior busy deferral.
            # It can only defer, never replace full authority/source checks.
            if (coordination is not None and project is not None and project.parallel
                    and not self.audit_blocked and attempts == 0
                    and permission == (generation, 1, policy)):
                due,ref = conn.execute("SELECT due,source_ref FROM jobs WHERE id=?", (job_id,)).fetchone()
                clock = time.time()
                last = conn.execute("""SELECT outcome FROM project_development_audit
                    WHERE job_id=? AND event='resource_defer' ORDER BY id DESC LIMIT 1""",
                    (job_id,)).fetchone()
                if due <= clock and last is not None and last[0] == "JODATA_TICK_BUSY":
                    try:
                        eligible = scheduler.claim_status(conn,key,project,generation,policy,ref,
                                                         scheduler.now_epoch()) == "eligible"
                    except (ValueError,OSError,TypeError):
                        eligible = False
                    if eligible:
                        reasons = resource_gate.reasons()
                        if not reasons:
                            reason = coordination.acquire()
                            reasons = (reason,) if reason else ()
                            window_acquired = not reasons
                        if reasons:
                            defer_resources(conn,self.now,key,generation,policy,job_id,reasons,clock)
                            return None
            if project is not None and project.fixed_test:
                allowed = self.fixed_test_allowed(
                    key, project, generation, policy, permission, eligible_job=attempts == 0
                )
            else:
                allowed = (not self.audit_blocked and not attempts and project is not None
                           and project.digest() == policy and permission == (generation, 1, policy))
            if not allowed:
                audit(conn, self.now, key, generation, policy, "decision", "start_denied", job_id)
                finish(conn, self.now, job_id, "cancelled", "START_DENIED")
                return None
            require(not self.unresolved(conn, key), "CUSTODY")
            ref = conn.execute('SELECT source_ref FROM jobs WHERE id=?',(job_id,)).fetchone()[0]
            if project.schedule is not None or (isinstance(ref,str) and ref.startswith(scheduler.PREFIX)):
                try:
                    status = scheduler.claim_status(conn,key,project,generation,policy,ref,scheduler.now_epoch())
                except ValueError:
                    # Inconsistent scheduled history cannot authorize work or
                    # strand unrelated jobs behind this unstarted queue entry.
                    status = 'denied'
                if status == 'denied':
                    audit(conn,self.now,key,generation,policy,'decision','schedule_start_denied',job_id)
                    finish(conn,self.now,job_id,'cancelled','SCHEDULE_START_DENIED')
                    return None
                if status == 'wait':
                    conn.execute("UPDATE jobs SET due=? WHERE id=? AND status='queued'",
                                 (time.time()+resource_gate.WAIT_SECONDS,job_id))
                    return None
            if project.regression:
                # After the authority/source checks, but before allocating a
                # unit or consuming an attempt. A wait is not a failed run.
                due = conn.execute("SELECT due FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
                clock = time.time()
                if due > clock:
                    return None
                reasons = resource_gate.reasons()
                if not reasons and project.parallel and coordination is not None:
                    if window_acquired:
                        reasons = () if coordination.ready() else ("JODATA_TICK_UNKNOWN",)
                    else:
                        reason = coordination.acquire()
                        reasons = (reason,) if reason else resource_gate.reasons()
                if reasons:
                    defer_resources(conn,self.now,key,generation,policy,job_id,reasons,clock)
                    return None
            unit = f"jotasks-project-{secrets.token_hex(16)}.service"
            require(conn.execute("SELECT 1 FROM project_development_jobs WHERE unit=?", (unit,)).fetchone()
                    is None, "RUN_ID_REUSE")
            retry = None
            try:
                if project.repeatable:
                    require(suite.known_candidate(case, value), "CANDIDATE_SCOPE")
                    retry = secrets.token_hex(16) if case == "repair" else None
                    argv = sandbox_argv(unit, project, candidate=(case, value), retry=retry)
                elif project.regression:
                    require(case == regression.CASE and value is None, "REGRESSION_SCOPE")
                    argv = sandbox_argv(unit, project, candidate=(case, value))
                else:
                    argv = sandbox_argv(unit, project)
            except (OSError, ValueError):
                audit(conn, self.now, key, generation, policy, "decision", "local_binding_denied", job_id)
                finish(conn, self.now, job_id, "failed", "LOCAL_BINDING_DENIED")
                return None
            if project.regression:
                # The source/argv binding may have taken time. Recheck before
                # consuming the one allowed attempt, not only after reservation.
                reasons = resource_gate.reasons()
                if not reasons and project.parallel and coordination is not None and not coordination.ready():
                    reasons = ("JODATA_TICK_UNKNOWN",)
                if reasons:
                    defer_resources(conn,self.now,key,generation,policy,job_id,reasons,time.time())
                    return None
            if project.schedule is not None:
                try:
                    status = scheduler.claim_status(conn,key,project,generation,policy,ref,scheduler.now_epoch())
                except ValueError:
                    status = "denied"
                if project.parallel and status == "wait":
                    # No unit or attempt was allocated. A renewed scoped
                    # receipt can admit the same unstarted slot later.
                    conn.execute("UPDATE jobs SET due=? WHERE id=? AND status='queued'",
                                 (time.time()+resource_gate.WAIT_SECONDS,job_id))
                    return None
                if status != "eligible":
                    audit(conn,self.now,key,generation,policy,"decision","schedule_start_denied",job_id)
                    finish(conn,self.now,job_id,"cancelled","SCHEDULE_START_DENIED")
                    return None
            conn.execute("UPDATE project_development_jobs SET unit=?,boot=?,retry_id=? WHERE job_id=?",
                         (unit, self.boot, retry, job_id))
            conn.execute("UPDATE jobs SET status='running',started=?,attempts=1 WHERE id=?",
                         (self.now(), job_id))
            audit(conn, self.now, key, generation, policy, "start", "authorized", job_id)
            if case is not None:
                audit(conn, self.now, key, generation, policy, "test_case", case, job_id)
            if retry is not None:
                audit(conn, self.now, key, generation, policy, "retry_reserved", retry, job_id)
        return key, generation, policy, unit, argv

    def watch(self, job_id, key, generation, policy, unit):
        deadline = time.monotonic() + 65
        try:
            while True:
                with self.lock, transaction(self.db) as conn:
                    authorized = project_state(conn, key) == (generation, 1, policy)
                    revoked = not authorized or self.audit_blocked
                    props = unit_props(unit)
                    if props.get("LoadState") != "not-found":
                        bound_unit(unit, props)
                    state = props.get("SubState")
                    complete = state == "exited" and props.get("Result") == "success"
                    failed = props.get("ActiveState") in ("failed", "inactive")
                    if not (revoked or complete or failed or time.monotonic() >= deadline):
                        audit(conn, self.now, key, generation, policy, "observe", "running", job_id)
                    else:
                        case, retry = conn.execute(
                            "SELECT case_name,retry_id FROM project_development_jobs WHERE job_id=?", (job_id,)
                        ).fetchone()
                        receipt_ok = False
                        project = self.configuration.projects.get(key)
                        is_regression = project is not None and project.regression
                        if (case is not None or is_regression) and complete and not revoked:
                            try:
                                if is_regression:
                                    receipt_ok = (case == regression.CASE and retry is None
                                                  and regression.read_receipt(unit))
                                else:
                                    receipt_ok = case != regression.CASE and suite.read_receipt(unit, case, retry)
                            except (OSError, ValueError):
                                pass
                            complete = receipt_ok
                        stop_unit(unit)
                        outcome = "cancelled" if revoked else "done" if complete else "failed"
                        code = outcome.upper()
                        if case is not None:
                            audit(conn, self.now, key, generation, policy, "scratch_absent", outcome, job_id)
                            if receipt_ok and case == "repair":
                                audit(conn, self.now, key, generation, policy, "fixture_mismatch", "expected", job_id)
                                audit(conn, self.now, key, generation, policy, "retry_verified", retry, job_id)
                                code = "REPAIRED"
                        audit(conn, self.now, key, generation, policy, "stop_confirmed", outcome, job_id)
                        audit(conn, self.now, key, generation, policy, "result", outcome, job_id)
                        finish(conn, self.now, job_id, outcome, code)
                        return
                time.sleep(0.2)
        except sqlite3.Error:
            with self.lock:
                self.fail_audit()
            raise

    def recover(self):
        """Durably quarantine first, then reconcile each interrupted intent.

        A cleanup failure is not permission to restart it or any other project
        job. Preserve the unresolved row, but still stop other bound units.
        A database failure remains a global fail-closed condition.
        """
        with self.lock:
            self.audit_blocked = True
            with transaction(self.db) as conn:
                pending = conn.execute("""SELECT project,generation,policy FROM project_development_permissions
                                          WHERE revoke_pending=1""").fetchall()
                for key, generation, policy in pending:
                    cancel_queued(conn, self.now, key)
                    audit(conn, self.now, key, generation, policy, "revoke", "audit_recovered")
                    clear_pending_revoke(conn, key)
                rows = conn.execute("""SELECT p.job_id,p.project,p.generation,p.policy,p.unit,p.boot,j.attempts
                          FROM project_development_jobs p JOIN jobs j ON j.id=p.job_id
                          WHERE j.kind=? AND j.status IN ('running','paused') ORDER BY p.job_id""",
                                    (KIND,)).fetchall()
                # Close all affected project permissions before the first
                # external operation. A crash cannot roll this quarantine back.
                locked = set()
                for job_id, key, generation, policy, unit, old_boot, attempts in rows:
                    if key not in locked:
                        current, _, current_policy = project_state(conn, key)
                        lock_project(conn, key, current + 1, current_policy or policy)
                        cancel_queued(conn, self.now, key)
                        locked.add(key)
                    changed = conn.execute("""UPDATE jobs SET status='paused'
                        WHERE id=? AND kind=? AND origin=? AND status IN ('running','paused')""",
                                           (job_id, KIND, ORIGIN)).rowcount
                    require(changed == 1, "RECOVERY_INTENT_DRIFT")
            failed = False
            for job_id, key, generation, policy, unit, old_boot, attempts in rows:
                # The owner lock excludes admission. Each reconciliation is
                # separately committed so a later failure cannot erase it.
                with transaction(self.db) as conn:
                    current = conn.execute("""SELECT p.job_id,p.project,p.generation,p.policy,p.unit,p.boot,j.attempts
                        FROM project_development_jobs p JOIN jobs j ON j.id=p.job_id
                        WHERE j.id=? AND j.kind=? AND j.origin=? AND j.status='paused'""",
                                           (job_id, KIND, ORIGIN)).fetchone()
                    require(current is not None and tuple(current) ==
                            (job_id, key, generation, policy, unit, old_boot, attempts),
                            "RECOVERY_INTENT_DRIFT")
                    try:
                        if attempts != 0 or unit is not None or old_boot is not None:
                            require(attempts == 1 and type(unit) is str and UNIT.fullmatch(unit)
                                    and type(old_boot) is str and host_evidence.BOOT.fullmatch(old_boot)
                                    and host_evidence.BOOT.fullmatch(self.boot),
                                    "RECOVERY_BOOT_BINDING")
                            if old_boot == self.boot:
                                stop_unit(unit)
                    except (OSError, ValueError, subprocess.SubprocessError):
                        audit(conn, self.now, key, generation, policy,
                              "recovery", "cleanup_unverified", job_id)
                        failed = True
                        continue
                    audit(conn, self.now, key, generation, policy, "recovery", "no_replay", job_id)
                    finish(conn, self.now, job_id, "cancelled", "RECOVERY_NO_REPLAY")
            require(not failed, "RECOVERY_CLEANUP_UNVERIFIED")
            self.audit_blocked = False


def quarantine_before_runtime(conn):
    """Preserve launch intents across the legacy generic running-job recovery."""
    conn.execute("UPDATE jobs SET status='paused' WHERE kind=? AND status='running'", (KIND,))
