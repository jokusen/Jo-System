#!/usr/bin/env python3
"""JoTasks – local, deliberately restricted task runner. Python standard library only."""
import argparse
from contextlib import closing, contextmanager
import getpass
import hashlib
import hmac
import http.cookies
import http.server
import json
import os
from pathlib import Path
import secrets
import re
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
import run_history
import jocontrol_workflow
import jocontrol_forms
import jocontrol_handoff
import jocontrol_approval_http
import antigravity_batch
import antigravity_planning
import antigravity_project
import codex_jobs
import github_delivery
import intervals_delivery
import project_development
import project_mobile
import project_remote

APP_SERVER_CONFIGURED = False
INTERVALS_DELIVERY_RUNTIME = None  # separate trusted approval, never request data
APP_SERVER_RUNTIME = None  # separate, fresh one-turn authority for software_intervals_v1
CODEX_RUNTIME = None  # trusted owner wiring only; never activated by ingress
LOCAL_SMOKE_RUNTIME = None  # fixed source generator, separate local approval
RUNNER_OWNER = None  # optional fixed root capability; same SQLite owner
DELIVERY_RUNTIME = None  # separate reviewed GitHub authority; never request data
_DELIVERY_NEXT_POLL = 0
_PROJECT_DEVELOPMENT = None  # separate, opt-in local project policy

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get('JOTASKS_DATA', Path.home() / '.local/share/jotasks-reference'))
CFG = Path.home() / '.config/jotasks-reference'
DB = DATA / 'jobs.sqlite3'
CONF = CFG / 'config.json'
BOOT = CFG / 'pairing-code.txt'
TLS_KEY = CFG / 'server.key'
TLS_CRT = CFG / 'server.crt'
IP = '127.0.0.1'
PORT = 8782
# Only these deployed HTTPS names may submit state-changing requests.
# Never infer a trusted origin from a caller-controlled Host header.
TRUSTED_POST_HOSTS = frozenset({f'{IP}:{PORT}', f'localhost:{PORT}'})
REPO = 'jo-reference-owner/JoTasks'
MAX_RESULT = 12000
KINDS = {
    'system': 'Systemzustand (nur lesend)',
    'autopilot_preflight': 'JoControl: kombinierter System-/Dienste-Preflight (nur lesend)',
    'safe_system_overview_v1': 'JoControl: persistenter System-/Dienste-/df-Ablauf (nur lesend)',
    'safe_service_health_v1': 'JoControl: persistente Jo-Dienst- und Portpruefung (nur lesend)',
    'safe_root_capacity_v1': 'JoControl: persistente System-/Root-Dateisystempruefung (nur lesend)',
    'disks': 'Speicherbelegung (nur Dateisysteme, kein Scan)',
    'gpu': 'Grafikkarte und Treiber',
    'services': 'Jo-Dienste und Ports',
    'git': 'Git-Arbeitsverzeichnisse prüfen',
    'recovery': 'Datenrettungsstatus prüfen (keine Quellzugriffe)',
    'jolight_cpu_smoke': 'JoLight CPU-Kamera-Tests ohne Gerätezugriff',
}


def trusted_https_post_origin(headers):
    """Require one allowed Host and its exact HTTPS Origin.

    Real HTTPMessage headers may contain duplicate Host/Origin fields;
    reject those rather than treating whichever value .get() chooses as safe.
    """
    def one(name):
        values = (headers.get_all(name, []) if hasattr(headers, 'get_all')
                  else [headers[name]] if name in headers else [])
        return values[0] if len(values) == 1 and type(values[0]) is str else None

    host = one('Host')
    origin = one('Origin')
    return host in TRUSTED_POST_HOSTS and origin == 'https://' + host


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def init(recover_running=False):
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    CFG.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(DATA, 0o700)
    os.chmod(CFG, 0o700)
    with db() as conn:
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS jobs(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          kind TEXT NOT NULL, title TEXT NOT NULL,
          priority INTEGER NOT NULL DEFAULT 50,
          status TEXT NOT NULL DEFAULT 'queued',
          origin TEXT NOT NULL DEFAULT 'local',
          source_ref TEXT UNIQUE,
          repeat_seconds INTEGER NOT NULL DEFAULT 0,
          due REAL NOT NULL DEFAULT 0,
          created TEXT NOT NULL, started TEXT, finished TEXT,
          result TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
          github_synced INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status,due,priority);
        ''')
        run_history.create_schema(conn)
        jocontrol_workflow.create_schema(conn)
        codex_jobs.create_schema(conn)
        project_development.create_schema(conn)
        github_delivery.create_schema(conn)
        _github_sync_create_schema(conn)
        columns = {r['name'] for r in conn.execute('PRAGMA table_info(jobs)')}
        if 'last_outcome' not in columns:
            conn.execute("ALTER TABLE jobs ADD COLUMN last_outcome TEXT NOT NULL DEFAULT ''")
        # Before run-history support, only a job's latest test result was retained.
        run_history.import_last_only(conn)
        if recover_running:
            codex_jobs.recover(conn, now())
            project_development.quarantine_before_runtime(conn)
            jocontrol_workflow.recover_abandoned(conn, now())
            antigravity_batch.recover(conn, now())
            antigravity_planning.recover(conn, now())
            antigravity_project.recover(conn, now())
            # Its last command may have completed before the worker stopped.
            # Keep the uncertain outcome visible; only an explicit retry may run it.
            conn.execute("""UPDATE jobs SET status='failed', last_outcome='failed',
                            finished=?, result=?, github_synced=0
                            WHERE status='running' AND kind='autopilot_preflight'""",
                         (now(), 'Autopilot interrupted: Ausgang unklar; manuelle Pruefung erforderlich.'))
            conn.execute("UPDATE jobs SET status='queued', started=NULL WHERE status='running'")
    if not CONF.exists():
        save_conf({'password_salt': '', 'password_hash': '', 'github_enabled': False, 'github_repo': REPO})
    if not BOOT.exists() and not read_conf()['password_hash']:
        BOOT.write_text(secrets.token_urlsafe(18) + '\n')
        os.chmod(BOOT, 0o600)


@contextmanager
def db():
    # A sqlite3 Connection context manager commits/rolls back but does NOT
    # close the descriptor. The worker polls this database continuously.
    conn = sqlite3.connect(DB, timeout=10)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA busy_timeout=10000')
        conn.execute('PRAGMA journal_mode=WAL')
        with conn:
            yield conn
    finally:
        conn.close()


def read_conf():
    return json.loads(CONF.read_text())


def save_conf(config):
    tmp = CONF.with_suffix('.tmp')
    tmp.write_text(json.dumps(config, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(CONF)


def set_password(password):
    if len(password) < 12 or len(password) > 256:
        raise ValueError('Passwort muss 12 bis 256 Zeichen haben')
    conf = read_conf()
    salt = secrets.token_bytes(16)
    conf['password_salt'] = salt.hex()
    conf['password_hash'] = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()
    save_conf(conf)
    BOOT.unlink(missing_ok=True)


def verify_password(password):
    conf = read_conf()
    if not conf['password_hash']:
        return False
    salt = bytes.fromhex(conf['password_salt'])
    got = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()
    return hmac.compare_digest(got, conf['password_hash'])


def add_job(kind, title='', priority=50, repeat_seconds=0, origin='local', source_ref=None):
    if kind not in KINDS:
        raise ValueError('Nicht freigegebener Aufgabentyp')
    if not isinstance(priority, int) or isinstance(priority, bool) or not 0 <= priority <= 100:
        raise ValueError('Priorität muss zwischen 0 und 100 liegen')
    if not isinstance(repeat_seconds, int) or isinstance(repeat_seconds, bool) or (repeat_seconds != 0 and not 3600 <= repeat_seconds <= 2592000):
        raise ValueError('Wiederholung: 0 oder mindestens 3600 Sekunden')
    if kind in ('autopilot_preflight', *jocontrol_workflow.WORKFLOW_KINDS) and repeat_seconds:
        raise ValueError('Autopilot erlaubt keine automatische Wiederholung')
    title = (title or KINDS[kind]).strip()[:120]
    with db() as conn:
        cur = conn.execute('''INSERT OR IGNORE INTO jobs(kind,title,priority,repeat_seconds,origin,source_ref,created)
                              VALUES(?,?,?,?,?,?,?)''', (kind, title, priority, repeat_seconds, origin, source_ref, now()))
        if cur.rowcount:
            return cur.lastrowid
        if source_ref:
            return conn.execute('SELECT id FROM jobs WHERE source_ref=?', (source_ref,)).fetchone()['id']
        raise ValueError('Duplikat')



_ROUTER_OWNER_LOCK = threading.RLock()


def _job_by_ref(conn, source_ref):
    row = conn.execute("SELECT id,kind,title,priority,repeat_seconds,origin,source_ref "
                       "FROM jobs WHERE source_ref=?", (source_ref,)).fetchone()
    return dict(row) if row is not None else None


def _router_lookup(source_ref):
    with db() as conn:
        return _job_by_ref(conn, source_ref)


def _owner_scoped_preview_inputs(request_id):
    """Return a B0-validated paused scope only after a live GitHub read.

    This helper is private to trusted in-process host adapters. Browser/model
    fields are never accepted as trusted GitHub state or operator identity.
    """
    import jocontrol_owner_approval
    with db() as conn:
        row = jocontrol_handoff.load(conn, request_id)
    if (row is None or row["status"] != "paused"
            or type(row["record"]) is not dict
            or "scope" not in row["record"] or "approval" in row["record"]
            or "proof" in row["record"]):
        raise jocontrol_owner_approval.IntakeBlocked("SCOPED_HANDOFF_REQUIRED")
    record = row["record"]
    scope = record["scope"]
    try:
        jocontrol_owner_approval.revalidate(
            scope, pr=record["pr"], parent=record["parent"])
        current = jocontrol_handoff._read(
            jocontrol_handoff.limited_gh, f'/pulls/{record["pr"]}')
        jocontrol_owner_approval._check_current_pr(current, record)
    except (ValueError, TypeError, KeyError):
        raise jocontrol_owner_approval.IntakeBlocked(
            "SCOPED_PR_NOT_VERIFIABLE") from None
    return record, jocontrol_owner_approval._proposal(scope)


def owner_preview_scoped_approval(request_id, *, trusted_session):
    """Preview the current B0 proposal with the existing B1b issuer.

    Local host adapter must keep the returned trusted_preview_state server-
    side; never serialize this state to a browser or log.
    """
    import software_change_issuer_b1b
    record, proposal = _owner_scoped_preview_inputs(request_id)
    return software_change_issuer_b1b.prepare_approval_preview(
        proposal, expected_base_sha=record["parent"],
        trusted_session=trusted_session)


def owner_confirm_scoped_approval(
        request_id, *, trusted_session, trusted_preview_state,
        trusted_key, trusted_now, session_authenticated, csrf_origin_verified,
        password, confirmation):
    """Reauth, mint PRIVATE B1b receipt, atomically consume it in THIS owner.

    This is deliberately NOT a web/API handler. The caller must be a trusted
    host-local adapter holding an actual authenticated session+CSRF/origin
    verification; a model or generic task never receives this callback.
    """
    import software_change_issuer_b1b
    record, proposal = _owner_scoped_preview_inputs(request_id)
    issued = software_change_issuer_b1b.issue_local_receipt(
        proposal, expected_base_sha=record["parent"],
        trusted_now=trusted_now, trusted_operator_id="jo-operator-local-operator",
        trusted_key=trusted_key, session_authenticated=session_authenticated,
        csrf_origin_verified=csrf_origin_verified, password=password,
        password_verifier=verify_password, confirmation=confirmation,
        trusted_session=trusted_session,
        trusted_preview_state=trusted_preview_state)
    # Receipt must never be persisted, printed, returned via web, or sent to
    # GitHub. Only its SHA256 fingerprint is stored by B1c.
    return owner_consume_scoped_approval(
        request_id, issued["private_receipt"], trusted_key=trusted_key,
        trusted_now=trusted_now)


def _correction_remote_parent():
    """Only GETs to the existing, fixed intervals test-repository baseline."""
    import intervals_ci_contract as contract
    from types import SimpleNamespace
    client=github_delivery.GitHubCLI("/usr/bin/gh")
    target=SimpleNamespace(repository=contract.REPOSITORY)
    repo=client._api(target,"")
    ref=client._api(target,"git/ref/heads/"+contract.BASE_BRANCH)
    if (repo.get("full_name")!=contract.REPOSITORY
            or type(repo.get("id")) is not int or repo["id"]!=contract.REPOSITORY_ID
            or repo.get("visibility")!="private" or repo.get("archived") is not False
            or ref.get("ref")!="refs/heads/"+contract.BASE_BRANCH
            or ref["object"].get("type")!="commit"
            or ref["object"].get("sha")!=contract.BASELINE_SHA):
        raise ValueError("CORRECTION_BASE_UNVERIFIED")
    return contract.BASELINE_SHA


def _owner_correction_inputs(job_id):
    with db() as conn:
        draft=codex_jobs.registered_correction_draft(conn,job_id)
        if (draft is None or conn.execute("SELECT 1 FROM codex_correction_consents WHERE job_id=?",
                                           (job_id,)).fetchone()):
            raise ValueError("CORRECTION_DRAFT_UNAVAILABLE")
    parent=_correction_remote_parent()
    if draft["parent_sha"]!=parent:
        raise ValueError("CORRECTION_BASE_UNVERIFIED")
    return draft,parent


def owner_confirm_correction(job_id, *, session_token, trusted_key, password, confirmation):
    """Private server-side consent only; existing HTTPS caller gates apply."""
    import software_change_approval_b1 as approval
    digest,expected,deadline=jocontrol_approval_http.take_correction(session_token,job_id,trusted_key)
    if SESSIONS.get(session_token,0)<=time.time():
        raise ValueError("CORRECTION_SESSION_EXPIRED")
    if (type(confirmation) is not str or not confirmation.isascii()
            or not hmac.compare_digest(confirmation,expected)
            or type(password) is not str or not 12<=len(password)<=256
            or verify_password(password) is not True):
        raise ValueError("CORRECTION_REAUTH_FAILED")
    draft,parent=_owner_correction_inputs(job_id)
    if not hmac.compare_digest(digest,draft["draft_sha256"]):
        raise ValueError("CORRECTION_DRAFT_CHANGED")
    stamp=int(time.time())
    receipt=dict(schema=approval.CORRECTION_SCHEMA,action=approval.CORRECTION_ACTION,
        approval_id=secrets.token_hex(16),operator_id="jo-operator-local-operator",
        job_id=job_id,request_id=draft["request_id"],draft_sha256=digest,
        base_sha=parent,max_attempts=1,issued_at=stamp,expires_at=stamp+300)
    signed=json.dumps(receipt,sort_keys=True,ensure_ascii=True,separators=(",",":"),
                      allow_nan=False).encode("ascii")
    receipt["mac_sha256"]=hmac.new(trusted_key,signed,hashlib.sha256).hexdigest()
    with _ROUTER_OWNER_LOCK:
        # Do not let a long remote read or logout extend the preview/session.
        if (SESSIONS.get(session_token,0)<=time.time() or time.monotonic()>=deadline
                or not hmac.compare_digest(jocontrol_approval_http.read_key(CFG),trusted_key)):
            raise ValueError("CORRECTION_SESSION_OR_PREVIEW_EXPIRED")
        with db() as conn:
            return codex_jobs.consume_correction_consent(conn,job_id=job_id,
                private_receipt=receipt,trusted_parent_sha=parent,
                trusted_operator_id="jo-operator-local-operator",trusted_now=int(time.time()),
                trusted_key=trusted_key)


def owner_consume_scoped_approval(request_id, private_receipt, *,
                                  trusted_key, trusted_now):
    """B1c local host-only entrypoint. NEVER exposed through HTTP or worker.

    The B1b host adapter must have separately verified the user's session,
    origin, CSRF and reauthentication. Only the existing JoTasks owner passes
    its private protected key and B1b receipt. An accepted receipt records an
    inert paused-job audit, NOT permission to execute a model or software.
    """
    import jocontrol_owner_approval
    # Read only the PR number from the *existing* trusted owner job. The pull
    # itself comes from the owner's fixed read-only GitHub transport.
    with db() as conn:
        row = jocontrol_handoff.load(conn, request_id)
    if row is None or "scope" not in row["record"]:
        raise jocontrol_owner_approval.IntakeBlocked("SCOPED_HANDOFF_REQUIRED")
    pr = row["record"]["pr"]
    if type(pr) is not int or pr < 1:
        raise jocontrol_owner_approval.IntakeBlocked("PR_INVALID")
    pull = jocontrol_handoff._read(
        jocontrol_handoff.limited_gh, f"/pulls/{pr}")
    with _ROUTER_OWNER_LOCK:
        with db() as conn:
            return jocontrol_owner_approval.consume_once(
                conn, request_id=request_id, private_receipt=private_receipt,
                trusted_key=trusted_key, trusted_now=trusted_now,
                trusted_operator_id="jo-operator-local-operator",
                current_pull=pull)


def _work_issue_current_base():
    import jocontrol_work_pilot as pilot
    branch = jocontrol_handoff._read(
        jocontrol_handoff.limited_gh, "/branches/" + pilot.TARGET)
    if (type(branch) is not dict or branch.get("name") != pilot.TARGET
            or type(branch.get("commit")) is not dict):
        raise pilot.PreparationBlocked("ISSUE_BASE_UNVERIFIED")
    sha = branch["commit"].get("sha")
    if type(sha) is not str or not jocontrol_handoff.SHA.fullmatch(sha):
        raise pilot.PreparationBlocked("ISSUE_BASE_UNVERIFIED")
    return sha


def owner_preview_work_issue():
    """Fixed bounded GETs and read-only owner snapshot; no mutations."""
    import jocontrol_work_pilot as pilot
    from jocontrol_tasks import open_read_only
    base = _work_issue_current_base()
    items = jocontrol_handoff._read(
        jocontrol_handoff.limited_gh,
        "/issues?state=open&labels=jotask-proposal&per_page=31&page=1")
    with closing(open_read_only(DB)) as conn:
        conn.execute("PRAGMA query_only=ON")
        registered = pilot.registered_issue_numbers(conn, items)
        completed = pilot.completed_issue_numbers(conn, items, current_base=base)
    preview = pilot.issue_preview(items, current_base=base,
                                  checked_base=base, registered=registered,
                                  completed=completed)
    if preview["candidate"] is not None:
        # Discovery is optional: unavailable or ambiguous list data cannot
        # authorize a registration, but the existing manual path remains.
        try:
            pulls = jocontrol_handoff._read(
                jocontrol_handoff.limited_gh, pilot.PULLS_ENDPOINT)
            with closing(open_read_only(DB)) as conn:
                conn.execute("PRAGMA query_only=ON")
                preview["draft_hint"] = pilot.draft_hint(
                    preview["candidate"], pulls, bound=pilot.bound_work_refs(conn))
        except (pilot.PreparationBlocked, OSError, sqlite3.Error):
            preview["draft_hint"] = {"decision": "DRAFT_LOOKUP_UNAVAILABLE"}
    if _work_issue_current_base() != base:
        raise pilot.PreparationBlocked("ISSUE_SNAPSHOT_UNVERIFIED")
    return preview


def owner_register_work_issue(fields, *, session_check):
    """Existing owner records a paused proposal; no execution permission."""
    import jocontrol_work_pilot as pilot
    number, pr, _ = pilot.registration_fields(fields)
    base = _work_issue_current_base()
    issue = jocontrol_handoff._read(
        jocontrol_handoff.limited_gh, f"/issues/{number}")
    pull = jocontrol_handoff._read(
        jocontrol_handoff.limited_gh, f"/pulls/{pr}")
    checked_base = _work_issue_current_base()
    with _ROUTER_OWNER_LOCK:
        if not session_check():
            raise pilot.PreparationBlocked("SESSION_EXPIRED")
        with db() as conn:
            return pilot.register_issue(conn, fields, issue, pull,
                current_base=base, checked_base=checked_base, at=now())


def owner_register_project_review(proposal, *, project_evidence, issue, pull,
                                  work_commit, confirmed_scope, session_check):
    """Internal owner review transaction; not exposed as an HTTP/start route.

    Only a trusted local caller may collect the independently verified
    snapshots and the operator's exact scope acknowledgement. No dispatch.
    """
    import project_work_binding as project
    with _ROUTER_OWNER_LOCK:
        if not session_check():
            raise project.contract.ContractRejected("SESSION_EXPIRED")
        with db() as conn:
            return project.register_review(conn, proposal,
                project_evidence=project_evidence, issue=issue, pull=pull,
                work_commit=work_commit, confirmed_scope=confirmed_scope, at=now())


def _project_scope_inputs(job_id):
    import project_scope_audit as audit
    import project_work_reader as reader
    with db() as conn:
        return audit.verified_inputs(conn,job_id,reader.read_review)


def owner_confirm_project_scope(job_id, *, session_token, trusted_key, password, confirmation):
    import project_scope_audit as audit
    expected,challenge,deadline=jocontrol_approval_http.take_project(session_token,job_id,trusted_key)
    if (SESSIONS.get(session_token,0)<=time.time() or
            type(confirmation) is not str or not confirmation.isascii()
            or not hmac.compare_digest(confirmation,challenge)
            or type(password) is not str or not 12<=len(password)<=256
            or verify_password(password) is not True):
        raise ValueError("PROJECT_REAUTH_FAILED")
    row,record,original=_project_scope_inputs(job_id)
    if audit.draft(job_id,record,original)!=expected:
        raise ValueError("PROJECT_SCOPE_CHANGED")
    with _ROUTER_OWNER_LOCK:
        if (SESSIONS.get(session_token,0)<=time.time() or time.monotonic()>=deadline
                or not hmac.compare_digest(jocontrol_approval_http.read_key(CFG),trusted_key)):
            raise ValueError("PROJECT_SESSION_OR_PREVIEW_EXPIRED")
        stamp=int(time.time())
        receipt=audit.sign_receipt(expected,key=trusted_key,now=stamp)
        with db() as conn:
            return audit.consume(conn,job_id,expected_row=row,current_binding=original,
                                 receipt=receipt,key=trusted_key,now=stamp)


def owner_observe_work_event(request_id):
    """Read GitHub evidence for a prepared job; never start, reserve or replay."""
    import jocontrol_work_pilot as pilot
    from jocontrol_tasks import open_read_only
    def load():
        with closing(open_read_only(DB)) as conn:
            conn.execute("PRAGMA query_only=ON")
            return jocontrol_handoff.load(conn, request_id)
    row = load()
    prepared = pilot.export_preparation(row, request_id)
    if prepared is None:
        raise pilot.PreparationBlocked("WORK_PREPARATION_REQUIRED")
    observed = pilot.read_event_observation(prepared, jocontrol_handoff.limited_gh)
    if load() != row:
        raise pilot.PreparationBlocked("WORK_EVENT_SNAPSHOT_CHANGED")
    return observed


def owner_prepare_work_pilot(request_id, *, session_check=None):
    """Non-executing owner preparation, no provider or worker route.

    Read the PR via the existing fixed GitHub reader. The transaction checks
    the current owner record again. A preparation is not execution approval.
    """
    import jocontrol_work_pilot as pilot
    with db() as conn:
        row = jocontrol_handoff.load(conn, request_id)
    if row is None or type(row["record"]) is not dict:
        raise pilot.PreparationBlocked("SCOPED_HANDOFF_REQUIRED")
    pr = row["record"].get("pr")
    if type(pr) is not int or pr < 1:
        raise pilot.PreparationBlocked("PR_INVALID")
    pull = jocontrol_handoff._read(jocontrol_handoff.limited_gh, f"/pulls/{pr}")
    with _ROUTER_OWNER_LOCK:
        if session_check is not None and not session_check():
            raise pilot.PreparationBlocked("SESSION_EXPIRED")
        with db() as conn:
            return pilot.prepare_once(conn, request_id=request_id, current_pull=pull)


def owner_prepare_antigravity_candidate(request_id, archive):
    """Trusted internal bridge to the already scoped owner handoff.

    No HTTP route or model/command dispatch; an actual authorized native
    invocation is separate. The archive is verified against live GitHub
    and the existing owner row by the same preparation path.
    """
    import antigravity_provider as provider
    return provider.prepare(DB, request_id, archive)


def owner_review_antigravity_candidate(request, archive, *, returncode, stdout, stderr):
    """Rebind actual provider bytes to the same owner scope before intake.

    No job completion or execution of the returned test code here.
    """
    import antigravity_provider as provider
    return provider.review(DB, request, archive, returncode=returncode,
                           stdout=stdout, stderr=stderr)


def owner_observe_antigravity_delivery(request, archive, *, returncode, stdout, stderr):
    """Observe exact delivered candidate and CI using the existing owner.

    No write, provider start, execution authority or completion. A future
    authorized dispatch must retain its independent test evidence and use
    the existing owner transaction for finalization.
    """
    import antigravity_provider as provider
    return provider.delivery_evidence(DB, request, archive, returncode=returncode,
                                      stdout=stdout, stderr=stderr, at=now())


def route_local_task(task):
    """Trusted internal typed routing; no new process or database writer."""
    import agent_router
    with _ROUTER_OWNER_LOCK:
        return agent_router.dispatch(task, submit=add_job, lookup=_router_lookup)


def route_control_job(kind, title, priority, repeat_seconds, *, origin, source_ref):
    """Private socket's sole-owner callback, preserving the existing protocol."""
    import agent_router
    # Match add_job's established normalization before replay/readback checks.
    # Full ingress validation still precedes any lookup or write.
    def submit(k, t, p, r, **kwargs):
        return add_job(k, title, p, r, **kwargs)

    def lookup(ref):
        return _router_lookup(ref)

    # Validate the unmodified request before normalization (length/type gates).
    import control
    def admitted(k, t, p, r, **kwargs):
        if k == control.SOFTWARE_KIND:
            if APP_SERVER_CONFIGURED or APP_SERVER_RUNTIME is not None:
                import codex_appserver,ai_software,chatgpt_plan_owner
                if type(APP_SERVER_RUNTIME) not in (codex_appserver.Runtime, chatgpt_plan_owner.Runtime):
                    raise ValueError('External App Server not authorized')
                task=codex_jobs.Task(source_ref[len('jocontrol:'):],APP_SERVER_RUNTIME.parent_sha,
                    kind=ai_software.KIND,priority=p,timeout_seconds=APP_SERVER_RUNTIME.timeout_seconds,
                    external_grant_id=APP_SERVER_RUNTIME.grant_id)
                APP_SERVER_RUNTIME.validate(task)
                # Reject at ingress too: no job or single-use grant may be
                # consumed by an adapter without enforceable generation limits.
                if type(APP_SERVER_RUNTIME) is chatgpt_plan_owner.Runtime:
                    if not chatgpt_plan_owner.policy_accepted(APP_SERVER_RUNTIME):
                        raise ValueError('DIRECT_TEXT_POLICY_NOT_ACCEPTED')
                elif not codex_appserver.hard_generation_budget_available(APP_SERVER_RUNTIME):
                    raise ValueError('APPSERVER_HARD_BUDGET_UNAVAILABLE')
                return queue_codex_task(task)
            if CODEX_RUNTIME is not None:
                if LOCAL_SMOKE_RUNTIME is not None or RUNNER_OWNER is not None:
                    raise ValueError('Conflicting software acceptance authority')
                runtime = CODEX_RUNTIME
                if (type(runtime) is not codex_jobs.Runtime or runtime.executor != 'codex' or
                        type(runtime.grant_id) is not str or
                        not re.fullmatch('[0-9a-f]{32}',runtime.grant_id)):
                    raise ValueError('External software acceptance not authorized')
            else:
                runtime = LOCAL_SMOKE_RUNTIME
                if type(runtime) is not codex_jobs.Runtime or runtime.executor != 'local_smoke_v1':
                    raise ValueError('Local software acceptance not authorized')
            if type(runtime) is not codex_jobs.Runtime or runtime.executor not in ('local_smoke_v1','codex'):
                raise ValueError('Software-Abnahme nicht lokal freigegeben')
            if RUNNER_OWNER is None:
                if type(DELIVERY_RUNTIME) is not github_delivery.Runtime:
                    raise ValueError('GitHub-Delivery nicht lokal freigegeben')
                DELIVERY_RUNTIME.validate()
            parent = codex_jobs._git(runtime.source_snapshot,'rev-parse','HEAD')
            import runner_start
            expected_parent = (getattr(RUNNER_OWNER,'profile',None).parent_sha if getattr(RUNNER_OWNER,'profile',None) is not None else runner_start.PARENT) if RUNNER_OWNER is not None else DELIVERY_RUNTIME.parent_sha
            if parent != expected_parent:
                raise ValueError('Software-Abnahme Parent stimmt nicht')
            return queue_codex_task(codex_jobs.Task(
                source_ref[len('jocontrol:'):],parent,
                kind='software_smoke' if runtime.executor=='codex' else 'local_software_smoke',priority=p,
                external_grant_id=runtime.grant_id if runtime.executor=='codex' else None))
        canonical_title = (t or KINDS[k]).strip()[:120]
        with _ROUTER_OWNER_LOCK:
            return agent_router.dispatch_private(k, canonical_title, p, r,
                       submit=submit, lookup=lookup, **kwargs)
    if type(origin) is not str or origin != 'jocontrol':
        raise ValueError('Invalid origin')
    if type(source_ref) is not str or not source_ref.startswith('jocontrol:'):
        raise ValueError('Invalid request ID')
    return control.enqueue(dict(action='queue',kind=kind,title=title,priority=priority,
               repeat_seconds=repeat_seconds,request_id=source_ref[len('jocontrol:'):]), admitted)


def queue_codex_task(task):
    """Trusted owner API only; public/Issue/private legacy kinds stay unchanged."""
    with _ROUTER_OWNER_LOCK:
        with db() as conn:
            if task.kind != 'software_intervals_v1' and RUNNER_OWNER is not None and getattr(RUNNER_OWNER,'profile',None) is not None:
                return RUNNER_OWNER.admit(conn,task,now())
            return codex_jobs.enqueue(conn, task, now())


def cancel_codex_task(job_id):
    with db() as conn:
        return codex_jobs.cancel(conn, job_id, now())


@contextmanager
def project_development_runtime():
    global _PROJECT_DEVELOPMENT
    try:
        configuration = project_development.load_config(CFG, db_path=DB)
    except (OSError, ValueError, RecursionError):
        configuration = None
        print("Project development disabled: authority unavailable", flush=True)
    runtime = project_development.Owner(configuration, db, now)
    try:
        try:
            runtime.recover()
            if configuration is not None:
                _PROJECT_DEVELOPMENT = runtime
        except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
            print("Project development disabled: custody unavailable", flush=True)
        yield
    finally:
        _PROJECT_DEVELOPMENT = None
        runtime.close()


def owner_project_development(envelope):
    runtime = _PROJECT_DEVELOPMENT
    if runtime is None:
        raise ValueError("Project development unavailable")
    return runtime.handle(envelope)


def list_jobs(limit=100):
    with db() as conn:
        rows = conn.execute('''SELECT * FROM jobs WHERE kind != ?
                               ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 WHEN 'paused' THEN 2 ELSE 3 END,
                                        priority DESC, id DESC LIMIT ?''', (project_development.KIND, limit)).fetchall()
        result=[dict(r) for r in rows]
        for item in result:
            if item["kind"]==antigravity_project.KIND:
                item["result"]=json.dumps(antigravity_project.summary(item["result"]),ensure_ascii=False)
        return result


def cmd(args, timeout=12, cwd=None, required_success=False, keep_pytest_summary=False):
    try:
        p = subprocess.run(args, capture_output=True, text=True, errors='replace', timeout=timeout, stdin=subprocess.DEVNULL,
                           cwd=cwd, env={**os.environ, 'LC_ALL': 'C', 'GIT_OPTIONAL_LOCKS': '0',
                           'PYTHONDONTWRITEBYTECODE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'}, check=False)
        raw = f"$ {' '.join(args)}\nExit {p.returncode}\n{p.stdout}{p.stderr}"
        # Required diagnostic proofs may never silently become bounded displays.
        # Only the fixed CPU-smoke caller opts into preserving pytest summaries.
        if required_success and not keep_pytest_summary and len(raw) >= MAX_RESULT:
            raise RuntimeError("Command output truncated or too large")
        result = raw[:MAX_RESULT]
        if keep_pytest_summary and len(raw) > MAX_RESULT:
            summary = run_history.sanitized_pytest_summary(raw)
            if summary:
                suffix = "\n" + summary + "\n"
                result = raw[:MAX_RESULT-len(suffix)] + suffix
        if required_success and p.returncode != 0:
            raise RuntimeError(result if keep_pytest_summary else
                               "Command exited nonzero; verification failed")
        return result[:MAX_RESULT]
    except (OSError, subprocess.TimeoutExpired) as e:
        result = f"$ {' '.join(args)}\nFEHLER: {e}"
        if required_success:
            raise RuntimeError(result) from e
        return result



def git_status_inventory():
    """Classify three fixed local Git status probes; fail on ANY uncertain result.

    Return only sanitized classifications: Git porcelain output can contain
    private filenames, while Git stderr can contain paths or credentials.
    This diagnostic is never a deployment or authorization gate.
    """
    targets = (
        ("JoHome", "/home/jo-operator/JoHome"),
        ("JoStage", "/home/jo-operator/JoStage/JoLightAI"),
        ("JoTasks", "/home/jo-operator/JoTasks"),
    )
    outcomes = []
    all_clean = True
    for label, path in targets:
        args = ["git", "-C", path, "status", "--short"]
        try:
            proc = subprocess.run(
                args, capture_output=True, text=True, errors="replace",
                timeout=8, stdin=subprocess.DEVNULL, check=False,
                env={**os.environ, "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0",
                     "GIT_TERMINAL_PROMPT": "0"},
            )
            if proc.returncode == 0:
                # Never expose porcelain pathnames or stderr to the job log.
                condition = ("warning" if proc.stderr.strip() else
                             "dirty_worktree" if proc.stdout.strip() else "clean")
            else:
                diagnostic = (proc.stderr + "\n" + proc.stdout).lower()
                if "not a git repository" in diagnostic:
                    condition = "not_git_repository"
                elif ("cannot change to" in diagnostic
                      or "no such file or directory" in diagnostic):
                    condition = "path_missing"
                elif any(term in diagnostic for term in (
                    "authentication failed", "could not read username",
                    "could not read password", "permission denied (publickey)",
                    "terminal prompts disabled", "authentication required",
                )):
                    condition = "authentication_failed"
                elif "permission denied" in diagnostic:
                    condition = "permission_denied"
                else:
                    condition = "command_failed"
            code = proc.returncode
        except subprocess.TimeoutExpired:
            condition, code = "timeout", "unknown"
        except OSError:
            condition, code = "execution_error", "unknown"
        if condition != "clean":
            all_clean = False
        outcomes.append(f"{label}: {condition} (exit={code})")

    report = "Git status (read-only; no file paths): " + "; ".join(outcomes)
    if not all_clean:
        raise RuntimeError("Git inventory INCOMPLETE: " + report)
    return report


def run_job(kind):
    if kind == 'autopilot_preflight':
        from autopilot_v1 import run_preflight
        return run_preflight(cmd)
    if kind == 'jolight_cpu_smoke':
        # Static, simulated tests only: no camera discovery, Art-Net or fixture outputs.
        root = '/home/jo-operator/JoStage/JoLightAI'
        return cmd(['nice','-n','15', f'{root}/.venv/bin/python', '-m','pytest', '-q',
                    '-p','no:cacheprovider','--disable-warnings','--maxfail=1',
                    'tests/test_camera_observation.py', 'tests/test_vision_fusion.py',
                    'tests/test_vision_cpu_profiles.py'], timeout=90, cwd=root, required_success=True,
                    keep_pytest_summary=True)
    if kind == 'system':
        return '\n'.join([cmd(['uptime','-p']), cmd(['free','-h']), cmd(['uname','-r'])])[:MAX_RESULT]
    if kind == 'disks':
        return cmd(['df','-h','-x','tmpfs','-x','devtmpfs'])
    if kind == 'gpu':
        return '\n'.join([cmd(['lspci','-nn']), cmd(['nvidia-smi','--query-gpu=name,memory.total,temperature.gpu,power.draw','--format=csv,noheader'])])[:MAX_RESULT]
    if kind == 'services':
        services = ['joenergy-dashboard.service','johome-app.service','jotasks.service']
        return '\n'.join([cmd(['systemctl','--user','is-active',name],timeout=5) for name in services] + [cmd(['ss','-lnt'],timeout=5)])[:MAX_RESULT]
    if kind == 'git':
        return git_status_inventory()
    if kind == 'recovery':
        # Only inspect status files on OS NVMe; NEVER read rescue source disk.
        paths = [Path('/home/jo-operator/JoHome/app/recovery_status.py'), Path('/home/jo-operator/JoStage/system-health/README.md')]
        return '\n'.join(f'{p}: vorhanden={p.exists()}' for p in paths) + '\nKeine Quellplatte gelesen; nur sichere Existenzprüfung.'
    raise ValueError('unbekannter Typ')


def run_next():
    global _DELIVERY_NEXT_POLL, DELIVERY_RUNTIME
    # Existing owner, one bounded local validation recovery, no provider call.
    if codex_jobs.resume_validation_once(db, APP_SERVER_RUNTIME, now):
        return True
    delivery_due = time.monotonic() >= _DELIVERY_NEXT_POLL
    if RUNNER_OWNER is not None and delivery_due:
        _DELIVERY_NEXT_POLL = time.monotonic() + 30
        try:
            DELIVERY_RUNTIME = RUNNER_OWNER.tick(db)
        except Exception as exc:
            import traceback
            frame=traceback.extract_tb(exc.__traceback__)[-1]
            print('Runner lifecycle warning:',type(exc).__name__,Path(frame.filename).name,frame.lineno,flush=True)
            DELIVERY_RUNTIME = None
    if DELIVERY_RUNTIME is not None and delivery_due:
        _DELIVERY_NEXT_POLL = time.monotonic() + 30
        delivery_options = {} if RUNNER_OWNER is None else {"job_id": RUNNER_OWNER.current[0]}
        if github_delivery.tick(db, DELIVERY_RUNTIME, now, **delivery_options):
            return True
    if INTERVALS_DELIVERY_RUNTIME is not None and delivery_due:
        _DELIVERY_NEXT_POLL = time.monotonic() + 30
        if intervals_delivery.tick(db, INTERVALS_DELIVERY_RUNTIME):
            return True
    if antigravity_project.promote_waiting(db, CFG, now()):
        return True
    project_runtime = _PROJECT_DEVELOPMENT
    # Compare priority in the existing queue; the batch is not a second
    # scheduler. Each tick either executes one admitted turn or reads CI.
    with db() as conn:
        next_kind = conn.execute("""SELECT kind FROM jobs WHERE status='queued' AND due <= ?
                         AND (? OR kind != ?) ORDER BY priority DESC,id ASC LIMIT 1""",
                         (time.time(), project_runtime is not None, project_development.KIND)).fetchone()
    if next_kind is not None and next_kind["kind"] == antigravity_batch.KIND:
        return antigravity_batch.tick(db, DB, CFG, now)
    if next_kind is not None and next_kind["kind"] == antigravity_planning.KIND:
        return antigravity_planning.tick(db, CFG, now)
    if next_kind is not None and next_kind["kind"] == antigravity_project.KIND:
        return antigravity_project.tick(db, CFG, now)
    with db() as conn:
        row = conn.execute("""SELECT * FROM jobs WHERE status='queued' AND due <= ?
                              AND kind NOT IN (?,?,?) AND (? OR kind != ?) ORDER BY priority DESC,id ASC LIMIT 1""",
                           (time.time(), antigravity_batch.KIND, antigravity_planning.KIND, antigravity_project.KIND, project_runtime is not None, project_development.KIND)).fetchone()
        if row is None:
            return False
        job_id = row['id']
        start_time = now()
        if row['kind'] in jocontrol_workflow.WORKFLOW_KINDS and (
            row['attempts'] != 0 or row['repeat_seconds'] != 0 or
            conn.execute("SELECT 1 FROM jocontrol_runs WHERE job_id=?", (job_id,)).fetchone()
        ):
            # An old/repeated parent may never rerun, including manual retry.
            conn.execute("""UPDATE jobs SET status='failed',last_outcome='failed',
                            finished=?,result='Workflow replay forbidden',github_synced=0
                            WHERE id=? AND status='queued'""", (start_time, job_id))
            return True
        if row['kind'] != project_development.KIND:
            claimed = conn.execute("UPDATE jobs SET status='running',started=?,attempts=attempts+1 WHERE id=? AND status='queued'", (start_time, job_id))
            if claimed.rowcount != 1:
                return False
        if row['kind'] in jocontrol_workflow.WORKFLOW_KINDS:
            # This entire claim + step audit commits as ONE transaction.
            jocontrol_workflow.prepare(conn, job_id, start_time)
    if row['kind'] == project_development.KIND:
        project_runtime.run(job_id)
        return True
    if row['kind'] == codex_jobs.KIND:
        with db() as conn:
            contract = conn.execute('SELECT contract FROM codex_tasks WHERE job_id=?',(job_id,)).fetchone()
        local = contract and json.loads(contract['contract']).get('kind') == 'local_software_smoke'
        intervals = contract and json.loads(contract['contract']).get('kind') == 'software_intervals_v1'
        runtime = APP_SERVER_RUNTIME if intervals else LOCAL_SMOKE_RUNTIME if local else CODEX_RUNTIME
        codex_jobs.execute(db, job_id, runtime, now)
        return True
    revision, signature = '', ''
    try:
        revision, signature = run_history.provenance() if row['kind'] == run_history.KIND else ('', '')
        result = (jocontrol_workflow.execute(db, job_id, cmd, now)
                  if row['kind'] in jocontrol_workflow.WORKFLOW_KINDS else run_job(row['kind']))
        status = 'done'
    except Exception as exc:
        # Workflow audit failures must reach recovery-only mode; ordinary
        # CPU/provenance exceptions retain PR8's reliable failed finalization.
        if row['kind'] in jocontrol_workflow.WORKFLOW_KINDS and isinstance(exc, sqlite3.Error):
            raise
        result = f'{type(exc).__name__}: {exc}'
        status = 'failed'
        if row['kind'] == run_history.KIND and len(result) > MAX_RESULT:
            summary = run_history.sanitized_pytest_summary(str(exc))
            if summary:
                suffix = "\n" + summary + "\n"
                result = result[:MAX_RESULT-len(suffix)] + suffix
    # A CPU result belongs to its starting checkout only if the same source
    # and selected test contents are still present after execution. On any
    # mismatch or unreadable provenance, retain the result but no attribution.
    if row['kind'] == run_history.KIND and (revision or signature):
        try:
            final_provenance = run_history.provenance()
        except Exception:
            final_provenance = ('', '')
        if final_provenance != (revision, signature):
            revision, signature = '', ''
    with db() as conn:
        # preserve pause/cancel on current jobs if future semantics change
        current = conn.execute('SELECT status FROM jobs WHERE id=?',(job_id,)).fetchone()
        if not current or current['status'] != 'running':
            return True
        if row['kind'] in jocontrol_workflow.WORKFLOW_KINDS and status == 'done':
            # Complete the steps and parent ONLY in the same SQLite commit.
            # A crash before commit will remain 'running' and recover blocked.
            jocontrol_workflow.finalize(conn, job_id, now())
        run_history.capture(conn, job_id=job_id,attempt=row['attempts']+1,
                            kind=row['kind'],status=status,started=start_time,
                            finished=now(),result=result[:MAX_RESULT],
                            revision=revision,signature=signature)
        if row['repeat_seconds'] and row['kind'] not in ('autopilot_preflight', *jocontrol_workflow.WORKFLOW_KINDS):
            # Scheduled jobs must remain scheduled even after a failed run.
            # Preserve the latest outcome for the UI/audit trail.
            conn.execute('''UPDATE jobs SET status='queued',last_outcome=?,finished=?,result=?,due=?,github_synced=0 WHERE id=?''',
                         (status, now(), result[:MAX_RESULT], time.time()+row['repeat_seconds'], job_id))
        else:
            conn.execute('''UPDATE jobs SET status=?,last_outcome=?,finished=?,result=?,github_synced=0 WHERE id=?''',
                         (status, status, now(), result[:MAX_RESULT], job_id))
    print(f'[{now()}] job #{job_id}: {status}', flush=True)
    return True


def gh(*args):
    return subprocess.run(['gh',*args],text=True,capture_output=True,timeout=25,check=False)


def poll_github():
    config = read_conf()
    if not config.get('github_enabled'):
        return
    repo = config.get('github_repo', REPO)
    if repo != REPO:
        return
    try:
        p = gh('issue','list','-R',repo,'--state','open','--label','jotask-queued','--limit','30','--json','number,title,body,author')
    except (OSError, subprocess.TimeoutExpired) as exc:
        # External transport failure is not an owner/storage failure.
        # Return to the normal bounded worker cycle, without a rapid retry.
        print('GitHub poll warning:', type(exc).__name__, flush=True)
        return
    if p.returncode:
        print('GitHub poll warning:', p.stderr[:220], flush=True)
        return
    try:
        items = json.loads(p.stdout)
    except ValueError:
        return
    if not isinstance(items, list):
        return
    for item in items[:30]:
        if not isinstance(item, dict):
            continue
        author = item.get('author')
        login = author.get('login') if isinstance(author, dict) else None
        if not isinstance(login, str) or login.lower() != 'jo-reference-owner':
            continue
        body = item.get('body')
        if not isinstance(body, str) or not body.startswith('JOTASK/1\n') or len(body) > 2000:
            continue
        try:
            data = json.loads(body.split('\n',1)[1])
            if not isinstance(data,dict) or set(data) - {'kind','priority','title'}:
                continue
            num = int(item['number'])
            add_job(data['kind'],data.get('title','') or item['title'],data.get('priority',50),origin='github',source_ref=f'github:{num}')
        except (ValueError,TypeError,KeyError):
            continue
        # The DB unique key prevents duplicate execution if label update fails.
        try:
            p2 = gh('issue','edit',str(num),'-R',repo,'--remove-label','jotask-queued','--add-label','jotask-running')
        except (OSError, subprocess.TimeoutExpired) as exc:
            # The job has already been persisted. Do not replay the edit
            # immediately or delay the local queue with more network calls.
            print('GitHub label warning:', type(exc).__name__, flush=True)
            return
        if p2.returncode:
            print('GitHub label warning:', p2.stderr[:220], flush=True)


# Existing github_synced column: 0 = unsent, 1 = complete,
# -1 = comment delivery uncertain, -2 = comment confirmed / label pending.
# Older owners ignore nonzero values instead of blindly resending them.
GITHUB_COMMENT_UNCERTAIN = -1
GITHUB_LABEL_PENDING = -2


def _github_result_body(row):
    # Stable identity, independent of the time of a sync attempt.
    identity = json.dumps([row["id"], row["source_ref"], row["attempts"],
                           row["status"], row["finished"], row["result"]],
                          ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(identity.encode("ascii")).hexdigest()
    result = row["result"][:7000].replace("```", "` ` `")
    return (f'JoTasks Ergebnis #{row["id"]} | {row["status"]} | {row["finished"] or "unbekannt"}'
            + f'\n\n<!-- jotasks-result-v1:{digest} -->\n\n```text\n{result}\n```')


def _github_sync_transition(row, before, after):
    # Bind every phase update to the exact persisted execution outcome.
    with db() as conn:
        changed = conn.execute("""UPDATE jobs SET github_synced=?
            WHERE id=? AND origin='github' AND source_ref=? AND attempts=?
              AND status=? AND finished IS ? AND result=? AND github_synced=?""",
            (after, row["id"], row["source_ref"], row["attempts"], row["status"],
             row["finished"], row["result"], before)).rowcount
    return changed == 1


def _github_result_seen(number, body):
    # Only a positive exact match from the known owner is evidence.
    # Bounded first page: absence is NOT proof that no comment exists.
    try:
        p = gh("api", "--hostname", "github.com",
               f"repos/{REPO}/issues/{number}/comments?per_page=100&page=1")
        if p.returncode:
            return False
        comments = json.loads(p.stdout)
        if not isinstance(comments, list):
            return False
        return any(isinstance(c, dict) and isinstance(c.get("user"), dict)
                   and c["user"].get("login") == "jo-reference-owner"
                   and c.get("body") == body for c in comments[:100])
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        return False


def _github_sync_create_schema(conn):
    # Additive, single-row scheduling metadata in the existing owner DB.
    # No job state, execution authority or delivery proof lives here.
    conn.execute("""CREATE TABLE IF NOT EXISTS legacy_github_sync_schedule (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        fresh_cursor INTEGER NOT NULL CHECK(typeof(fresh_cursor)='integer' AND fresh_cursor>=0),
        pending_cursor INTEGER NOT NULL CHECK(typeof(pending_cursor)='integer' AND pending_cursor>=0),
        pending_first INTEGER NOT NULL CHECK(pending_first IN (0,1))
    )""")
    conn.execute("""INSERT OR IGNORE INTO legacy_github_sync_schedule
        (singleton,fresh_cursor,pending_cursor,pending_first) VALUES (1,0,0,0)""")


def _github_sync_checkpoint(row):
    # Commit the attempt position before any external action. A crash here
    # can delay this row for one rotation, but cannot confirm or replay it.
    with db() as conn:
        if row["github_synced"] == 0:
            changed = conn.execute("""UPDATE legacy_github_sync_schedule
                SET fresh_cursor=? WHERE singleton=1""", (row["id"],)).rowcount
        else:
            changed = conn.execute("""UPDATE legacy_github_sync_schedule
                SET pending_cursor=? WHERE singleton=1""", (row["id"],)).rowcount
        if changed != 1:
            raise sqlite3.DatabaseError("missing legacy GitHub sync schedule")


def sync_github():
    """Run a bounded sync cycle using restart-durable scheduling metadata."""
    config = read_conf()
    if not config.get("github_enabled") or config.get("github_repo", REPO) != REPO:
        return
    with db() as conn:
        # The existing single worker owns this cursor. No network calls are
        # made while the SQLite transaction is open.
        conn.execute("BEGIN")
        schedule = conn.execute("""SELECT fresh_cursor,pending_cursor,pending_first
            FROM legacy_github_sync_schedule WHERE singleton=1""").fetchone()
        if schedule is None:
            raise sqlite3.DatabaseError("missing legacy GitHub sync schedule")
        fresh = conn.execute("""SELECT * FROM jobs WHERE origin='github'
            AND github_synced=0 AND status IN ('done','failed')
            ORDER BY CASE WHEN id>? THEN 0 ELSE 1 END,id LIMIT 3""",
            (schedule["fresh_cursor"],)).fetchall()
        # Rotate both lanes, including malformed fresh rows and both
        # pending phases, without increasing the existing network budget.
        pending = conn.execute("""SELECT * FROM jobs WHERE origin='github'
            AND github_synced IN (-1,-2) AND status IN ('done','failed')
            ORDER BY CASE WHEN id>? THEN 0 ELSE 1 END,id LIMIT 2""",
            (schedule["pending_cursor"],)).fetchall()
        pending_cursor = schedule["pending_cursor"]
        if fresh or pending:
            # Flip lane preference durably before any external action.
            # Even a process death on the first attempt cannot reset it.
            conn.execute("""UPDATE legacy_github_sync_schedule
                SET pending_first=1-pending_first WHERE singleton=1""")
    rows = [*pending, *fresh] if schedule["pending_first"] else [*fresh, *pending]
    for row in rows:
        _github_sync_checkpoint(row)
        if row["github_synced"] in (GITHUB_COMMENT_UNCERTAIN, GITHUB_LABEL_PENDING):
            pending_cursor = row["id"]
        ref = row["source_ref"]
        if not isinstance(ref, str) or not re.fullmatch(r"github:[1-9][0-9]{0,15}", ref):
            continue
        num = ref.split(":", 1)[1]
        status = row["status"]
        body = _github_result_body(row)
        phase = row["github_synced"]
        if phase == 0:
            # Commit the uncertainty marker BEFORE the non-idempotent POST.
            # A crash at any subsequent point cannot trigger another POST.
            if not _github_sync_transition(row, 0, GITHUB_COMMENT_UNCERTAIN):
                continue
            try:
                p = gh("issue", "comment", num, "-R", REPO, "--body", body)
            except (OSError, subprocess.TimeoutExpired) as exc:
                print("GitHub comment uncertain:", type(exc).__name__, flush=True)
                return pending_cursor
            if p.returncode:
                print("GitHub comment delivery uncertain", flush=True)
                continue
            if not _github_sync_transition(row, GITHUB_COMMENT_UNCERTAIN, GITHUB_LABEL_PENDING):
                continue
        elif phase == GITHUB_COMMENT_UNCERTAIN:
            if not _github_result_seen(num, body):
                continue
            if not _github_sync_transition(row, GITHUB_COMMENT_UNCERTAIN, GITHUB_LABEL_PENDING):
                continue
        # The comment is confirmed. Retrying a status label is idempotent.
        try:
            p = gh("issue", "edit", num, "-R", REPO, "--remove-label",
                   "jotask-running", "--add-label",
                   "jotask-done" if status == "done" else "jotask-failed")
        except (OSError, subprocess.TimeoutExpired) as exc:
            print("GitHub label pending:", type(exc).__name__, flush=True)
            return pending_cursor
        if p.returncode:
            print("GitHub label pending", flush=True)
            continue
        _github_sync_transition(row, GITHUB_LABEL_PENDING, 1)
    return pending_cursor


def worker(stop):
    last_poll = 0
    last_handoff_watch = time.monotonic()
    handoff_cursor = 0
    last_schedule_tick = None
    needs_recovery = False
    while not stop.wait(2):
        try:
            if needs_recovery:
                # A failed SQLite final commit may have left an A2 parent
                # running. Do not execute another queued job until recovery
                # is durably recorded. If storage is still full, retry only
                # this bounded database update on the next worker cycle.
                with db() as conn:
                    jocontrol_workflow.recover_abandoned(conn, now())
                    codex_jobs.recover(conn, now())
                    antigravity_batch.recover(conn, now())
                    antigravity_planning.recover(conn, now())
                    antigravity_project.recover(conn, now())
                if _PROJECT_DEVELOPMENT is not None:
                    _PROJECT_DEVELOPMENT.recover()
                needs_recovery = False
            polled = time.monotonic() - last_poll >= 90
            if polled:
                poll_github()
                last_poll = time.monotonic()
            if time.monotonic() - last_handoff_watch >= 180:
                # One opted-in Work handoff; no new engine, queue or model.
                last_handoff_watch = time.monotonic()
                handoff_cursor = jocontrol_handoff.monitor_once(
                    db, jocontrol_handoff.limited_gh, now(), handoff_cursor)
            if _PROJECT_DEVELOPMENT is not None:
                tick = time.monotonic()
                if last_schedule_tick is None or tick-last_schedule_tick >= 60:
                    last_schedule_tick = tick
                    try:
                        _PROJECT_DEVELOPMENT.schedule_tick()
                    except (ValueError, OSError):
                        # No scheduled admission on malformed evidence/history.
                        # Keep unrelated local work moving; SQLite errors still
                        # reach the existing worker recovery path.
                        print("Scheduled project tick denied", flush=True)
            ran = run_next()
            # A local job or a completed poll triggers one sync attempt.
            # Do not use a narrow elapsed-time window: other work or a
            # slow handoff watch may have consumed it before we get here.
            if ran or polled:
                sync_github()
        except Exception as e:
            needs_recovery = True
            print('Worker warning:',type(e).__name__,flush=True)


# The interface deliberately contains no arbitrary shell, code, or file-edit endpoint.
SESSIONS = {}
# In-memory provenance from a successful existing /api/login password check.
# No new credential, cookie or durable grant. An old session is not reauth.
RECENT_LOGIN = {}
RECENT_LOGIN_LOCK = threading.Lock()
RECENT_LOGIN_SECONDS = 300

def remember_verified_login(token):
    with RECENT_LOGIN_LOCK:
        stamp = time.monotonic()
        for old, issued in list(RECENT_LOGIN.items()):
            if not (0 <= stamp-issued < RECENT_LOGIN_SECONDS):
                del RECENT_LOGIN[old]
        RECENT_LOGIN[token] = stamp

def fresh_session_login(token):
    with RECENT_LOGIN_LOCK:
        stamp = RECENT_LOGIN.get(token)
        return (stamp is not None and SESSIONS.get(token,0)>time.time()
                and 0 <= time.monotonic()-stamp < RECENT_LOGIN_SECONDS)

def forget_verified_login(token):
    with RECENT_LOGIN_LOCK:
        RECENT_LOGIN.pop(token,None)

ATTEMPTS = []
DEVELOPMENT_QUEUE_ATTEMPTS = []
DEVELOPMENT_QUEUE_LOCK = threading.Lock()


def _development_write_allowed():
    with DEVELOPMENT_QUEUE_LOCK:
        tick = time.monotonic()
        DEVELOPMENT_QUEUE_ATTEMPTS[:] = [t for t in DEVELOPMENT_QUEUE_ATTEMPTS if tick-t < 60]
        if len(DEVELOPMENT_QUEUE_ATTEMPTS) >= 5:
            return False
        DEVELOPMENT_QUEUE_ATTEMPTS.append(tick)
        return True


def _development_enqueue(data):
    import control
    if not _development_write_allowed():
        return 429, {"error": "Zu viele Anfragen. Bitte später erneut versuchen"}
    try:
        job_id = control.enqueue(dict(action="queue", **data), add=route_control_job)
        if type(job_id) is not int or job_id < 1:
            raise RuntimeError("Invalid owner receipt")
        return 201, {"ok": True, "id": job_id}
    except (ValueError, TypeError):
        return 400, {"error": "Auftrag nicht zugelassen"}
    except Exception:
        return 503, {"error": "Auftrag wurde nicht bestätigt"}


def _development_receipt(data):
    """Read back a matching persisted job without rechecking or spending a grant."""
    import control
    from jocontrol_tasks import open_read_only
    kind, request_id = data["kind"], data["request_id"]
    if kind == control.SOFTWARE_KIND:
        with closing(open_read_only(DB)) as conn:
            row = conn.execute(
                """SELECT j.id,j.kind,j.origin,j.priority,j.repeat_seconds,j.source_ref,c.contract
                   FROM codex_tasks c JOIN jobs j ON j.id=c.job_id WHERE c.request_id=?""",
                (request_id,)).fetchone()
        if row is None:
            return None
        try:
            task = codex_jobs.Task(**json.loads(row["contract"]))
        except TypeError as exc:
            raise ValueError("INVALID_CODEX_CONTRACT") from exc
        task.validate()
        if (task.request_id == request_id and task.priority == data["priority"]
                and task.kind in ("local_software_smoke", "software_smoke", "software_intervals_v1")
                and row["kind"] == codex_jobs.KIND and row["origin"] == "codex_owner"
                and row["priority"] == task.priority and row["repeat_seconds"] == 0
                and row["source_ref"] == "codex-owner-v1:" + request_id):
            return row["id"]
    else:
        import agent_router
        ref = "jocontrol:" + request_id
        with closing(open_read_only(DB)) as conn:
            row = _job_by_ref(conn, ref)
        if row is None:
            return None
        title = (data["title"] or KINDS[kind]).strip()[:120]
        if agent_router._same_existing(row, ref, kind, title, data["priority"],
                                      data["repeat_seconds"], "jocontrol"):
            return row["id"]
    raise ValueError("REQUEST_ID_CONFLICT")


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = 'JoTasks/0.1'

    def log_message(self, fmt, *args):
        # prevent accidental logging of session cookie or credentials
        sys.stderr.write('%s %s\n' % (self.log_date_time_string(),fmt % args))

    def log_request(self, code="-", size="-"):
        path = getattr(self, "path", "")
        for route in (project_remote.PATH, project_mobile.PATH):
            if path.startswith(route):
                self.log_message("%s %s %s", self.command, route, str(code))
                return
        super().log_request(code, size)

    def reply(self, code, obj, cookie=None):
        data = json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        if cookie is not None:
            self.send_header('Set-Cookie',cookie)
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def session_token(self):
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(self.headers.get('Cookie',''))
            token = jar['jt_session'].value
        except (KeyError, http.cookies.CookieError):
            return ""
        return token

    def authorized(self):
        return SESSIONS.get(self.session_token(),0) > time.time()

    def check_origin(self):
        # JSON mutations also require the existing custom header.
        return (self.headers.get('X-JoTasks', '') == '1'
                and trusted_https_post_origin(self.headers))

    def development_response(self, status, page=b"", *, location=None, cookie=None,
                             handoff_script=False):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'self'; " +
                         ("script-src 'self'; " if handoff_script else "") +
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if location is not None:
            self.send_header("Location", location)
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def handoff_post(self, path, fields):
        import jocontrol_view
        request_id = fields.get("request_id", "")
        location = "/development"
        if not _development_write_allowed():
            self.development_response(429, jocontrol_view.form_notice("Bitte später erneut versuchen."))
            return
        try:
            if path == "/development/handoff/start":
                with db() as conn:
                    request_id = jocontrol_handoff.start(conn, fields, now())
            elif path == "/development/handoff/issue-preview":
                if fields:
                    raise ValueError("Auftragsformat ungültig.")
                preview = owner_preview_work_issue()
                if not self.authorized():
                    self.reply(401, {"error": "Anmeldung erforderlich"})
                    return
                self.development_response(200, jocontrol_view.issue_preview_page(
                    preview, csrf=jocontrol_forms.csrf_token(self.session_token())))
                return
            elif path == "/development/handoff/issue-register":
                request_id = owner_register_work_issue(fields, session_check=self.authorized)
            elif path in ("/development/handoff/project-preview",
                          "/development/handoff/project-register"):
                import project_work_reader as reader
                confirm = path.endswith("/project-register")
                issue, pr = reader.numbers(fields, confirm=confirm)
                proposal, snapshots, reviewed = reader.read_review(issue, pr)
                if not self.authorized():
                    self.reply(401, {"error": "Anmeldung erforderlich"})
                    return
                if not confirm:
                    self.development_response(200, jocontrol_view.project_review_page(
                        reviewed, csrf=jocontrol_forms.csrf_token(self.session_token())))
                    return
                result = owner_register_project_review(proposal, **snapshots,
                    confirmed_scope=fields["scope_sha256"], session_check=self.authorized)
                self.development_response(200, jocontrol_view.form_notice(
                    "Prüfauftrag #" + str(result["job_id"]) +
                    " pausiert registriert. Keine Ausführungsfreigabe."))
                return
            elif path == "/development/handoff/work-event":
                if set(fields) != {"request_id"} or not jocontrol_handoff.REQUEST_ID.fullmatch(request_id):
                    raise ValueError("Auftragsformat ungültig.")
                location += "?handoff=" + request_id
                observation = owner_observe_work_event(request_id)
                if not self.authorized():
                    self.reply(401, {"error": "Anmeldung erforderlich"})
                    return
                self.development_response(200, jocontrol_view.work_event_page(
                    observation, request_id))
                return
            elif path == "/development/handoff/work-prepare":
                if set(fields) != {"request_id"} or not jocontrol_handoff.REQUEST_ID.fullmatch(request_id):
                    raise ValueError("Auftragsformat ungültig.")
                location += "?handoff=" + request_id
                owner_prepare_work_pilot(request_id, session_check=self.authorized)
            else:
                fields.pop("request_id", None)
                with db() as conn:
                    row = jocontrol_handoff.load(conn, request_id)
                if row is None or row["status"] not in ("paused", "done"):
                    raise jocontrol_handoff.Conflict("Kein passender offener Auftrag.")
                location += "?handoff=" + request_id
                if path == "/development/handoff/auto-check":
                    if fields:
                        raise ValueError("Auftragsformat ungültig.")
                    proof = jocontrol_handoff.auto_evidence(
                        row["record"] | {"request_id": request_id}, gh, now())
                else:
                    proof = jocontrol_handoff.evidence(
                        fields, row["record"] | {"request_id": request_id}, gh, now())
                with db() as conn:
                    jocontrol_handoff.save(conn, row, proof, now())
        except jocontrol_handoff.Conflict as exc:
            self.development_response(409, jocontrol_view.form_notice(str(exc), location))
        except ValueError as exc:
            self.development_response(400, jocontrol_view.form_notice(str(exc), location))
        except (sqlite3.Error, OSError):
            self.development_response(503, jocontrol_view.form_notice(
                "Rückmeldung derzeit nicht prüfbar. Bitte später erneut versuchen.", location))
        else:
            self.development_response(303, location="/development?handoff=" + request_id)

    def approval_post(self, path, fields):
        """A bounded, reauthenticated LOCAL B1c audit via existing HTTPS auth.

        Precondition: development_post() already verified the session, Host,
        Origin and CSRF; a request body is never trusted for operator identity
        or HMAC key. This doesn't start Work/Codex/Gemini/host commands.
        """
        import jocontrol_view
        from software_change_issuer_b1b import IssuerRejected
        from jocontrol_owner_approval import IntakeBlocked
        request_id = fields.get("request_id", "")
        if not jocontrol_handoff.REQUEST_ID.fullmatch(request_id):
            self.development_response(400, jocontrol_view.form_notice(
                "Ungültige Auftragskennung."))
            return
        location = "/development?handoff=" + request_id
        if not _development_write_allowed():
            self.development_response(429, jocontrol_view.form_notice(
                "Zu viele Anfragen. Bitte später erneut versuchen.", location))
            return
        if not jocontrol_approval_http.ready(CFG):
            # Key removal/replacement invalidates any outstanding in-process
            # approval preview, including when this is the confirm POST.
            jocontrol_approval_http.discard(self.session_token())
            self.development_response(503, jocontrol_view.form_notice(
                "Lokaler Freigabeschlüssel ist nicht bereitgestellt.", location))
            return
        try:
            token = self.session_token()
            if path == "/development/approval/preview":
                if set(fields) != {"request_id"}:
                    raise ValueError("INVALID_APPROVAL_FORM")
                trusted_session = object()
                preview = owner_preview_scoped_approval(
                    request_id, trusted_session=trusted_session)
                jocontrol_approval_http.store(
                    token, request_id, trusted_session, preview)
            elif path == "/development/approval/confirm":
                if set(fields) != {"request_id", "password", "confirmation"}:
                    raise ValueError("INVALID_APPROVAL_FORM")
                # Take first: any error/retry must start from a new, externally
                # reverified preview. No browser-controlled preview object.
                trusted_session, trusted_state = jocontrol_approval_http.take(
                    token, request_id)
                key = jocontrol_approval_http.read_key(CFG)
                try:
                    owner_confirm_scoped_approval(
                        request_id,
                        trusted_session=trusted_session,
                        trusted_preview_state=trusted_state,
                        trusted_key=key, trusted_now=int(time.time()),
                        session_authenticated=self.authorized(),
                        csrf_origin_verified=trusted_https_post_origin(self.headers),
                        password=fields["password"],
                        confirmation=fields["confirmation"])
                finally:
                    del key
            else:
                raise ValueError("INVALID_APPROVAL_ROUTE")
        except (ValueError, IssuerRejected, IntakeBlocked):
            self.development_response(409, jocontrol_view.form_notice(
                "Lokale Freigabe verweigert. Bitte Umfang, Sitzung und Passwort prüfen.",
                location))
        except (sqlite3.Error, OSError):
            self.development_response(503, jocontrol_view.form_notice(
                "Freigabeprüfung vorübergehend nicht verfügbar.", location))
        else:
            self.development_response(303, location=location)

    def correction_approval_post(self,path,fields):
        """Existing authenticated development POST ingress; no dispatch."""
        import jocontrol_view
        job_id=fields.get("job_id","")
        if not re.fullmatch(r"[1-9][0-9]{0,17}",job_id):
            self.development_response(400,jocontrol_view.form_notice("Ungültiger Auftrag."))
            return
        job_id=int(job_id)
        if not _development_write_allowed():
            self.development_response(429,jocontrol_view.form_notice("Zu viele Anfragen."))
            return
        token=self.session_token()
        try:
            key=jocontrol_approval_http.read_key(CFG)
        except jocontrol_approval_http.ApprovalUnavailable:
            jocontrol_approval_http.discard(token)
            self.development_response(503,jocontrol_view.form_notice("Lokaler Freigabeschlüssel fehlt."))
            return
        try:
            if path=="/development/correction/preview" and set(fields)=={"job_id"}:
                draft,parent=_owner_correction_inputs(job_id)
                confirmation=jocontrol_approval_http.store_correction(token,draft,key)
                self.development_response(200,jocontrol_view.correction_preview_page(
                    draft,confirmation,jocontrol_forms.csrf_token(token)))
                return
            if path=="/development/correction/confirm" and set(fields)=={"job_id","password","confirmation"}:
                owner_confirm_correction(job_id,session_token=token,trusted_key=key,
                    password=fields["password"],confirmation=fields["confirmation"])
            else:
                raise ValueError("CORRECTION_FORM_INVALID")
        except (ValueError,TypeError,KeyError,AttributeError):
            jocontrol_approval_http.discard(token)
            self.development_response(409,jocontrol_view.form_notice("Zustimmung verweigert. Vorschau erneut prüfen."))
        except (OSError,sqlite3.Error,RuntimeError,subprocess.SubprocessError):
            jocontrol_approval_http.discard(token)
            self.development_response(503,jocontrol_view.form_notice("Zustimmungsprüfung nicht verfügbar."))
        else:
            self.development_response(303,location="/development")
        finally:
            del key

    def project_scope_post(self,path,fields):
        import jocontrol_view
        import project_scope_audit as audit
        value=fields.get("job_id","")
        if not re.fullmatch(r"[1-9][0-9]{0,17}",value):
            self.development_response(400,jocontrol_view.form_notice("Ungültiger Auftrag."))
            return
        job_id=int(value)
        if not _development_write_allowed():
            self.development_response(429,jocontrol_view.form_notice("Zu viele Anfragen."))
            return
        token=self.session_token()
        try:
            key=jocontrol_approval_http.read_key(CFG)
        except jocontrol_approval_http.ApprovalUnavailable:
            jocontrol_approval_http.discard(token)
            self.development_response(503,jocontrol_view.form_notice("Lokaler Freigabeschlüssel fehlt."))
            return
        try:
            if path=="/development/project-scope/preview" and set(fields)=={"job_id"}:
                _,record,original=_project_scope_inputs(job_id)
                if not self.authorized():
                    raise ValueError("PROJECT_SESSION_EXPIRED")
                draft=audit.draft(job_id,record,original)
                confirmation=jocontrol_approval_http.store_project(token,draft,key)
                self.development_response(200,jocontrol_view.project_scope_page(
                    draft,confirmation,jocontrol_forms.csrf_token(token)))
                return
            if path=="/development/project-scope/confirm" and set(fields)=={"job_id","password","confirmation"}:
                owner_confirm_project_scope(job_id,session_token=token,trusted_key=key,
                    password=fields["password"],confirmation=fields["confirmation"])
            else:
                raise ValueError("PROJECT_SCOPE_FORM_INVALID")
        except (ValueError,TypeError,KeyError,AttributeError):
            jocontrol_approval_http.discard(token)
            self.development_response(409,jocontrol_view.form_notice("Projektumfang nicht bestätigt."))
        except (OSError,sqlite3.Error,RuntimeError,subprocess.SubprocessError):
            jocontrol_approval_http.discard(token)
            self.development_response(503,jocontrol_view.form_notice("Projektprüfung nicht verfügbar."))
        else:
            self.development_response(303,location="/development")
        finally:
            del key

    def native_batch_post(self, path, fields):
        """Existing authenticated, CSRF-checked, rate-limited owner entry."""
        import jocontrol_view
        if not _development_write_allowed():
            self.development_response(429, jocontrol_view.form_notice("Zu viele Anfragen."))
            return
        try:
            if path.endswith("/preview"):
                if set(fields) not in (set(),{"expected_batch_sha256"}):
                    raise ValueError("NATIVE_FORM")
                plan, phrase = antigravity_batch.preview(CFG, self.session_token(),
                    expected_digest=fields.get("expected_batch_sha256")) if fields else antigravity_batch.preview(CFG,self.session_token())
                if not self.authorized():
                    raise ValueError("NATIVE_SESSION_EXPIRED")
                self.development_response(200, jocontrol_view.native_batch_page(
                    plan, phrase, jocontrol_forms.csrf_token(self.session_token()),
                    fresh_login=fresh_session_login(self.session_token()),
                    permission=antigravity_batch.permission_status(db,plan)))
                return
            if path.endswith("/permission"):
                operation=fields.get("operation")
                required={"operation","generation"}
                if operation=="activate":required|={"plan_sha256","confirmation"}
                if (operation not in ("activate","revoke") or
                    set(fields) not in (required,required|({"password"} if operation=="activate" else set())) or
                    not re.fullmatch(r"0|[1-9][0-9]{0,17}",fields["generation"])):
                    raise ValueError("NATIVE_PERMISSION_FORM")
                antigravity_batch.change_permission(db,CFG,self.session_token(),
                    operation=operation,generation=int(fields["generation"]),session_check=self.authorized,
                    origin_verified=trusted_https_post_origin(self.headers),at=now(),
                    supplied_digest=fields.get("plan_sha256",""),
                    supplied_confirmation=fields.get("confirmation",""),
                    password=fields.get("password"),password_verifier=verify_password,
                    recent_login_check=lambda:fresh_session_login(self.session_token()))
                self.development_response(303,location="/development")
                return
            if set(fields) not in ({"plan_sha256","confirmation"},
                                   {"plan_sha256","confirmation","password"},
                                   {"plan_sha256","confirmation","permission_generation"}):
                raise ValueError("NATIVE_FORM")
            generation=fields.get("permission_generation")
            if generation is not None and not re.fullmatch(r"[1-9][0-9]{0,17}",generation):
                raise ValueError("NATIVE_PERMISSION_FORM")
            key = jocontrol_approval_http.read_key(CFG)
            parent = antigravity_batch.admit(db, CFG, self.session_token(),
                supplied_digest=fields["plan_sha256"],supplied_confirmation=fields["confirmation"],
                password=fields.get("password"),password_verifier=verify_password,
                session_check=self.authorized,origin_verified=trusted_https_post_origin(self.headers),
                recent_login_check=lambda: fresh_session_login(self.session_token()),
                key=key,at=now(),permission_generation=int(generation) if generation is not None else None)
            self.development_response(303,location="/development")
        except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,RuntimeError,subprocess.SubprocessError):
            self.development_response(409,jocontrol_view.form_notice(
                "Gemeinsamer Auftrag nicht aufgenommen. Umfang, Freigabe und Quellen erneut pruefen."))

    def development_post(self, path):
        import jocontrol_view
        if not trusted_https_post_origin(self.headers):
            self.reply(403, {"error": "Ursprungsschutz"})
            return
        if not self.authorized():
            self.reply(401, {"error": "Anmeldung erforderlich"})
            return
        try:
            fields = jocontrol_forms.read_form(self.headers, self.rfile)
        except ValueError:
            self.reply(400, {"error": "Ungültiges Formular"})
            return
        csrf = fields.pop("csrf", "")
        if not csrf.isascii() or not hmac.compare_digest(csrf, jocontrol_forms.csrf_token(self.session_token())):
            self.reply(403, {"error": "Ursprungsschutz"})
            return
        if path in ("/development/project-scope/preview","/development/project-scope/confirm"):
            self.project_scope_post(path,fields)
            return
        if path in ("/development/correction/preview","/development/correction/confirm"):
            self.correction_approval_post(path,fields)
            return
        if path in ("/development/approval/preview",
                    "/development/approval/confirm"):
            self.approval_post(path, fields)
            return
        if path=="/development/native/prepare-drafts":
            if not _development_write_allowed():
                self.development_response(429,jocontrol_view.form_notice("Zu viele Anfragen."))
                return
            try:
                import antigravity_preparation as prep
                if (set(fields)!={"job_id","plan_sha256","public_ack"}
                    or not re.fullmatch(r"[1-9][0-9]{0,17}",fields["job_id"])
                    or not re.fullmatch(r"[a-f0-9]{64}",fields["plan_sha256"])
                    or fields["public_ack"]!="on"):raise ValueError("NATIVE_PREP_FORM")
                parent=prep.admit(db,CFG,int(fields["job_id"]),fields["plan_sha256"],
                    session_check=self.authorized,origin_verified=trusted_https_post_origin(self.headers),
                    key=jocontrol_approval_http.read_key(CFG),at=now())
                self.development_response(303,location="/development")
            except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,RuntimeError,subprocess.SubprocessError):
                self.development_response(409,jocontrol_view.form_notice("Öffentliche Auftragsvorbereitung nicht aufgenommen."))
            return
        if path=="/development/native/backlog":
            if not _development_write_allowed():
                self.development_response(429,jocontrol_view.form_notice("Zu viele Anfragen."))
                return
            try:
                key=jocontrol_approval_http.read_key(CFG)
                if set(fields) in ({"goal","request_id"},{"goal","request_id","automatic"}):
                    goal=fields["goal"].replace("\r\n","\n").strip()
                    is_batch=goal.startswith(antigravity_project.WORKLIST_PREFIX+"\n")
                    if "automatic" in fields and (fields["automatic"]!="on" or not is_batch):
                        raise ValueError("PROJECT_BACKLOG_SCOPE")
                    args=dict(session_check=self.authorized,origin_verified=True,key=key,at=now())
                    if is_batch:
                        antigravity_project.admit_waiting_batch(db,CFG,goal,fields["request_id"],
                            automatic=fields.get("automatic")=="on",**args)
                    else:
                        antigravity_project.admit_waiting(db,CFG,goal,fields["request_id"],**args)
                elif set(fields)=={"job_id","operation"} and re.fullmatch(r"[1-9][0-9]{0,17}",fields["job_id"]):
                    antigravity_project.change_waiting(db,int(fields["job_id"]),fields["operation"],session_check=self.authorized,origin_verified=True,key=key,at=now())
                else:raise ValueError("PROJECT_BACKLOG_SCOPE")
                self.development_response(303,location="/development")
            except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,RuntimeError,subprocess.SubprocessError) as exc:
                msg={"PROJECT_BACKLOG_DUPLICATE":"Dieser Auftrag ist bereits vorgemerkt oder aktiv.","PROJECT_BACKLOG_CHANGED":"Der Auftrag wartet nicht mehr; bitte Status aktualisieren.","PROJECT_PROVIDERS_UNAVAILABLE":"Kein KI-Anbieter verfügbar."}.get(str(exc),"Auftrag nicht vorgemerkt. Projekt, Umfang und Anbieter prüfen.")
                self.development_response(409,jocontrol_view.form_notice(msg))
            return
        if path=="/development/native/plan":
            if not _development_write_allowed():
                self.development_response(429,jocontrol_view.form_notice("Zu viele Anfragen."))
                return
            try:
                if (not {"goal","request_id"}<=set(fields)<={"goal","request_id","integrate_tests","decompose_tests","integrate_code","integrate_guards","automatic"}
                    or any(fields[k]!="on" for k in ("integrate_tests","decompose_tests","integrate_code","integrate_guards","automatic") if k in fields)):
                    raise ValueError("NATIVE_PLAN_FORM")
                decompose=fields.get("decompose_tests")=="on"
                integrate=decompose or fields.get("integrate_tests")=="on"
                integrate_code=fields.get("integrate_code")=="on"
                integrate_guards=fields.get("integrate_guards")=="on"
                automatic=fields.get("automatic")=="on"
                if sum((integrate,integrate_code,integrate_guards,automatic))>1:raise ValueError("PROJECT_CODE_SCOPE")
                goal=fields["goal"].strip()
                fallback=False
                review=antigravity_project.integration
                reference=review.REVIEW_REFERENCE.fullmatch(goal)
                pinned=review.reviewed_pin(goal)
                if automatic and reference is not None:
                    remote=antigravity_project.GitHub(reference[1].lower())
                    preview=review.review_snapshot(remote,int(reference[2]))
                    self.development_response(200,jocontrol_view.reviewed_pr_preview(preview,fields["request_id"],csrf))
                    return
                if automatic and pinned is not None:
                    antigravity_project.admit_reviewed(db,CFG,goal,fields["request_id"],
                        session_check=self.authorized,origin_verified=trusted_https_post_origin(self.headers),
                        key=jocontrol_approval_http.read_key(CFG),at=now())
                    self.development_response(303,location="/development")
                    return
                if reference is not None or pinned is not None:
                    raise ValueError("PROJECT_REVIEW_PIN_REQUIRED")
                if automatic and goal.startswith(antigravity_project.WORKLIST_PREFIX):
                    # HTML forms may encode textarea/hidden-value newlines as CRLF.
                    goal=goal.replace("\r\n","\n")
                    antigravity_project.admit_worklist(db,CFG,goal,fields["request_id"],
                        session_check=self.authorized,origin_verified=trusted_https_post_origin(self.headers),
                        key=jocontrol_approval_http.read_key(CFG),at=now())
                    self.development_response(303,location="/development")
                    return
                if automatic:
                    goal,selection=antigravity_project.simple_admission(goal)
                    integrate=selection["integrate_tests"];decompose=selection["decompose"]
                    integrate_code=selection["integrate_code"];integrate_guards=selection["integrate_guards"]
                    fallback=selection["automatic_fallback"]
                source_merge=integrate_code or integrate_guards
                matches=antigravity_project.project_matches(goal)
                if len(matches)>1:
                    raise ValueError("PROJECT_MULTIPLE_REPOSITORIES")
                if antigravity_project.ORDER_SEPARATOR.search(goal) and (not (integrate or source_merge) or len(matches)!=1):
                    raise ValueError("PROJECT_ORDER_SCOPE")
                if antigravity_project.requested_provider(goal)=="codex" and not matches:
                    raise ValueError("PROJECT_CODEX_SCOPE")
                if (antigravity_project.requested_copilot(goal) or antigravity_project.requested_mistral(goal)) and not matches:
                    raise ValueError("PROJECT_EXTRA_PROVIDER_DRAFT_ONLY")
                if antigravity_project.requested_work(goal) and not matches:
                    raise ValueError("PROJECT_WORK_SCOPE")
                if integrate and (len(matches)!=1 or matches[0] not in antigravity_project.integration.NEW_ACTIONS):
                    raise ValueError("PROJECT_INTEGRATION_SCOPE")
                if source_merge and not (matches==["jodiag"] or (matches==["jodata"] and integrate_guards)):
                    raise ValueError("PROJECT_CODE_SCOPE")
                handler=antigravity_project if matches else antigravity_planning
                options={"integrate_tests":integrate,"decompose":decompose,"integrate_code":integrate_code,"integrate_guards":integrate_guards,"automatic_fallback":fallback} if matches else {}
                parent=handler.admit(db,CFG,goal,fields["request_id"],
                    session_check=self.authorized,origin_verified=trusted_https_post_origin(self.headers),
                    key=jocontrol_approval_http.read_key(CFG),at=now(),**options)
                self.development_response(303,location="/development")
            except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,RuntimeError,subprocess.SubprocessError) as exc:
                message = {
                    "NATIVE_PLAN_BUSY": "Ein Entwicklungsauftrag läuft bereits. Den aktuellen Status findest du direkt auf der Startseite.",
                    "PROJECT_WORK_SCOPE": "Work ist zunächst nur für die öffentlichen Projekte JoData, JoDiag und Jo-System vorgesehen.",
                    "PROJECT_WORK_DISABLED": "Work befindet sich noch in der Abnahme oder ist deaktiviert. Kein Auftrag gestartet.",
                    "PROJECT_SELECTED_PROVIDER_UNAVAILABLE": "Die ausdrücklich gewählte KI ist lokal nicht einsatzbereit. Bitte den Anbieterstatus prüfen.",
                    "PROJECT_PROVIDERS_UNAVAILABLE": "Kein verfügbarer KI-Anbieter erkannt. Kein KI-Auftrag gestartet.",
                    "PROJECT_CODEX_SCOPE": "Codex ist zunächst für die öffentlichen Projekte JoData, JoDiag und Jo-System vorgesehen.",
                    "PROJECT_INTEGRATION_SCOPE": "Automatische Übernahme ist nur für freigegebene neue Offline-Tests in JoDiag und JoData verfügbar. Kein Auftrag gestartet.",
                    "PROJECT_DUPLICATE": "Auftragskennung oder Übernahmefreigabe passt nicht zum vorhandenen Auftrag. Bitte neu öffnen.",
                    "PROJECT_REVIEW_PIN_REQUIRED": "Vorhandene PRs bitte über die automatische Auftragsvorschau mit exaktem Quellstand freigeben. Kein Auftrag gestartet.",
                    "PROJECT_REVIEW_CHANGED": "PR, Hauptversion oder Quellstand hat sich geändert. Erneute fachliche Prüfung erforderlich.",
                    "PROJECT_REVIEW_BASE": "PR ist nicht auf der aktuellen Hauptversion aufgebaut oder hat eine nicht unterstützte Commit-Historie. Kein Auftrag gestartet.",
                    "PROJECT_REVIEW_SCOPE": "Der PR enthält Änderungen außerhalb des Übernahmeumfangs. Kein Auftrag gestartet.",
                    "PROJECT_WORKLIST_INPUT": "Arbeitsliste: pro Zeile ein konkretes Ziel mit Projektname, mindestens zwei unterschiedliche Ziele, insgesamt höchstens 1000 UTF-8-Bytes.",
                    "PROJECT_WORKLIST_SCOPE": "Arbeitsliste nur für unterstützte JoData-/JoDiag-Offline-Tests und begrenzte Programmkorrekturen. Kein Teilauftrag wurde gestartet.",
                    "PROJECT_MULTIPLE_REPOSITORIES": "Bitte ein Repository pro Entwicklungsauftrag benennen. Mehrere Module im öffentlichen Jo-System sind möglich.",
                    "PROJECT_DECOMPOSITION_SCOPE": "Freie Planung ist zunächst für einen Gesamtauftrag mit neuen Offline-Tests in JoDiag oder JoData verfügbar (Gemini oder Codex). Keine Produktionsänderungen.",
                    "PROJECT_ORDER_SCOPE": "Auftragsfolgen mit „; danach“ benötigen die passende automatische Offline-Übernahme für JoDiag oder JoData.",
                    "PROJECT_CODE_SCOPE": "Automatische Programmkorrektur ist nur im begrenzten JoDiag-/JoData-Offline-Umfang mit Gemini/Codex verfügbar. Kein Auftrag gestartet.",
                    "PROJECT_ORDER_INPUT": "Teilziele der Auftragsfolge bitte eindeutig und ohne Wiederholung im selben Projekt benennen.",
                    "NATIVE_PLAN_INPUT": "Die Eingabe ist ungültig. Bitte das Entwicklungsziel prüfen.",
                    "NATIVE_PLAN_DUPLICATE_REQUEST": "Diese Auftragskennung gehört bereits zu einem anderen Auftrag. Bitte die Startseite neu öffnen.",
                }.get(str(exc), "Planungsauftrag konnte nicht aufgenommen werden. Anmeldung, Eingabe oder Entwicklungsumgebung prüfen.")
                self.development_response(409,jocontrol_view.form_notice(message))
            return
        if path in ("/development/native/preview", "/development/native/confirm", "/development/native/permission"):
            self.native_batch_post(path, fields)
            return
        if path.startswith("/development/handoff/"):
            self.handoff_post(path, fields)
            return
        drafts = jocontrol_forms.drafts(self.headers.get("Cookie", ""))
        try:
            if path == "/development/prepare":
                if set(fields) != {"kind", "title", "priority", "repeat_seconds"}:
                    raise ValueError("Auftragsformat")
                if len(drafts) >= jocontrol_forms.DRAFT_LIMIT:
                    self.development_response(409, jocontrol_view.form_notice(
                        "Bitte zuerst einen vorhandenen Auftrag abschließen."))
                    return
                request_id = secrets.token_hex(16)
                data = jocontrol_forms.validate_draft(dict(
                    kind=fields["kind"], title=fields["title"].strip(" 	"),
                    priority=int(fields["priority"]), repeat_seconds=int(fields["repeat_seconds"]),
                    request_id=request_id))
                if (jocontrol_forms.is_software(data)
                        and any(map(jocontrol_forms.is_software, drafts.values()))):
                    self.development_response(409, jocontrol_view.form_notice(
                        "Bitte zuerst die vorhandene Software-Abnahme prüfen."))
                    return
                self.development_response(303, location="/development?request=" + request_id,
                                          cookie=jocontrol_forms.draft_cookie(request_id, data))
                return
            if set(fields) != {"request_id"} or fields["request_id"] not in drafts:
                raise ValueError("Auftrag fehlt")
        except ValueError:
            self.reply(400, {"error": "Auftragsformat oder Vorlage ungültig"})
            return
        request_id = fields["request_id"]
        location = "/development?request=" + request_id
        if path == "/development/dismiss":
            self.development_response(303, location="/development",
                                      cookie=jocontrol_forms.draft_cookie(request_id))
            return
        try:
            receipt = _development_receipt(drafts[request_id])
        except ValueError:
            self.development_response(409, jocontrol_view.form_notice(
                "Die Auftragskennung passt nicht zum gespeicherten Auftrag.", location))
            return
        except (sqlite3.Error, OSError):
            self.development_response(503, jocontrol_view.form_notice(
                "Der Auftragsstatus ist vorübergehend nicht lesbar.", location))
            return
        if receipt is None:
            status, result = _development_enqueue(drafts[request_id])
            if status != 201:
                self.development_response(status, jocontrol_view.form_notice(result["error"], location))
                return
        # Keep the original request until the operator sees the durable receipt.
        self.development_response(303, location=location)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == project_mobile.PATH:
            project_mobile.get(self, CFG, trusted_hosts=TRUSTED_POST_HOSTS)
            return
        if path in ('/','/app.js','/app.css','/development.js'):
            name = 'index.html' if path=='/' else path.lstrip('/')
            data = (ROOT/'web'/name).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type',{'index.html':'text/html; charset=utf-8','app.js':'text/javascript; charset=utf-8','app.css':'text/css; charset=utf-8','development.js':'text/javascript; charset=utf-8'}[name])
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path=='/api/me':
            self.reply(200,{'authenticated':self.authorized(),'needs_setup':not bool(read_conf()['password_hash'])})
            return
        if not self.authorized():
            if path == "/development":
                from jocontrol_view import login_notice
                self.development_response(401, login_notice())
            else:
                self.reply(401,{'error':'Anmeldung erforderlich'})
            return
        if path=='/development':
            from jocontrol_tasks import JOB_FILTERS, MAX_JOB_PAGE, tasks_snapshot
            from jocontrol_planner import planner_snapshot
            import jocontrol_view
            import agent_router
            try:
                query = parse_qs(urlsplit(self.path).query, max_num_fields=4, keep_blank_values=True)
            except ValueError:
                self.reply(400, {"error": "Ungültiger Filter"})
                return
            job_filter = query.get("filter", ["all"])[0]
            if job_filter not in JOB_FILTERS:
                self.reply(400, {"error": "Unbekannter Filter"})
                return
            try:
                if "page" in query:
                    pages = query["page"]
                    if (len(pages) != 1 or not 1 <= len(pages[0]) <= 9
                            or not pages[0].isascii() or not pages[0].isdigit()
                            or not 1 <= int(pages[0]) <= MAX_JOB_PAGE):
                        self.reply(400, {"error": "Ungültige Auftragsseite"})
                        return
                    snapshot = tasks_snapshot(DB, job_filter=job_filter, page=int(pages[0]))
                else:
                    snapshot = tasks_snapshot(DB, job_filter=job_filter)
            except RuntimeError:
                self.reply(503,{'error':'Entwicklungsauftraege nicht lesbar'})
                return
            try:
                planner=planner_snapshot(data_dir=DATA)
            except RuntimeError:
                planner={'schema':'jocontrol-preview-v1','mode':'read_only_dry_run',
                         'jobs':[],'host_verified_stable':False,
                         'rescue_state':'unknown','unavailable':True}
            drafts = jocontrol_forms.drafts(self.headers.get("Cookie", ""))
            pending = []
            for data in list(drafts.values())[:jocontrol_forms.DRAFT_LIMIT]:
                try:
                    receipt = _development_receipt(data)
                except (ValueError, sqlite3.Error, OSError):
                    receipt = False
                pending.append((data, receipt))
            handoff_id = query.get("handoff", [""])[0]
            handoff = None
            if handoff_id:
                from jocontrol_tasks import open_read_only
                try:
                    with closing(open_read_only(DB)) as conn:
                        handoff = jocontrol_handoff.load(conn, handoff_id)
                except ValueError:
                    self.reply(400, {"error": "Ungültige Auftragskennung"})
                    return
                except (sqlite3.Error, OSError):
                    self.reply(503, {"error": "Übergabe derzeit nicht lesbar"})
                    return
                if handoff is None:
                    self.reply(404, {"error": "Übergabe nicht gefunden"})
                    return
            approval_ready = False
            approval_preview = None
            if handoff is not None and "scope" in handoff["record"]:
                approval_ready = jocontrol_approval_http.ready(CFG)
                if approval_ready and "approval" not in handoff["record"]:
                    try:
                        approval_preview = jocontrol_approval_http.view(
                            self.session_token(), handoff_id)
                    except jocontrol_approval_http.ApprovalUnavailable:
                        approval_preview = None
            # Automatically prepare the exact read-only execution preview on
            # the main page. It creates no job/grant and never dispatches.
            # The existing authenticated, origin/CSRF-checked confirmation
            # POST still performs all fresh binding/permission checks.
            native_confirmation = None
            focus = snapshot.get("current_development")
            draft = focus.get("native_plan") if type(focus) is dict else None
            if (not handoff_id and job_filter == "all" and snapshot.get("job_page",1)==1
                    and type(focus) is dict and focus.get("status") == "done"
                    and type(draft) is dict and draft.get("phase") == "prepared"):
                native_confirmation = {"ready":False}
                try:
                    plan, phrase = antigravity_batch.preview(
                        CFG, self.session_token(), expected_digest=draft["prepared_batch_sha256"])
                    if self.authorized():
                        native_confirmation = {
                            "ready":True, "plan":plan, "phrase":phrase,
                            "fresh_login":fresh_session_login(self.session_token()),
                            "permission":antigravity_batch.permission_status(db,plan)}
                except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,RuntimeError,subprocess.SubprocessError):
                    pass
            import jocontrol_provider_health
            try:
                page = jocontrol_view.render(snapshot, planner, agent_router.provider_status(),
                                             native_connection=jocontrol_provider_health.read_status(),
                                             native_permission=antigravity_batch.permission_status_readonly(DB),
                                             native_confirmation=native_confirmation,
                                             prepared_worklist=(antigravity_project.prepared_backlog(CFG,DB) or antigravity_project.prepared_worklist(CFG,DB)),
                                             job_filter=job_filter, pending=pending, handoff=handoff,
                                             handoff_id=handoff_id,
                                             approval_ready=approval_ready,
                                             approval_preview=approval_preview,
                                             correction_ready=(any(
                                                 x.get("correction_registration")=="registered_blocked"
                                                 and x.get("correction_consent")=="not_recorded"
                                                 for x in snapshot["jobs"]) and
                                                 jocontrol_approval_http.ready(CFG)),
                                             csrf=jocontrol_forms.csrf_token(self.session_token()))
            except (ValueError, TypeError, KeyError):
                self.reply(503, {"error": "Entwicklungsdaten ungültig"})
                return
            self.development_response(200, page, handoff_script=handoff is not None)
            return
        if path=='/api/jobs':
            self.reply(200,{'jobs':list_jobs(),'kinds':KINDS,'github_enabled':read_conf()['github_enabled']})
        elif path=='/api/development':
            # The existing owner serves the former JoHome development snapshot
            # using its own DB path and its own JoTasks-authenticated session.
            from jocontrol_tasks import tasks_snapshot
            try:
                self.reply(200,tasks_snapshot(DB))
            except RuntimeError:
                self.reply(503,{'error':'Entwicklungsauftraege derzeit nicht lesbar'})
        elif path=='/api/development/providers':
            import agent_router
            import jocontrol_provider_health
            self.reply(200,{'providers':agent_router.provider_status(),
                            'native_connection':jocontrol_provider_health.read_status()})
        elif path=='/api/development/planner':
            from jocontrol_planner import planner_snapshot
            try:
                self.reply(200,planner_snapshot(data_dir=DATA))
            except RuntimeError:
                self.reply(503,{'error':'Planervorschau nicht verfuegbar'})
        elif path=='/api/info':
            self.reply(200,{'host':'jo-operator','version':'0.1','jobs':len(list_jobs())})
        else:
            self.reply(404,{'error':'Nicht gefunden'})

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == project_mobile.PATH:
            project_mobile.post(self, CFG, origin_ok=trusted_https_post_origin, verify_password=verify_password)
            return
        if path == project_remote.PATH:
            self.reply(*project_remote.post(self, CFG, _development_write_allowed))
            return
        if path in ("/development/prepare", "/development/confirm", "/development/dismiss",
                    "/development/handoff/start", "/development/handoff/check",
                    "/development/handoff/auto-check",
                    "/development/handoff/work-prepare",
                    "/development/handoff/work-event",
                    "/development/handoff/issue-preview",
                    "/development/handoff/issue-register",
                    "/development/handoff/project-preview",
                    "/development/handoff/project-register",
                    "/development/approval/preview",
                    "/development/approval/confirm",
                    "/development/native/preview","/development/native/confirm","/development/native/permission","/development/native/plan","/development/native/backlog","/development/native/prepare-drafts",
                    "/development/project-scope/preview","/development/project-scope/confirm",
                    "/development/correction/preview","/development/correction/confirm"):
            self.development_post(path)
            return
        if not self.check_origin():
            self.reply(403,{'error':'Ursprungsschutz'})
            return
        try:
            n = int(self.headers.get('Content-Length','0'))
            if n <= 0 or n > 4096:
                raise ValueError('Ungültige Eingabegröße')
            data = json.loads(self.rfile.read(n))
            if not isinstance(data,dict):
                raise ValueError('Objekt erwartet')
        except (ValueError,json.JSONDecodeError):
            self.reply(400,{'error':'Ungültige JSON-Eingabe'})
            return
        if path=='/api/setup':
            if read_conf()['password_hash']:
                self.reply(403,{'error':'Bereits eingerichtet'})
                return
            supplied = str(data.get('pairing',''))
            if not BOOT.exists() or not hmac.compare_digest(supplied,BOOT.read_text().strip()):
                self.reply(403,{'error':'Falscher Einrichtungscode'})
                return
            try:
                set_password(str(data.get('password','')))
            except ValueError as e:
                self.reply(400,{'error':str(e)})
                return
            self.reply(200,{'ok':True})
            return
        if path=='/api/login':
            ATTEMPTS[:] = [t for t in ATTEMPTS if time.time()-t < 300]
            if len(ATTEMPTS) >= 10:
                self.reply(429,{'error':'Zu viele Versuche. Später erneut anmelden.'})
                return
            try:
                valid = verify_password(str(data.get('password','')))
            except ValueError:
                valid = False
            if not valid:
                ATTEMPTS.append(time.time())
                self.reply(401,{'error':'Passwort falsch'})
                return
            token = secrets.token_urlsafe(32)
            SESSIONS[token] = time.time()+12*3600
            remember_verified_login(token)
            self.reply(200,{'ok':True},'jt_session='+token+'; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age=43200')
            return
        if not self.authorized():
            self.reply(401,{'error':'Anmeldung erforderlich'})
            return
        if path=='/api/logout':
            jar = http.cookies.SimpleCookie()
            jar.load(self.headers.get('Cookie',''))
            if 'jt_session' in jar:
                old_token = jar['jt_session'].value
                SESSIONS.pop(old_token,None)
                forget_verified_login(old_token)
                jocontrol_approval_http.discard(old_token)
            self.reply(200,{'ok':True},'jt_session=; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age=0')
            return
        if path=='/api/development/queue':
            # Identical allowlist and idempotent request identity as the
            # existing JoControl private ingress. No second writer or model API.
            if self.headers.get('Content-Type','').split(';',1)[0].strip().lower() != 'application/json':
                self.reply(415,{'error':'JSON erforderlich'})
                return
            expected={'kind','title','priority','repeat_seconds','request_id'}
            if set(data) != expected:
                self.reply(400,{'error':'Auftragsformat'})
                return
            self.reply(*_development_enqueue(data))
            return
        if path=='/api/jobs':
            try:
                job_id=add_job(data.get('kind'),data.get('title',''),data.get('priority',50),data.get('repeat_seconds',0))
                self.reply(201,{'ok':True,'id':job_id})
            except (ValueError,TypeError) as e:
                self.reply(400,{'error':str(e)})
            return
        parts = path.strip('/').split('/')
        if len(parts)==4 and parts[:2]==['api','jobs'] and parts[2].isdigit() and parts[3] in ('pause','resume','retry','cancel'):
            job_id=int(parts[2]); action=parts[3]
            if action == 'cancel' and cancel_codex_task(job_id):
                self.reply(200, {'ok':True})
                return
            transitions={
                'pause':("UPDATE jobs SET status='paused' WHERE id=? AND status='queued'",),
                'resume':("UPDATE jobs SET status='queued' WHERE id=? AND status='paused'",),
                'retry':("UPDATE jobs SET status='queued',due=0 WHERE id=? AND status='failed'",),
                'cancel':("UPDATE jobs SET status='cancelled' WHERE id=? AND status IN ('queued','paused')",),
            }
            with db() as conn:
                cur=conn.execute(transitions[action][0] + " AND kind NOT IN (?,?,?,?,?)",
                                 (job_id, jocontrol_handoff.KIND, project_development.KIND, antigravity_batch.KIND, antigravity_planning.KIND, antigravity_project.KIND))
                if action == "cancel" and not cur.rowcount:
                    # Cancellation at an owner checkpoint never resets a turn.
                    cur=conn.execute("UPDATE jobs SET status='cancelled' WHERE id=? AND kind IN (?,?,?) AND status='queued'",
                                     (job_id,antigravity_batch.KIND,antigravity_planning.KIND,antigravity_project.KIND))
            self.reply(200 if cur.rowcount else 409,{'ok':bool(cur.rowcount)})
            return
        self.reply(404,{'error':'Nicht gefunden'})


def tls_setup():
    if TLS_CRT.exists() and TLS_KEY.exists():
        return
    p = subprocess.run(['openssl','req','-x509','-newkey','rsa:3072','-nodes','-days','825','-keyout',str(TLS_KEY),'-out',str(TLS_CRT),
        '-subj','/CN=localhost','-addext',f'subjectAltName=DNS:localhost,IP:{IP}'],capture_output=True,text=True,timeout=30)
    if p.returncode:
        raise RuntimeError('Zertifikatserstellung fehlgeschlagen: '+p.stderr[-200:])
    os.chmod(TLS_KEY,0o600)
    os.chmod(TLS_CRT,0o600)


def load_acceptance_runtime():
    global CODEX_RUNTIME, LOCAL_SMOKE_RUNTIME, DELIVERY_RUNTIME, RUNNER_OWNER, APP_SERVER_RUNTIME, APP_SERVER_CONFIGURED
    CODEX_RUNTIME, LOCAL_SMOKE_RUNTIME, DELIVERY_RUNTIME, RUNNER_OWNER = None, None, None, None
    APP_SERVER_RUNTIME = None
    import codex_appserver, chatgpt_plan_owner
    appserver_configured = (CFG/'codex-appserver.json').exists() or (CFG/'codex-appserver.json').is_symlink()
    direct_configured = (CFG/chatgpt_plan_owner.GRANT_FILE).exists() or (CFG/chatgpt_plan_owner.GRANT_FILE).is_symlink()
    APP_SERVER_CONFIGURED = appserver_configured or direct_configured
    try:
        if appserver_configured and direct_configured:
            raise ValueError('CONFLICTING_PROVIDER_GRANTS')
        APP_SERVER_RUNTIME = (chatgpt_plan_owner.load(CFG,DATA) if direct_configured
                              else codex_appserver.load(CFG,DATA))
    except Exception:
        print('External provider disabled: fresh local grant not verified',flush=True)
    import software_acceptance_config
    try:
        runtime, DELIVERY_RUNTIME = software_acceptance_config.load(CFG,DATA)
        if runtime is not None and runtime.executor == 'codex':
            CODEX_RUNTIME = runtime
        else:
            LOCAL_SMOKE_RUNTIME = runtime
        import runner_owner
        automatic_local, RUNNER_OWNER = runner_owner.load(CFG,DATA)
        if RUNNER_OWNER is not None:
            if LOCAL_SMOKE_RUNTIME is not None or CODEX_RUNTIME is not None:
                raise ValueError('CONFLICTING_ACCEPTANCE_MODES')
            LOCAL_SMOKE_RUNTIME = automatic_local
    except Exception:
        CODEX_RUNTIME, LOCAL_SMOKE_RUNTIME, DELIVERY_RUNTIME, RUNNER_OWNER = None, None, None, None
        print('Software acceptance disabled: local configuration not verified',flush=True)
    return CODEX_RUNTIME or LOCAL_SMOKE_RUNTIME


def serve(bind):
    # The published reference profile never admits a LAN listener.
    # A local operator must review and install a separate deployment profile.
    if bind != IP:
        raise ValueError("REFERENCE_LOOPBACK_ONLY")
    init()
    # Reserve the existing owner socket before recovering running job state.
    import control
    ingress = control.open_server(worker=True, submit=route_control_job)
    stop = threading.Event()
    srv = None
    try:
        init(recover_running=True)
        load_acceptance_runtime()
        tls_setup()
        with project_development_runtime():
            if _PROJECT_DEVELOPMENT is not None:
                ingress.project_development = owner_project_development
            threading.Thread(target=ingress.serve_forever,
                             kwargs={'poll_interval': 0.5}, daemon=True).start()
            threading.Thread(target=worker, args=(stop,), daemon=True).start()
            try:
                srv = http.server.ThreadingHTTPServer((bind, PORT), Handler)
                srv.daemon_threads = True
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                ctx.load_cert_chain(str(TLS_CRT), str(TLS_KEY))
                srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
                print(f'[{now()}] JoTasks HTTPS on {bind}:{PORT}; GitHub enabled={read_conf()["github_enabled"]}', flush=True)
                srv.serve_forever(poll_interval=0.5)
            finally:
                stop.set()
                if srv is not None:
                    srv.server_close()
                ingress.shutdown()
    finally:
        control.close_server(ingress)


def main():
    parser=argparse.ArgumentParser(description='JoTasks – sichere lokale Aufgabenliste')
    sub=parser.add_subparsers(dest='action',required=True)
    p=sub.add_parser('serve');p.add_argument('--bind',default=IP)
    sub.add_parser('init');sub.add_parser('list')
    sub.add_parser('chatgpt-plan-models',help='Read-only model catalog for the separate ChatGPT plan login')
    p=sub.add_parser('add');p.add_argument('kind',choices=KINDS);p.add_argument('--title',default='');p.add_argument('--priority',type=int,default=50);p.add_argument('--every-hours',type=int,default=0)
    sub.add_parser('setup-code');sub.add_parser('password')
    p=sub.add_parser('github');p.add_argument('value',choices=['on','off'])
    args=parser.parse_args()
    if args.action == 'chatgpt-plan-models':
        # Explicit local diagnostic; never create a second owner or queue job.
        import chatgpt_plan_catalog
        print(json.dumps(chatgpt_plan_catalog.observe(), sort_keys=True))
        return
    if args.action == 'serve':
        serve(args.bind)
        return
    init()
    if args.action=='init':print('JoTasks bereit')
    elif args.action=='list':
        for x in list_jobs():print(f"#{x['id']} [{x['status']}] P{x['priority']} {x['title']} – {x['kind']}")
    elif args.action=='add':print('Auftrag',add_job(args.kind,args.title,args.priority,args.every_hours*3600))
    elif args.action=='setup-code':
        print('Einrichtungscode (nur lokal anzeigen):')
        print(BOOT.read_text().strip() if BOOT.exists() else 'Bereits eingerichtet')
    elif args.action=='password':set_password(getpass.getpass('Neues Passwort (mind. 12 Zeichen): '));print('Passwort gesetzt')
    elif args.action=='github':
        c=read_conf();c['github_enabled']=args.value=='on';save_conf(c);print('GitHub Kanal:',args.value)


if __name__=='__main__':
    main()
