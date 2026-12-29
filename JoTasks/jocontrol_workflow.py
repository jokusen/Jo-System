"""JoControl PR-A2: one fixed, durable, read-only multi-step workflow.

Only the existing JoTasks worker calls this module. No web or issue input may
supply commands, paths, step order, arguments, or an alternate plan.
"""
import hashlib
import json
import re
import sqlite3
from types import MappingProxyType

KIND = "safe_system_overview_v1"
REVISION = "a2-fixed-system-services-df-v1"
OUTPUT_LIMIT = 12000
EVIDENCE_LIMIT = 1200

# Only these commands are executed. No shell, SMART, file traversal or media I/O.
STEPS = (
    ("system", (
        ("uptime", "-p"),
        ("free", "-h"),
        ("uname", "-r"),
    )),
    ("services", (
        ("systemctl", "--user", "is-active", "joenergy-dashboard.service"),
        ("systemctl", "--user", "is-active", "johome-app.service"),
        ("systemctl", "--user", "is-active", "jotasks.service"),
        ("ss", "-lnt"),
    )),
    ("disks", (
        ("df", "-h", "/"),
    )),
)
PLAN_SHA256 = hashlib.sha256(
    json.dumps(STEPS, separators=(",", ":")).encode("utf-8")
).hexdigest()

# PR-A3 is a SEPARATE extension: only immutable, developer-reviewed templates.
# Never parse a step list, argv, path or workflow recipe from GitHub/HTTP input.
SERVICE_KIND = "safe_service_health_v1"
CAPACITY_KIND = "safe_root_capacity_v1"
SERVICE_STEPS = (STEPS[1],)
CAPACITY_STEPS = (STEPS[0], STEPS[2])


def _hash_plan(steps):
    return hashlib.sha256(
        json.dumps(steps, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


PLANS = MappingProxyType({
    KIND: (REVISION, STEPS, PLAN_SHA256),  # The verified A2 contract never changes.
    SERVICE_KIND: ("a3-fixed-service-health-v1", SERVICE_STEPS, _hash_plan(SERVICE_STEPS)),
    CAPACITY_KIND: ("a3-fixed-system-root-df-v1", CAPACITY_STEPS, _hash_plan(CAPACITY_STEPS)),
})
WORKFLOW_KINDS = tuple(PLANS)


def _plan(kind):
    if kind not in PLANS:
        raise WorkflowFailure("UNKNOWN_WORKFLOW_KIND")
    return PLANS[kind]


class WorkflowFailure(RuntimeError):
    """Deliberately bounded failure with no command output or secrets."""

    def __init__(self, code):
        self.code = code
        super().__init__("JoControl Workflow gestoppt: " + code)


def create_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jocontrol_runs(
        job_id INTEGER PRIMARY KEY,
        plan_revision TEXT NOT NULL,
        plan_sha256 TEXT NOT NULL,
        source_ref TEXT,
        state TEXT NOT NULL,
        reason_code TEXT NOT NULL DEFAULT '',
        created TEXT NOT NULL,
        updated TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS jocontrol_steps(
        job_id INTEGER NOT NULL,
        step_index INTEGER NOT NULL,
        step_kind TEXT NOT NULL,
        state TEXT NOT NULL,
        reason_code TEXT NOT NULL DEFAULT '',
        evidence_json TEXT NOT NULL DEFAULT '',
        evidence_sha256 TEXT NOT NULL DEFAULT '',
        updated TEXT NOT NULL,
        PRIMARY KEY(job_id, step_index),
        FOREIGN KEY(job_id) REFERENCES jocontrol_runs(job_id)
    )""")


def recover_interrupted(conn, at):
    """Block interrupted rows of every fixed plan, never replay commands."""
    for kind in WORKFLOW_KINDS:
        revision, steps, digest = _plan(kind)
        parents = conn.execute(
            "SELECT id,source_ref FROM jobs WHERE status='running' AND kind=?",
            (kind,)
        ).fetchall()
        for row in parents:
            if conn.execute(
                "SELECT 1 FROM jocontrol_runs WHERE job_id=?", (row["id"],)
            ).fetchone():
                continue
            conn.execute("""INSERT INTO jocontrol_runs
                (job_id,plan_revision,plan_sha256,source_ref,state,reason_code,created,updated)
                VALUES (?,?,?,?,?,?,?,?)""",
                (row["id"], revision, digest, row["source_ref"],
                 "blocked", "INTERRUPTED_BEFORE_AUDIT", at, at))
            for index, (step_kind, _) in enumerate(steps):
                conn.execute("""INSERT INTO jocontrol_steps
                    (job_id,step_index,step_kind,state,reason_code,updated)
                    VALUES (?,?,?,?,?,?)""",
                    (row["id"], index, step_kind, "blocked",
                     "INTERRUPTED_BEFORE_AUDIT", at))
        conn.execute("""UPDATE jocontrol_runs SET state='blocked',
            reason_code='INTERRUPTED_UNCERTAIN', updated=?
            WHERE job_id IN (SELECT id FROM jobs WHERE status='running' AND kind=?)
            AND state NOT IN ('failed','blocked','cancelled')""", (at, kind))
        conn.execute("""UPDATE jocontrol_steps SET state='blocked',
            reason_code='INTERRUPTED_UNCERTAIN', updated=?
            WHERE job_id IN (SELECT id FROM jobs WHERE status='running' AND kind=?)
            AND state IN ('queued','gated','running')""", (at, kind))


def recover_abandoned(conn, at):
    """Fail incomplete parents only; preserve existing verified step evidence."""
    recover_interrupted(conn, at)
    for kind in WORKFLOW_KINDS:
        conn.execute("""UPDATE jobs SET status='failed',last_outcome='failed',
            finished=?,result='Workflow interrupted: outcome uncertain; manual review required',
            github_synced=0 WHERE status='running' AND kind=?""", (at, kind))


def _proof(raw, argv):
    if not isinstance(raw, str) or len(raw) > OUTPUT_LIMIT:
        raise WorkflowFailure("INVALID_RESULT")
    prefix = "$ " + " ".join(argv) + "\nExit 0\n"
    if not raw.startswith(prefix):
        raise WorkflowFailure("EXIT_OR_PROVENANCE_INVALID")
    body = raw[len(prefix):]
    if not body.strip() or any(ord(ch) < 32 and ch not in "\n\r\t" for ch in body):
        raise WorkflowFailure("EMPTY_OR_UNSAFE_RESULT")
    return body.strip()


def _checked_summary(argv, body):
    """Check meaningful static result shape; never publish raw/private paths."""
    first = argv[0]
    if first == "uptime":
        if not body.startswith("up "):
            raise WorkflowFailure("UPTIME_INVALID")
        return "uptime:valid"
    if first == "free":
        if not any(line.lstrip().startswith("Mem:") for line in body.splitlines()):
            raise WorkflowFailure("MEMORY_INVALID")
        return "memory:valid"
    if first == "uname":
        if not re.fullmatch(r"[0-9][0-9A-Za-z._+~-]{2,100}", body):
            raise WorkflowFailure("KERNEL_INVALID")
        return "kernel:valid"
    if first == "systemctl":
        if body != "active":
            raise WorkflowFailure("SERVICE_NOT_ACTIVE")
        return argv[-1] + ":active"
    if first == "ss":
        if "State" not in body or "Local Address" not in body:
            raise WorkflowFailure("PORTS_INVALID")
        return "ports:valid"
    if first == "df":
        lines = body.splitlines()
        if len(lines) < 2 or "Filesystem" not in lines[0] or "Mounted on" not in lines[0]:
            raise WorkflowFailure("DF_INVALID")
        return "filesystems:valid"
    raise WorkflowFailure("COMMAND_NOT_ALLOWED")


def _transition(db_open, job_id, index, before, after, now_fn, **extra):
    at = now_fn()
    with db_open() as conn:
        cur = conn.execute(
            "UPDATE jocontrol_steps SET state=?, updated=? WHERE job_id=? AND step_index=? AND state=?",
            (after, at, job_id, index, before)
        )
        if cur.rowcount != 1:
            raise WorkflowFailure("STEP_STATE_MISMATCH")
        if extra:
            cols = ", ".join(key + "=?" for key in extra)
            conn.execute(
                "UPDATE jocontrol_steps SET " + cols + " WHERE job_id=? AND step_index=?",
                (*extra.values(), job_id, index)
            )
        if after == "running":
            conn.execute(
                "UPDATE jocontrol_runs SET state='running',updated=? WHERE job_id=? AND state IN ('gated','running')",
                (at, job_id)
            )


def prepare(conn, job_id, at):
    """Persist parent audit and all steps IN the queued→running claim transaction."""
    parent = conn.execute(
        "SELECT kind,status,attempts,repeat_seconds,source_ref FROM jobs WHERE id=?",
        (job_id,)
    ).fetchone()
    if (parent is None or parent["kind"] not in WORKFLOW_KINDS
            or parent["status"] != "running" or parent["attempts"] != 1
            or parent["repeat_seconds"] != 0):
        raise WorkflowFailure("INVALID_PARENT")
    revision, steps, digest = _plan(parent["kind"])
    if conn.execute("SELECT 1 FROM jocontrol_runs WHERE job_id=?", (job_id,)).fetchone():
        raise WorkflowFailure("REPLAY_FORBIDDEN")
    conn.execute("""INSERT INTO jocontrol_runs
        (job_id,plan_revision,plan_sha256,source_ref,state,created,updated)
        VALUES (?,?,?,?,?,?,?)""",
        (job_id, revision, digest, parent["source_ref"], "gated", at, at))
    for index, (kind, _) in enumerate(steps):
        conn.execute("""INSERT INTO jocontrol_steps
            (job_id,step_index,step_kind,state,updated) VALUES (?,?,?,?,?)""",
            (job_id, index, kind, "queued", at))


def _bound(conn, job_id, plan_kind, *, state):
    parent=conn.execute("SELECT kind,status,attempts,repeat_seconds,source_ref FROM jobs WHERE id=?",
                        (job_id,)).fetchone()
    run=conn.execute("SELECT plan_revision,plan_sha256,source_ref,state FROM jocontrol_runs WHERE job_id=?",
                     (job_id,)).fetchone()
    revision,_,digest=_plan(plan_kind)
    if (parent is None or parent["status"]!="running" or parent["attempts"]!=1
            or parent["repeat_seconds"]!=0 or parent["kind"]!=plan_kind):
        raise WorkflowFailure("PARENT_STATE_CHANGED")
    if (run is None or run["state"]!=state or run["plan_revision"]!=revision
            or run["plan_sha256"]!=digest or run["source_ref"]!=parent["source_ref"]):
        raise WorkflowFailure("PLAN_OR_STATE_CHANGED")
    return run


def execute(db_open, job_id, cmd_fn, now_fn):
    """Claim the existing gated run once; never replay a terminal or active run."""
    with db_open() as conn:
        parent=conn.execute("SELECT kind FROM jobs WHERE id=?",(job_id,)).fetchone()
        if parent is None:
            raise WorkflowFailure("INVALID_PARENT")
        plan_kind=parent["kind"]
        revision,steps,digest=_plan(plan_kind)
        _bound(conn,job_id,plan_kind,state="gated")
        rows=conn.execute("SELECT step_index,step_kind,state FROM jocontrol_steps "
                          "WHERE job_id=? ORDER BY step_index",(job_id,)).fetchall()
        if (len(rows)!=len(steps) or any(row["step_index"]!=i or row["step_kind"]!=spec[0]
                or row["state"]!="queued" for i,(row,spec) in enumerate(zip(rows,steps)))):
            raise WorkflowFailure("PLAN_OR_STATE_CHANGED")
        changed=conn.execute("UPDATE jocontrol_runs SET state='running',updated=? "
                             "WHERE job_id=? AND state='gated'",(now_fn(),job_id))
        if changed.rowcount!=1:
            raise WorkflowFailure("REPLAY_FORBIDDEN")
    verified = []
    current_index = None
    try:
        for index, (kind, commands) in enumerate(steps):
            current_index = index
            with db_open() as conn:
                run = _bound(conn,job_id,plan_kind,state="running")
                rows = conn.execute(
                    "SELECT step_index,step_kind,state FROM jocontrol_steps WHERE job_id=? ORDER BY step_index",
                    (job_id,)
                ).fetchall()
                if (run is None or run["plan_revision"] != revision
                        or run["plan_sha256"] != digest
                        or run["state"] not in ("gated", "running")
                        or len(rows) != len(steps)
                        or any(row["step_index"] != n or row["step_kind"] != step[0]
                               or row["state"] != ("verified" if n < index else "queued")
                               for n, (row, step) in enumerate(zip(rows, steps)))):
                    raise WorkflowFailure("PLAN_OR_STATE_CHANGED")
            _transition(db_open, job_id, index, "queued", "gated", now_fn)
            _transition(db_open, job_id, index, "gated", "running", now_fn)
            summaries = []
            proof_hash = hashlib.sha256()
            for argv in commands:
                with db_open() as conn:
                    _bound(conn,job_id,plan_kind,state="running")
                    row=conn.execute("SELECT step_kind,state FROM jocontrol_steps WHERE job_id=? AND step_index=?",
                                     (job_id,index)).fetchone()
                    if row is None or row["step_kind"]!=kind or row["state"]!="running":
                        raise WorkflowFailure("STEP_STATE_MISMATCH")
                try:
                    raw = cmd_fn(list(argv), timeout=6, required_success=True)
                except sqlite3.Error:
                    # An audit/storage failure is not a failed device check.
                    # Let the sole worker perform fail-closed DB recovery.
                    raise
                except Exception:
                    raise WorkflowFailure("EXECUTION_FAILED") from None
                body = _proof(raw, argv)
                summaries.append(_checked_summary(argv, body))
                proof_hash.update(raw.encode("utf-8", errors="replace"))
            with db_open() as conn:
                _bound(conn,job_id,plan_kind,state="running")
            evidence = json.dumps({"kind": kind, "checks": summaries, "verified": True},
                                  ensure_ascii=False, separators=(",", ":"))
            if len(evidence) > EVIDENCE_LIMIT:
                raise WorkflowFailure("EVIDENCE_TOO_LARGE")
            _transition(db_open, job_id, index, "running", "verified", now_fn,
                        evidence_json=evidence, evidence_sha256=proof_hash.hexdigest())
            verified.append(json.loads(evidence))
        with db_open() as conn:
            _bound(conn,job_id,plan_kind,state="running")
            result = conn.execute(
                "UPDATE jocontrol_runs SET state='verified',updated=? WHERE job_id=? AND state='running'",
                (now_fn(), job_id)
            )
            if result.rowcount != 1:
                raise WorkflowFailure("FINAL_STATE_MISMATCH")
        # Do NOT mark the workflow done here. The caller commits both the
        # final parent jobs status and all step statuses in ONE transaction.
        # A crash between these phases must recover as blocked, never as done.
        report = {"schema": ("jocontrol-workflow-a2-v1" if plan_kind == KIND
                             else "jocontrol-workflow-a3-v1"),
                  "plan_revision": revision, "plan_sha256": digest,
                  "job_id": job_id, "summary": {"verified": len(verified),
                                              "total": len(steps)},
                  "steps": verified, "hardware_action": "NONE"}
        if plan_kind != KIND:
            report["plan_kind"] = plan_kind
        value = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
        if len(value) > OUTPUT_LIMIT:
            raise WorkflowFailure("REPORT_TOO_LARGE")
        return value
    except sqlite3.Error:
        # Never convert an uncertain SQLite transaction/commit outcome into
        # a normal job failure: the worker must recover the parent and audit.
        raise
    except Exception as exc:
        reason = exc.code if isinstance(exc, WorkflowFailure) else "INTERNAL_FAILURE"
        with db_open() as conn:
            parent=conn.execute("SELECT status FROM jobs WHERE id=?",(job_id,)).fetchone()
            terminal="blocked" if parent is None or parent["status"]!="running" else "failed"
            changed=conn.execute("""UPDATE jocontrol_runs SET state=?,reason_code=?,updated=?
                WHERE job_id=? AND state='running'""",(terminal,reason,now_fn(),job_id))
            if changed.rowcount==1:
                if terminal=="failed" and current_index is not None:
                    conn.execute("""UPDATE jocontrol_steps SET state='failed',reason_code=?,updated=?
                        WHERE job_id=? AND step_index=? AND state IN ('queued','gated','running')""",
                        (reason,now_fn(),job_id,current_index))
                conn.execute("""UPDATE jocontrol_steps SET state='blocked',reason_code=?,updated=?
                    WHERE job_id=? AND state IN ('queued','gated','running')""",
                    (reason,now_fn(),job_id))
        raise WorkflowFailure(reason) from None

def finalize(conn, job_id, at):
    """Atomically finalize the workflow inside the parent's completion tx.

    No subprocesses or IO other than the existing SQLite connection.
    If validation/commit fails, the parent remains running for fail-closed
    crash recovery; an independent job may never replay automatically.
    """
    parent = conn.execute("SELECT status,kind FROM jobs WHERE id=?", (job_id,)).fetchone()
    run = conn.execute(
        "SELECT state,plan_revision,plan_sha256 FROM jocontrol_runs WHERE job_id=?", (job_id,)
    ).fetchone()
    rows = conn.execute(
        "SELECT step_index,step_kind,state,evidence_json,evidence_sha256 FROM jocontrol_steps WHERE job_id=? ORDER BY step_index",
        (job_id,)
    ).fetchall()
    if parent is None or parent["kind"] not in WORKFLOW_KINDS:
        raise WorkflowFailure("FINALIZATION_STATE_MISMATCH")
    revision, steps, digest = _plan(parent["kind"])
    if (parent["status"] != "running"
            or run is None or run["state"] != "verified"
            or run["plan_revision"] != revision or run["plan_sha256"] != digest
            or len(rows) != len(steps)
            or any(row["step_index"] != i or row["step_kind"] != spec[0]
                   or row["state"] != "verified"
                   for i, (row, spec) in enumerate(zip(rows, steps)))): 
        raise WorkflowFailure("FINALIZATION_STATE_MISMATCH")
    _bound(conn,job_id,parent["kind"],state="verified")
    for row,(kind,commands) in zip(rows,steps):
        summaries=[(argv[-1]+":active" if argv[0]=="systemctl" else
                    {"uptime":"uptime:valid","free":"memory:valid","uname":"kernel:valid",
                     "ss":"ports:valid","df":"filesystems:valid"}[argv[0]]) for argv in commands]
        raw=row["evidence_json"]
        try:
            proof=json.loads(raw) if type(raw) is str and len(raw)<=EVIDENCE_LIMIT else None
        except (ValueError,TypeError,RecursionError):
            proof=None
        if (type(proof) is not dict or set(proof)!={"kind","checks","verified"}
                or proof["kind"]!=kind or proof["checks"]!=summaries or proof["verified"] is not True
                or type(row["evidence_sha256"]) is not str
                or not re.fullmatch(r"[a-f0-9]{64}",row["evidence_sha256"])):
            raise WorkflowFailure("FINALIZATION_EVIDENCE_INVALID")
    updated = conn.execute(
        "UPDATE jocontrol_steps SET state='done',updated=? WHERE job_id=? AND state='verified'",
        (at, job_id)
    )
    if updated.rowcount != len(steps):
        raise WorkflowFailure("FINALIZATION_STEPS_MISMATCH")
    updated = conn.execute(
        "UPDATE jocontrol_runs SET state='done',updated=? WHERE job_id=? AND state='verified'",
        (at, job_id)
    )
    if updated.rowcount != 1:
        raise WorkflowFailure("FINALIZATION_RUN_MISMATCH")
