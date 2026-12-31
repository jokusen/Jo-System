"""Codex lifecycle inside the existing owner; never opens a SQLite connection.

Trusted local API only. This first development type generates one pure Python
function via read-only CLI output. No generic shell, prompt or path admission.
"""
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading

import codex_provider as provider
import acceptance_workflow
import ai_software
import codex_appserver
import chatgpt_plan_owner
import intervals_functional
from software_change_approval_b1 import verify_correction_receipt, ApprovalRejected

KIND = 'codex_owner_v1'
_ACTIVE = {}
_LOCK = threading.RLock()
_SAVED = "APPSERVER_CANDIDATE_SAVED"
_RETRY = "APPSERVER_VALIDATION_RETRY_CLAIMED"


@dataclass(frozen=True)
class Task:
    request_id: str
    parent_sha: str
    kind: str = 'software_smoke'
    priority: int = 50
    timeout_seconds: int = 60
    max_cost_cents: int = 0
    external_grant_id: str | None = None

    def validate(self):
        if (type(self.request_id) is not str or not re.fullmatch('[0-9a-f]{32}',self.request_id)
            or type(self.parent_sha) is not str or not re.fullmatch('[0-9a-f]{40}',self.parent_sha)
            or type(self.kind) is not str or self.kind not in ('probe','software_smoke','local_software_smoke',ai_software.KIND)
            or type(self.priority) is not int or self.priority not in (30,50,70)
            or type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 120
            or type(self.max_cost_cents) is not int or self.max_cost_cents != 0):
            raise ValueError('INVALID_CODEX_CONTRACT')
        if self.external_grant_id is not None and (self.kind not in ('software_smoke',ai_software.KIND) or
                type(self.external_grant_id) is not str or not re.fullmatch('[0-9a-f]{32}',self.external_grant_id)):
            raise ValueError('INVALID_EXTERNAL_GRANT')


@dataclass(frozen=True)
class Runtime:
    cli_path: Path
    scratch_root: Path
    source_snapshot: Path
    executor: str = 'codex'
    runner_profile: str = acceptance_workflow.HOSTED
    grant_id: str | None = None
    ci_profile: object = None
    # Owner supplies this only after host/resource/rescue/isolation review.
    # Never loaded from request data, GitHub Issues or a model response.


def create_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS codex_external_grants(
        grant_id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS codex_tasks(
        job_id INTEGER PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
        contract TEXT NOT NULL, phase TEXT NOT NULL DEFAULT 'QUEUED',
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        progress TEXT NOT NULL DEFAULT '', receipt TEXT NOT NULL DEFAULT '')''')

    # One immutable, non-runnable draft per original request. The existing
    # owner database is the only persistence boundary; this is not a queue.
    conn.execute("""CREATE TABLE IF NOT EXISTS codex_correction_drafts(
        job_id INTEGER PRIMARY KEY,
        request_id TEXT UNIQUE NOT NULL,
        draft_sha256 TEXT UNIQUE NOT NULL,
        draft_json TEXT NOT NULL,
        created TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'BLOCKED_NO_EXECUTION'
            CHECK(state='BLOCKED_NO_EXECUTION'),
        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts=0))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS codex_correction_consents(
        job_id INTEGER PRIMARY KEY,
        draft_sha256 TEXT UNIQUE NOT NULL,
        approval_id_fingerprint TEXT UNIQUE NOT NULL,
        checked_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        requested_max_attempts INTEGER NOT NULL CHECK(requested_max_attempts=1),
        state TEXT NOT NULL CHECK(state='CONSENT_RECORDED_EXECUTION_BLOCKED'))""")

    # Single manual candidate slot, never a queue or actual execution attempt.
    conn.execute("""CREATE TABLE IF NOT EXISTS codex_correction_candidates(
        job_id INTEGER PRIMARY KEY,
        draft_sha256 TEXT UNIQUE NOT NULL,
        plan_sha256 TEXT UNIQUE NOT NULL,
        candidate_request_id TEXT UNIQUE NOT NULL,
        submission_sha256 TEXT NOT NULL,
        candidate_json TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state='STORED_PENDING_SEPARATE_VALIDATION'))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS codex_correction_validation(
        job_id INTEGER PRIMARY KEY,
        plan_sha256 TEXT UNIQUE NOT NULL,
        submission_sha256 TEXT NOT NULL,
        stored_sha256 TEXT NOT NULL,
        started_at INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN
          ('RUNNING','PASSED','FAILED','BLOCKED','UNCERTAIN')),
        receipt TEXT NOT NULL DEFAULT '')""")


def _stored_correction(conn,job_id,parent,stamp):
    """Reconstruct exact candidate from original stored submission, not assertions."""
    plan=prepare_correction_plan(conn,job_id=job_id,
        trusted_parent_sha=parent,trusted_now=stamp)
    row=conn.execute("SELECT * FROM codex_correction_candidates WHERE job_id=?",
                     (job_id,)).fetchone()
    if (row is None or row['state']!='STORED_PENDING_SEPARATE_VALIDATION'
            or row['draft_sha256']!=plan['draft_sha256']
            or row['plan_sha256']!=plan['plan_sha256']
            or row['candidate_request_id']!=plan['candidate_request_id']
            or type(row['created_at']) is not int or row['created_at']>stamp
            or type(row['candidate_json']) is not str or len(row['candidate_json'])>65536):
        raise ValueError('CORRECTION_STORED_CANDIDATE_INVALID')
    try:
        stored=json.loads(row['candidate_json'])
        raw=stored.pop('raw_submission')
        draft=registered_correction_draft(conn,job_id)
        checked=ai_software.correction_candidate(raw,draft)
        if (stored!=checked or row['submission_sha256']!=checked['submission_sha256']):
            raise ValueError('CORRECTION_STORED_CANDIDATE_INVALID')
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
        raise ValueError('CORRECTION_STORED_CANDIDATE_INVALID') from None
    return plan,checked,hashlib.sha256(row['candidate_json'].encode()).hexdigest()


def _correction_verdict(observed,plan,candidate):
    """Accept only the existing verifier's exact bound pass or failure receipt."""
    if type(observed) is dict:
        receipt=observed.get('functional_receipt')
        common=dict(schema='jotasks-functional-gate-v1',
            task_id=plan['candidate_request_id'],parent_sha=plan['parent_sha'],
            verifier_sha256=plan['verifier_sha256'],
            source_sha256=candidate['files'][0]['sha256'])
        if type(receipt) is dict:
            if (observed.get('functional_tests')=='PASSED'
                    and observed.get('functional_reason')=='FUNCTIONAL_157_CASES'
                    and receipt==dict(common,functional_pass=True,cases=157)
                    and receipt.get('functional_pass') is True
                    and type(receipt.get('cases')) is int):
                return 'PASSED',receipt
            if (observed.get('functional_tests')=='FAILED'
                    and observed.get('functional_reason')=='FUNCTIONAL_TEST_REJECTED'
                    and receipt.get('functional_pass') is False
                    and receipt.get('error_class') in ('AssertionError','ValueError','TypeError')
                    and receipt==dict(common,functional_pass=False,error_class=receipt['error_class'])):
                return 'FAILED',receipt
    return 'BLOCKED',{'reason':'CORRECTION_VERIFIER_RESULT_UNCONFIRMED'}


def validate_manual_correction(db, *, job_id, trusted_parent_sha, clock, scratch_root):
    """Trusted owner invocation only; run one local verifier, never a provider.

    Clock/current parent and private scratch root come from trusted local context.
    Claim commits before child launch. An interrupted or uncertain claim cannot
    replay. No HTTP, queue or automatic service dispatch is added here.
    """
    with db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        stamp=clock()
        plan,stored,digest=_stored_correction(conn,job_id,trusted_parent_sha,stamp)
        cur=conn.execute("""INSERT INTO codex_correction_validation
            (job_id,plan_sha256,submission_sha256,stored_sha256,started_at,state)
            VALUES(?,?,?,?,?,'RUNNING') ON CONFLICT DO NOTHING""",
            (job_id,plan['plan_sha256'],stored['submission_sha256'],digest,stamp))
        if cur.rowcount!=1:
            raise ValueError('CORRECTION_VALIDATION_ALREADY_CLAIMED')
    candidate=stored['candidate']
    # The existing gate supplies pinned verifier, resource limits and isolation.
    observed=intervals_functional.run(candidate,task_id=plan['candidate_request_id'],
        parent_sha=plan['parent_sha'],scratch_root=scratch_root)
    state,receipt=_correction_verdict(observed,plan,candidate)
    with db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            again,latest,latest_digest=_stored_correction(conn,job_id,trusted_parent_sha,clock())
            if again!=plan or latest!=stored or latest_digest!=digest:
                raise ValueError('CORRECTION_CHANGED')
        except ValueError:
            state,receipt='BLOCKED',{'reason':'CORRECTION_CONTEXT_CHANGED'}
        result=dict(schema='jotasks-correction-validation-v1',job_id=job_id,
            plan_sha256=plan['plan_sha256'],submission_sha256=stored['submission_sha256'],
            candidate_request_id=plan['candidate_request_id'],state=state,
            functional_receipt=receipt,exact_head_ci='NOT_RUN',delivery_status='NOT_DELIVERED',
            execution_authorized=False,provider_dispatch='NONE',hardware_action='NONE')
        cur=conn.execute("""UPDATE codex_correction_validation SET state=?,receipt=?
            WHERE job_id=? AND state='RUNNING' AND stored_sha256=? AND plan_sha256=?""",
            (state,json.dumps(result,sort_keys=True,separators=(',',':')),job_id,digest,plan['plan_sha256']))
        if cur.rowcount!=1:
            raise ValueError('CORRECTION_VALIDATION_CLAIM_LOST')
    return result


def correction_delivery_preview(conn, *, job_id, trusted_parent_sha, trusted_now):
    """Read-only bridge to the existing intervals delivery contract.

    A manual candidate cannot satisfy the existing provider-origin gate.
    Never fabricate model provenance or return a runnable delivery artifact.
    """
    import intervals_delivery
    import intervals_ci_contract as contract
    plan,stored,digest=_stored_correction(conn,job_id,trusted_parent_sha,trusted_now)
    row=conn.execute("SELECT * FROM codex_correction_validation WHERE job_id=?",
                     (job_id,)).fetchone()
    if (row is None or row['state']!='PASSED' or row['stored_sha256']!=digest
            or row['plan_sha256']!=plan['plan_sha256']
            or row['submission_sha256']!=stored['submission_sha256']
            or type(row['receipt']) is not str or len(row['receipt'])>8192):
        raise ValueError('CORRECTION_DELIVERY_VALIDATION_UNAVAILABLE')
    receipt=json.loads(row['receipt'])
    if type(receipt) is not dict:
        raise ValueError('CORRECTION_DELIVERY_VALIDATION_INVALID')
    expected=dict(schema='jotasks-correction-validation-v1',job_id=job_id,
        plan_sha256=plan['plan_sha256'],submission_sha256=stored['submission_sha256'],
        candidate_request_id=plan['candidate_request_id'],state='PASSED',
        functional_receipt=receipt.get('functional_receipt'),
        exact_head_ci='NOT_RUN',delivery_status='NOT_DELIVERED',
        execution_authorized=False,provider_dispatch='NONE',hardware_action='NONE')
    candidate=stored['candidate']
    state,proof=_correction_verdict(dict(functional_tests='PASSED',
        functional_reason='FUNCTIONAL_157_CASES',functional_receipt=expected['functional_receipt']),
        plan,candidate)
    if receipt!=expected or receipt['execution_authorized'] is not False or state!='PASSED':
        raise ValueError('CORRECTION_DELIVERY_VALIDATION_INVALID')
    # Reuse actual existing gate without relaxing it. A manual origin must
    # remain ineligible, even if the pinned functional verifier passed.
    try:
        intervals_delivery._artifact(json.dumps(dict(candidate,
            functional_tests='PASSED',functional_receipt=proof)))
    except ValueError as exc:
        if str(exc)!='INTERVALS_VALIDATION_INCOMPLETE':
            raise
    else:
        raise ValueError('CORRECTION_MANUAL_ORIGIN_UNEXPECTEDLY_ADMITTED')
    if plan['parent_sha']!=contract.BASELINE_SHA:
        raise ValueError('CORRECTION_DELIVERY_BASE_MISMATCH')
    return dict(schema='jotasks-correction-delivery-preview-v1',job_id=job_id,
        plan_sha256=plan['plan_sha256'],repository=contract.REPOSITORY,
        base=contract.BASE_BRANCH,base_sha=plan['parent_sha'],
        branch=intervals_delivery.BRANCH_PREFIX+plan['candidate_request_id'],
        path=contract.SOURCE_PATH,source_sha256=proof['source_sha256'],
        functional_cases=157,exact_head_ci='NOT_RUN',
        decision='BLOCKED_MANUAL_ORIGIN_AND_SEPARATE_DELIVERY_AUTHORITY',
        delivery_authorized=False,execution_authorized=False,hardware_action='NONE')


def prepare_correction_plan(conn, *, job_id, trusted_parent_sha, trusted_now):
    """Read-only plan from current registered draft plus unexpired consent.

    Only a trusted local caller may supply current remote parent and clock.
    No authority to submit to a provider, dispatch, validate or deliver.
    """
    draft=registered_correction_draft(conn,job_id)
    if (draft is None or draft['parent_sha']!=trusted_parent_sha
            or type(trusted_now) is not int or trusted_now<=0):
        raise ValueError('CORRECTION_PLAN_UNAVAILABLE')
    consent=conn.execute("""SELECT draft_sha256,checked_at,expires_at,
        requested_max_attempts,state FROM codex_correction_consents WHERE job_id=?""",(job_id,)).fetchone()
    if (consent is None or consent['draft_sha256']!=draft['draft_sha256']
            or consent['state']!='CONSENT_RECORDED_EXECUTION_BLOCKED'
            or consent['requested_max_attempts']!=1
            or not 0<consent['checked_at']<=trusted_now<consent['expires_at']):
        raise ValueError('CORRECTION_CONSENT_UNAVAILABLE')
    return ai_software.correction_plan(draft)


def store_manual_correction_candidate(conn, *, job_id, raw, trusted_parent_sha, trusted_now):
    """Trusted local owner only, no HTTP/worker path. Persist an inert candidate.

    At most one successful intake per original job, even after restart.
    Invalid submissions and rolled-back transactions do not consume the slot.
    This is not an execution-attempt counter and cannot create execution rights.
    """
    import sqlite3
    if not isinstance(conn,sqlite3.Connection) or conn.in_transaction:
        raise ValueError('CORRECTION_OWNER_TRANSACTION_REQUIRED')
    conn.execute('BEGIN IMMEDIATE')
    plan=prepare_correction_plan(conn,job_id=job_id,
        trusted_parent_sha=trusted_parent_sha,trusted_now=trusted_now)
    if conn.execute("SELECT 1 FROM codex_correction_candidates WHERE job_id=?",(job_id,)).fetchone():
        raise ValueError('CORRECTION_MANUAL_SLOT_CONSUMED')
    draft=registered_correction_draft(conn,job_id)
    result=ai_software.correction_candidate(raw,draft)
    if result['plan_sha256']!=plan['plan_sha256']:
        raise ValueError('CORRECTION_PLAN_CHANGED')
    # No provider grant, job admission or original receipt update.
    cur=conn.execute("""INSERT INTO codex_correction_candidates
        (job_id,draft_sha256,plan_sha256,candidate_request_id,submission_sha256,
         candidate_json,created_at,state) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (job_id,result['draft_sha256'],result['plan_sha256'],result['candidate_request_id'],
         result['submission_sha256'],json.dumps(dict(result,raw_submission=raw),sort_keys=True,separators=(',',':'),ensure_ascii=True),
         trusted_now,result['decision']))
    if cur.rowcount!=1:
        raise ValueError('CORRECTION_MANUAL_SLOT_CONSUMED')
    return {k:result[k] for k in ('job_id','plan_sha256','submission_sha256','decision',
                                 'execution_authorized','provider_dispatch','hardware_action')}


def consume_correction_consent(conn, *, job_id, private_receipt,
        trusted_parent_sha, trusted_operator_id, trusted_now, trusted_key):
    """Trusted local owner only. Consume one signed consent, not a run permit.

    No HTTP route or signer is wired here. Caller must independently verify
    local reauthentication and the current remote parent, supply protected
    key/time, and commit/rollback through the existing owner db() context.
    """
    import sqlite3
    if not isinstance(conn,sqlite3.Connection) or conn.in_transaction:
        raise ValueError('CORRECTION_OWNER_TRANSACTION_REQUIRED')
    if type(job_id) is not int or job_id<1:
        raise ValueError('CORRECTION_DRAFT_UNAVAILABLE')
    conn.execute('BEGIN IMMEDIATE')
    # Never silently register an old preview on approval intake.
    saved=conn.execute("""SELECT draft_sha256,draft_json FROM codex_correction_drafts
        WHERE job_id=?""",(job_id,)).fetchone()
    if saved is None:
        raise ValueError('CORRECTION_DRAFT_UNAVAILABLE')
    # Recompute from the current matching owner receipt under the writer lock.
    # The prior row cannot be replaced.
    draft=registered_correction_draft(conn,job_id)
    if draft is None or draft['draft_sha256']!=saved['draft_sha256']:
        raise ValueError('CORRECTION_DRAFT_CHANGED')
    current=draft['draft_sha256']
    try:
        audit=verify_correction_receipt(draft,private_receipt,
            expected_base_sha=trusted_parent_sha,trusted_operator_id=trusted_operator_id,
            trusted_now=trusted_now,trusted_key=trusted_key)
    except ApprovalRejected:
        raise ValueError('CORRECTION_CONSENT_UNVERIFIED') from None
    cur=conn.execute("""INSERT INTO codex_correction_consents
        (job_id,draft_sha256,approval_id_fingerprint,checked_at,expires_at,
         requested_max_attempts,state) VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (job_id,current,audit['approval_id_fingerprint'],audit['checked_at'],
         audit['expires_at'],audit['requested_max_attempts'],audit['decision']))
    if cur.rowcount!=1:
        raise ValueError('CORRECTION_CONSENT_REPLAY')
    return audit


def current_correction_draft(conn, job_id):
    """Read the exact matching owner evidence, without registering anything."""
    if type(job_id) is not int or job_id < 1:
        return None
    row=conn.execute("""SELECT j.id,j.status,j.source_ref,j.result,c.request_id,
        c.contract,c.phase,c.receipt,c.cancel_requested
        FROM jobs j JOIN codex_tasks c ON c.job_id=j.id
        WHERE j.id=? AND j.kind=? AND j.origin='codex_owner'""",(job_id,KIND)).fetchone()
    if (row is None or type(row['result']) is not str
            or row['result'] != row['receipt'] or len(row['result']) > 65536
            or type(row['contract']) is not str or len(row['contract']) > 4096):
        return None
    try:
        contract=json.loads(row['contract'])
        proof=json.loads(row['receipt'])
        task=Task(**contract)
        task.validate()
    except (ValueError,TypeError,RecursionError):
        return None
    draft=ai_software.correction_draft(job_id=job_id,status=row['status'],
        phase=row['phase'],request_id=row['request_id'],source_ref=row['source_ref'],
        cancelled=row['cancel_requested'],contract=contract,proof=proof)
    return draft


def registered_correction_draft(conn, job_id):
    draft=current_correction_draft(conn,job_id)
    if draft is None:
        return None
    raw=json.dumps(draft,sort_keys=True,separators=(',',':'),ensure_ascii=True)
    saved=conn.execute("""SELECT request_id,draft_sha256,draft_json,state,attempts
        FROM codex_correction_drafts WHERE job_id=?""",(job_id,)).fetchone()
    if (saved is None or saved['request_id'] != draft['request_id']
            or saved['draft_sha256'] != draft['draft_sha256'] or saved['draft_json'] != raw
            or saved['state'] != 'BLOCKED_NO_EXECUTION' or saved['attempts'] != 0):
        return None
    return draft


def register_correction_draft(conn, job_id, timestamp):
    """Persist one checked rejection inside the existing owner write transaction."""
    if not conn.in_transaction:
        raise ValueError('CORRECTION_OWNER_TRANSACTION_REQUIRED')
    draft=current_correction_draft(conn,job_id)
    if draft is None:
        return None
    raw=json.dumps(draft,sort_keys=True,separators=(',',':'),ensure_ascii=True)
    conn.execute("""INSERT INTO codex_correction_drafts
        (job_id,request_id,draft_sha256,draft_json,created)
        VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (job_id,draft['request_id'],draft['draft_sha256'],raw,timestamp))
    checked=registered_correction_draft(conn,job_id)
    return checked['draft_sha256'] if checked is not None else None


def enqueue(conn, task, timestamp):
    if type(task) is not Task:
        raise ValueError('INVALID_CODEX_CONTRACT')
    task.validate()
    value=asdict(task)
    if task.external_grant_id is None:
        value.pop('external_grant_id')  # retain historical persisted contract bytes
    contract=json.dumps(value,sort_keys=True,separators=(',',':'))
    old=conn.execute('SELECT job_id,contract FROM codex_tasks WHERE request_id=?',
                     (task.request_id,)).fetchone()
    if old is not None:
        if old['contract'] != contract:
            raise ValueError('REQUEST_ID_CONFLICT')
        return old['job_id']
    if task.external_grant_id is not None:
        # One operator grant is bound to the first browser-generated request ID.
        # Claim and job insertion commit/rollback in the SAME owner transaction.
        if conn.execute('SELECT 1 FROM codex_external_grants WHERE grant_id=?',
                        (task.external_grant_id,)).fetchone() is not None:
            raise ValueError('EXTERNAL_GRANT_CONSUMED')
        conn.execute('INSERT INTO codex_external_grants VALUES(?,?)',
                     (task.external_grant_id,task.request_id))
    # Existing owner transaction; no sidecar DB or second scheduler.
    row=conn.execute('''INSERT INTO jobs(kind,title,priority,origin,source_ref,created)
                       VALUES(?,?,?,?,?,?)''',
                     (KIND,'Codex '+task.kind,task.priority,'codex_owner',
                      'codex-owner-v1:'+task.request_id,timestamp))
    conn.execute('INSERT INTO codex_tasks(job_id,request_id,contract) VALUES(?,?,?)',
                 (row.lastrowid,task.request_id,contract))
    return row.lastrowid


def _visible_outcome(phase, reason=None):
    if phase in ('FAILED', 'BLOCKED') and reason == 'RATE_LIMITED':
        # The original immutable receipt stays terminal for execution.
        # Paused is a presentation/queue state, NOT new provider authority.
        return 'paused', 'provider_rate_limited'
    # Local AST/tests do not imply remote delivery. Keep the result visible,
    # but never mark the parent job done until GitHub PR/CI is actually proven.
    if phase == 'VALIDATION_REQUIRED':
        return 'paused', 'validation_pending'
    if phase == 'DELIVERY_READY':
        return 'paused', 'delivery_pending'
    if phase == 'PROBE_VERIFIED':
        return 'done', 'done'
    if phase == 'CANCELLED':
        return 'cancelled', 'cancelled'
    return 'failed', 'failed'


def _finish(conn, job_id, phase, reason, timestamp, **evidence):
    result=json.dumps(dict(schema='jotasks-codex-v1',phase=phase,reason=reason,
                           hardware_action='NONE',**evidence),sort_keys=True)
    status, outcome = _visible_outcome(phase, reason)
    conn.execute('UPDATE codex_tasks SET phase=?,receipt=? WHERE job_id=?',
                 (phase,result,job_id))
    conn.execute('''UPDATE jobs SET status=?,last_outcome=?,result=?,finished=?,
                    github_synced=0 WHERE id=?''',(status,outcome,result,timestamp,job_id))
    return result


def is_validation_checkpoint(raw):
    try:
        value = json.loads(raw)
        return (type(value) is dict and value.get('schema') == 'jotasks-codex-v1'
                and value.get('phase') == 'VALIDATION_REQUIRED'
                and value.get('reason') in (_SAVED, _RETRY)
                and value.get('functional_tests') == 'NOT_RUN')
    except (ValueError,TypeError):
        return False


def recover(conn,timestamp):
    # A committed local verification claim may have started before interruption.
    # Preserve the claim and never replay it automatically.
    conn.execute("""UPDATE codex_correction_validation SET state='UNCERTAIN',
        receipt='{"reason":"CORRECTION_VALIDATION_INTERRUPTED_NO_REPLAY"}'
        WHERE state='RUNNING'""")
    rows=conn.execute("SELECT job_id FROM codex_tasks WHERE phase IN ('STARTING','RUNNING','TESTING')").fetchall()
    for row in rows:
        _finish(conn,row['job_id'],'UNCERTAIN','OWNER_RESTART_NO_REPLAY',timestamp)
    saved = conn.execute("SELECT job_id,receipt FROM codex_tasks WHERE phase='VALIDATION_REQUIRED' AND cancel_requested=1").fetchall()
    for row in saved:
        if is_validation_checkpoint(row['receipt']):
            _finish(conn,row['job_id'],'CANCELLED','CANCELLED_NO_REPLAY',timestamp)


def cancel(conn,job_id,timestamp):
    with _LOCK:
        row=conn.execute('SELECT phase,receipt FROM codex_tasks WHERE job_id=?',(job_id,)).fetchone()
        if row is None:
            return False
        saved = (row['phase'] == 'VALIDATION_REQUIRED'
                 and is_validation_checkpoint(row['receipt']))
        if not saved and row['phase'] not in ('QUEUED','STARTING','RUNNING','TESTING'):
            return False
        conn.execute('UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=?',(job_id,))
        event=_ACTIVE.get(job_id)
        if event is not None:
            event.set()
        if row['phase']=='QUEUED' or (saved and event is None):
            _finish(conn,job_id,'CANCELLED','CANCEL_BEFORE_START',timestamp)
        return True


def _git(source,*args,input=None,raw=False):
    env={key:os.environ[key] for key in ('PATH','LANG') if key in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT='0',GIT_CONFIG_COUNT='3',
               GIT_CONFIG_KEY_0='core.fsmonitor',GIT_CONFIG_VALUE_0='false',
               GIT_CONFIG_KEY_1='core.hooksPath',GIT_CONFIG_VALUE_1=os.devnull,
               GIT_CONFIG_KEY_2='uploadpack.packObjectsHook',GIT_CONFIG_VALUE_2='',
               GIT_NO_REPLACE_OBJECTS='1')
    result=subprocess.run(['git','-C',str(source),*args],capture_output=True,text=not raw,
                          timeout=10,env=env,input=input)
    if result.returncode or len(result.stdout)>65536 or len(result.stderr)>65536:
        raise ValueError('ISOLATED_GIT_FAILED')
    return result.stdout if raw else result.stdout.strip()


def _snapshot(source,parent,runner_profile=acceptance_workflow.HOSTED):
    expected_workflow=acceptance_workflow.content(runner_profile).encode()
    """Read only three pre-sized Git objects, no checkout/fetch/filter/hook.

    The first acceptance repo may contain only README.md (at most 4096 bytes).
    Parent history is not traversed/copied. This is intentionally not a general
    repository export, so source size cannot turn into unbounded disk usage.
    """
    gitdir=source/'.git'
    if (not gitdir.is_dir() or gitdir.is_symlink() or
        (gitdir/'objects').is_symlink() or
        (gitdir/'objects/info/alternates').exists()):
        raise ValueError('UNTRUSTED_OBJECT_STORE')
    if _git(source,'rev-parse','HEAD')!=parent:
        raise ValueError('STALE_PARENT')
    size=_git(source,'cat-file','-s',parent)
    if not size.isdigit() or not 1<=int(size)<=8192:
        raise ValueError('PARENT_SIZE_LIMIT')
    commit=_git(source,'cat-file','commit',parent,raw=True)
    tree=commit.splitlines()[0].decode("ascii")
    if not re.fullmatch('tree [0-9a-f]{40}',tree):
        raise ValueError('INVALID_PARENT')
    size=_git(source,'cat-file','-s',tree[5:])
    if not size.isdigit() or not 1<=int(size)<=128:
        raise ValueError('TREE_SIZE_LIMIT')
    entry=_git(source,'ls-tree','-r','-l',tree[5:])
    lines=entry.splitlines()
    workflow=None
    if len(lines)==2:
        wf=re.fullmatch(r'100644 blob ([0-9a-f]{40})\s+([0-9]+)\t'+re.escape(acceptance_workflow.PATH),lines[0])
        if not wf or int(wf[2]) != len(expected_workflow):
            raise ValueError('SNAPSHOT_WORKFLOW_SCOPE_LIMIT')
        content=_git(source,'cat-file','blob',wf[1],raw=True)
        if content != expected_workflow:
            raise ValueError('UNTRUSTED_ACCEPTANCE_WORKFLOW')
        workflow=(wf[1],content)
        entry=lines[1]
    match=re.fullmatch(r'100644 blob ([0-9a-f]{40})\s+([0-9]+)\tREADME.md',entry)
    if not match or not 1<=int(match[2])<=4096:
        raise ValueError('SNAPSHOT_SCOPE_LIMIT')
    readme=_git(source,'cat-file','blob',match[1],raw=True)
    # Exact hashes are verified when the bounded objects are materialized.
    return commit,tree[5:],readme,match[1],workflow


def _materialize(workspace,parent,snapshot):
    commit,tree,readme,blob,workflow=snapshot
    _git(workspace,'init','-q')
    if _git(workspace,'hash-object','-w','--stdin',input=readme,raw=True).decode().strip()!=blob:
        raise ValueError('README_HASH_MISMATCH')
    _git(workspace,'update-index','--add','--cacheinfo','100644',blob,'README.md')
    if workflow:
        sha,content=workflow
        if _git(workspace,'hash-object','-w','--stdin',input=content,raw=True).decode().strip()!=sha:
            raise ValueError('WORKFLOW_HASH_MISMATCH')
        _git(workspace,'update-index','--add','--cacheinfo','100644',sha,acceptance_workflow.PATH)
    if _git(workspace,'write-tree')!=tree:
        raise ValueError('TREE_HASH_MISMATCH')
    if _git(workspace,'hash-object','-t','commit','-w','--stdin',input=commit,raw=True).decode().strip()!=parent:
        raise ValueError('PARENT_HASH_MISMATCH')
    # Shallow root binds the exact parent without fetching its ancestry.
    (workspace/'.git/shallow').write_text(parent+'\n')
    _git(workspace,'update-ref','HEAD',parent)
    (workspace/'README.md').write_bytes(readme)
    if workflow:
        target=workspace/acceptance_workflow.PATH
        target.parent.mkdir(parents=True)
        target.write_bytes(workflow[1])


def _software_executor(runtime):
    return chatgpt_plan_owner.EXECUTOR if type(runtime) is chatgpt_plan_owner.Runtime else 'codex_appserver_v1'


def _checkpoint_payload(raw, task, runtime):
    """Check a saved owner receipt before local-only validation; no model replay."""
    value = json.loads(raw)
    bound = ai_software.request(task.request_id, task.parent_sha)
    if (type(value) is not dict or value.get('schema') != 'jotasks-codex-v1'
            or value.get('phase') != 'VALIDATION_REQUIRED'
            or value.get('reason') not in (_SAVED, _RETRY)
            or value.get('hardware_action') != 'NONE'
            or value.get('functional_tests') != 'NOT_RUN'
            or value.get('independent_review') != 'NOT_RUN'
            or value.get('delivery_status') != 'NOT_DELIVERED'
            or value.get('executor') != _software_executor(runtime)
            or value.get('provider') != 'openai'
            or value.get('model') != runtime.model
            or value.get('model_identity_verified') is not True
            or value.get('model_call_verified') is not True
            or value.get('syntax_checked') is not True
            or value.get('cost_cents') is not None
            or value.get('token_limit_policy') != runtime.token_limit_policy
            or value.get('input_sha256') != hashlib.sha256(ai_software.prompt(bound).encode()).hexdigest()
            or type(value.get('output_sha256')) is not str
            or not re.fullmatch('[0-9a-f]{64}', value['output_sha256'])
            or 'functional_receipt' in value or 'functional_reason' in value):
        raise ValueError('INVALID_SAVED_CANDIDATE')
    if type(runtime) is chatgpt_plan_owner.Runtime:
        import chatgpt_plan_responses
        if (not chatgpt_plan_responses.valid_id(value.get('response_id'))
                or value.get('hard_generation_cap_verified') is not False
                or value.get('credit_policy_verified') is not False):
            raise ValueError('INVALID_DIRECT_TEXT_RECEIPT')
    intervals_functional._verify_source(value, task.request_id, task.parent_sha)
    return {k:v for k,v in value.items()
            if k not in ('schema','phase','reason','hardware_action')}


def _validate_checkpoint(db, job_id, task, runtime, now, event, raw):
    candidate = _checkpoint_payload(raw, task, runtime)
    checked = intervals_functional.run(candidate, task_id=task.request_id,
        parent_sha=task.parent_sha, scratch_root=runtime.scratch_root, cancel=event)
    with _LOCK:
        with db() as conn:
            row = conn.execute("""SELECT c.phase,c.receipt,c.cancel_requested,
                j.status,j.result FROM codex_tasks c JOIN jobs j ON j.id=c.job_id
                WHERE c.job_id=?""", (job_id,)).fetchone()
            if (row is None or row['phase'] != 'VALIDATION_REQUIRED'
                    or row['status'] != 'paused' or row['receipt'] != raw
                    or row['result'] != raw):
                raise ValueError('SAVED_CANDIDATE_CHANGED')
            if event.is_set() or row['cancel_requested']:
                return _finish(conn,job_id,'CANCELLED','CANCELLED_NO_REPLAY',now(),
                    task_id=task.request_id,parent_sha=task.parent_sha,
                    executor=_software_executor(runtime),delivery_status='NOT_DELIVERED',
                    model_call_verified=False)
            candidate.update(checked)
            reason = ('APPSERVER_FUNCTIONAL_PASSED_DELIVERY_GATES_PENDING'
                      if checked['functional_tests'] == 'PASSED'
                      else 'APPSERVER_RESULT_REQUIRES_VALIDATION')
            timestamp=now()
            result=_finish(conn,job_id,'VALIDATION_REQUIRED',reason,timestamp,**candidate)
            if checked.get('functional_reason') == 'FUNCTIONAL_TEST_REJECTED':
                register_correction_draft(conn,job_id,timestamp)
            return result


def resume_validation_once(db, runtime, now):
    """One local verifier recovery for the existing, still valid claimed grant.

    The retry marker is committed BEFORE the sandbox starts. A second crash,
    unknown receipt, expired grant or cancellation cannot schedule a model
    call or another retry. The saved source remains available for review.
    """
    if type(runtime) not in (codex_appserver.Runtime, chatgpt_plan_owner.Runtime):
        return False
    event = threading.Event()
    with _LOCK:
        with db() as conn:
            row = conn.execute("""SELECT c.*,j.status,j.result
                FROM codex_external_grants g JOIN codex_tasks c
                  ON c.request_id=g.request_id JOIN jobs j ON j.id=c.job_id
                WHERE g.grant_id=? AND c.phase='VALIDATION_REQUIRED'
                AND j.status='paused' AND c.cancel_requested=0""",
                (runtime.grant_id,)).fetchone()
            if (row is None or row['job_id'] in _ACTIVE
                    or row['receipt'] != row['result']):
                return False
            try:
                if json.loads(row['receipt']).get('reason') != _SAVED:
                    return False
                task = Task(**json.loads(row['contract']))
                task.validate()
                runtime.validate(task)
                if task.request_id != row['request_id']:
                    return False
                candidate = _checkpoint_payload(row['receipt'],task,runtime)
            except (ValueError,TypeError,KeyError,AttributeError,UnicodeError):
                return False
            job_id = row['job_id']
            raw = _finish(conn,job_id,'VALIDATION_REQUIRED',_RETRY,now(),**candidate)
        _ACTIVE[job_id] = event
    try:
        _validate_checkpoint(db,job_id,task,runtime,now,event,raw)
    except Exception:
        # Keep the committed one-retry marker and original source. Never
        # overwrite uncertain evidence or make a second generation request.
        pass
    finally:
        with _LOCK:
            _ACTIVE.pop(job_id,None)
    return True


def execute(db,job_id,runtime,now):
    """Called only by existing run_next, after its durable jobs claim."""
    event=threading.Event()
    with _LOCK:
        with db() as conn:
            row=conn.execute('SELECT * FROM codex_tasks WHERE job_id=?',(job_id,)).fetchone()
            if row is None:
                raise ValueError('MISSING_CODEX_CONTRACT')
            if row['phase']!='QUEUED':
                if row['phase'] == 'DELIVERED':
                    # The intervals-only lifecycle has a separate, durable
                    # proof record. Never restart the model or fall through to
                    # the legacy smoke.py delivery table for that task kind.
                    contract = json.loads(row['contract'])
                    if contract.get('kind') == ai_software.KIND:
                        import intervals_ci_contract as intervals_ci
                        data = conn.execute("""SELECT d.phase,d.commit_sha,d.pr_number,
                            d.receipt,j.result
                            FROM intervals_deliveries d JOIN jobs j ON j.id=d.job_id
                            WHERE d.job_id=?""", (job_id,)).fetchone()
                        verified = False
                        if data and data['phase'] == 'VERIFIED' and data['receipt']:
                            try:
                                result = json.loads(data['receipt'])
                                candidate = json.loads(row['receipt'])
                                verified = (
                                    type(result) is dict
                                    and set(result) == {'schema','task_id','parent_sha',
                                        'repository','commit_sha','pr_number','outcome',
                                        'reason','hardware_action'}
                                    and result['schema'] == 'jotasks-intervals-delivery-v1'
                                    and result['task_id'] == row['request_id']
                                    and result['parent_sha'] == contract['parent_sha']
                                    and result['repository'] == intervals_ci.REPOSITORY
                                    and result['commit_sha'] == data['commit_sha']
                                    and type(result['commit_sha']) is str
                                    and re.fullmatch('[0-9a-f]{40}',result['commit_sha']) is not None
                                    and type(result['pr_number']) is int
                                    and result['pr_number'] > 0
                                    and result['pr_number'] == data['pr_number']
                                    and result['outcome'] == 'delivered'
                                    and result['reason'] == ''
                                    and result['hardware_action'] == 'NONE'
                                    and candidate['task_id'] == row['request_id']
                                    and candidate['parent_sha'] == contract['parent_sha']
                                    and data['receipt'] == data['result']
                                    and row['cancel_requested'] == 0)
                            except (ValueError,TypeError,KeyError):
                                verified = False
                        if verified:
                            conn.execute("""UPDATE jobs SET status='done',
                                last_outcome='delivered',result=?,github_synced=0
                                WHERE id=?""", (data['receipt'],job_id))
                            return data['receipt']
                        return _finish(conn,job_id,'UNCERTAIN',
                                       'INTERVALS_DELIVERY_RECEIPT_MISSING',now())
                    delivered = conn.execute(
                        "SELECT receipt FROM github_deliveries WHERE job_id=? AND phase='VERIFIED'",
                        (job_id,)).fetchone()
                    if delivered and delivered['receipt']:
                        conn.execute("UPDATE jobs SET status='done',last_outcome='delivered',result=? WHERE id=?",
                                     (delivered['receipt'],job_id))
                        return delivered['receipt']
                    return _finish(conn,job_id,'UNCERTAIN','DELIVERY_RECEIPT_MISSING',now())
                if row['receipt']:
                    prior=json.loads(row['receipt'])
                    status, outcome = _visible_outcome(prior['phase'], prior.get('reason'))
                    conn.execute('UPDATE jobs SET status=?,last_outcome=?,result=? WHERE id=?',
                                 (status,outcome,row['receipt'],job_id))
                    return row['receipt']
                return _finish(conn,job_id,'UNCERTAIN','REPLAY_FORBIDDEN',now())
            task=Task(**json.loads(row['contract']));task.validate()
            if row['cancel_requested']:
                return _finish(conn,job_id,'CANCELLED','CANCEL_BEFORE_START',now())
            if task.kind == ai_software.KIND:
                if type(runtime) not in (codex_appserver.Runtime, chatgpt_plan_owner.Runtime):
                    evidence = ai_software.unavailable(ai_software.request(task.request_id,task.parent_sha))
                    phase=evidence.pop('phase');reason=evidence.pop('reason')
                    return _finish(conn,job_id,phase,reason,now(),**evidence)
                try:runtime.validate(task)
                except (ValueError,TypeError):
                    return _finish(conn,job_id,'BLOCKED','APPSERVER_FRESH_GRANT_REQUIRED',now())
                claimed=conn.execute('SELECT request_id FROM codex_external_grants WHERE grant_id=?',
                                     (runtime.grant_id,)).fetchone()
                if claimed is None or claimed['request_id']!=task.request_id:
                    return _finish(conn,job_id,'BLOCKED','APPSERVER_GRANT_NOT_CLAIMED',now())
            else:
                if type(runtime) is not Runtime:
                    return _finish(conn,job_id,'BLOCKED','RUNTIME_NOT_AUTHORIZED',now())
                if (runtime.executor not in ('codex','local_smoke_v1') or
                    (task.kind == 'local_software_smoke') != (runtime.executor == 'local_smoke_v1')):
                    return _finish(conn,job_id,'BLOCKED','EXECUTOR_NOT_AUTHORIZED',now())
                if ((runtime.grant_id is not None or task.external_grant_id is not None) and
                        (runtime.executor != 'codex' or task.kind != 'software_smoke' or
                         runtime.grant_id != task.external_grant_id)):
                    return _finish(conn,job_id,'BLOCKED','EXTERNAL_REQUEST_NOT_AUTHORIZED',now())
            conn.execute("UPDATE codex_tasks SET phase='STARTING' WHERE job_id=?",(job_id,))
        _ACTIVE[job_id]=event
    def progress(stage):
        with db() as conn:
            conn.execute("UPDATE codex_tasks SET phase='RUNNING',progress=? WHERE job_id=?",
                         (stage,job_id))
            conn.execute("UPDATE jobs SET result=? WHERE id=? AND status='running'",
                         (json.dumps(dict(schema='jotasks-codex-v1',phase='RUNNING',
                                          progress=stage,task_id=task.request_id,
                                          hardware_action='NONE')),job_id))
    checkpoint = None
    try:
        if task.kind == ai_software.KIND:
            adapter = chatgpt_plan_owner if type(runtime) is chatgpt_plan_owner.Runtime else codex_appserver
            if adapter is chatgpt_plan_owner:
                from diagnostics.offline_http_metadata import response_metadata_claim
                # STARTING and the existing job/one-use grant were committed
                # before this diagnostic-only binding. It has no dispatch authority.
                with _LOCK:
                    diagnostic=response_metadata_claim.begin(db,job_id,task,runtime,lock=_LOCK)
                try:
                    if diagnostic is None:
                        receipt=adapter.execute(task,runtime,cancel=event,progress=progress)
                    else:
                        receipt=adapter.execute(task,runtime,cancel=event,progress=progress,
                                                diagnostic=diagnostic)
                finally:
                    if diagnostic is not None:
                        diagnostic.close()
            else:
                receipt=adapter.execute(task,runtime,cancel=event,progress=progress)
            candidate=None
            if receipt['status']=='SUCCEEDED' and not event.is_set():
                candidate=dict(receipt['candidate'])
                candidate.pop('schema');candidate.pop('phase');candidate.pop('hardware_action')
                candidate.update(executor=_software_executor(runtime),usage=receipt['usage'],
                    provider='openai',model=runtime.model,model_identity_verified=True,
                    model_call_verified=True,cost_cents=None,
                    token_limit_policy=runtime.token_limit_policy)
                if type(runtime) is chatgpt_plan_owner.Runtime:
                    candidate.update(response_id=receipt['response_id'],
                        hard_generation_cap_verified=False,credit_policy_verified=False)
            with _LOCK:
                with db() as conn:
                    cancelled=conn.execute('SELECT cancel_requested FROM codex_tasks WHERE job_id=?',(job_id,)).fetchone()[0]
                    evidence=dict(task_id=task.request_id,parent_sha=task.parent_sha,
                        executor=_software_executor(runtime),delivery_status='NOT_DELIVERED',
                        interrupt_confirmed=receipt.get('interrupt_confirmed',False),
                        model_call_verified=False,usage=receipt.get('usage'))
                    if event.is_set() or cancelled or receipt['status']=='CANCELLED':
                        return _finish(conn,job_id,'CANCELLED','CANCELLED_NO_REPLAY',now(),**evidence)
                    if receipt['status']!='SUCCEEDED':
                        if (type(runtime) is chatgpt_plan_owner.Runtime and
                                receipt.get('reason')=='DIRECT_TEXT_TRANSFER_NOT_COMPLETED'):
                            import chatgpt_plan_transport
                            evidence['transfer_diagnostic']=chatgpt_plan_transport.diagnostic(
                                receipt.get('transfer_diagnostic'))
                        return _finish(conn,job_id,receipt['status'],receipt['reason'],now(),**evidence)
                    if candidate is None:
                        return _finish(conn,job_id,'BLOCKED','FUNCTIONAL_RESULT_UNAVAILABLE',now(),**evidence)
                    # Preserve verified provider bytes atomically before ANY
                    # local functional validation. No delivery authority here.
                    raw = _finish(conn,job_id,'VALIDATION_REQUIRED',_SAVED,now(),**candidate)
                    _checkpoint_payload(raw,task,runtime)
                checkpoint = raw  # transaction committed, not just written
            return _validate_checkpoint(db,job_id,task,runtime,now,event,checkpoint)
        kwargs=dict(cli_path=runtime.cli_path,scratch_root=runtime.scratch_root,
                    timeout_seconds=task.timeout_seconds,cancel=event,progress=progress)
        if not provider._private_root(runtime.scratch_root):
            raise ValueError('UNTRUSTED_SCRATCH_ROOT')
        source=runtime.source_snapshot
        # This API only accepts a separate operator-prepared source snapshot
        # beneath the private scratch root, never the installed live checkout.
        if (source.is_symlink() or not source.is_dir() or
            not source.resolve().is_relative_to(runtime.scratch_root.resolve()) or
            source.resolve()==runtime.scratch_root.resolve() or
            source.resolve().is_relative_to(Path('/home/jo-operator/JoTasks')) or
            source.resolve()==Path(__file__).resolve().parent):
            raise ValueError('UNTRUSTED_OR_STALE_SOURCE')
        snapshot=_snapshot(source,task.parent_sha,runtime.runner_profile)
        if task.kind=='probe':
            receipt=provider.run_readonly_probe(**kwargs)
            files=[]
        else:
            if task.kind == 'local_software_smoke':
                # A real, fixed deterministic source generator, not an AI shim.
                # It uses the SAME isolated materialization, AST and execution
                # tests below. No user program, model or shell is admitted.
                receipt=provider.ProbeReceipt('SUCCEEDED','LOCAL_GENERATOR',
                                              source='def answer():\n    return 42\n')
            else:
                receipt=provider.run_software_smoke(task_id=task.request_id,
                                                   parent_sha=task.parent_sha,**kwargs)
            files=[]
            if receipt.status=='SUCCEEDED':
                source_text=provider.validate_smoke_source(receipt.source)
                with db() as conn:
                    conn.execute("UPDATE codex_tasks SET phase='TESTING' WHERE job_id=?",(job_id,))
                with tempfile.TemporaryDirectory(prefix='codex-work-',dir=runtime.scratch_root) as directory:
                    workspace=Path(directory)
                    # New repository, no copied source config, hooks or credentials.
                    _materialize(workspace,task.parent_sha,snapshot)
                    if _git(workspace,'rev-parse','HEAD')!=task.parent_sha:
                        raise ValueError('PARENT_MISMATCH')
                    target=workspace/'smoke.py'
                    with target.open('x') as stream: stream.write(source_text)
                    # Only this exact AST is executed, with no calls, imports,
                    # decorators, annotations, attributes, loops or arguments.
                    scope={}
                    exec(compile(source_text,'smoke.py','exec'),{'__builtins__':{}},scope)
                    if scope['answer']()!=42:
                        raise ValueError('SMOKE_TEST_FAILED')
                    if _git(source,'rev-parse','HEAD')!=task.parent_sha:
                        raise ValueError('SOURCE_CHANGED_DURING_RUN')
                    files=[dict(path='smoke.py',content=source_text,
                                sha256=hashlib.sha256(source_text.encode()).hexdigest())]
        with _LOCK:
            with db() as conn:
                cancelled=conn.execute('SELECT cancel_requested FROM codex_tasks WHERE job_id=?',(job_id,)).fetchone()[0]
                if event.is_set() or cancelled or receipt.status=='CANCELLED':
                    return _finish(conn,job_id,'CANCELLED','CANCEL_CONFIRMED',now())
                if receipt.status!='SUCCEEDED':
                    # Keep only the provider's fixed non-content telemetry. Zero
                    # usage before verified completion never proves zero cost.
                    telemetry={key:getattr(receipt,key) for key in (
                        'child_exit_class','stdout_bytes','stderr_bytes','jsonl_events',
                        'launch_kind','forbidden_item_class')}
                    return _finish(conn,job_id,receipt.status,receipt.reason,now(),
                        task_id=task.request_id,parent_sha=task.parent_sha,
                        executor=runtime.executor,provider_receipt=telemetry,usage_verified=False)
                evidence=dict(task_id=task.request_id,parent_sha=task.parent_sha,
                              branch='feature/codex-smoke-'+task.request_id,
                              usage=dict(input_tokens=receipt.input_tokens,
                                         cached_input_tokens=receipt.cached_input_tokens,
                                         output_tokens=receipt.output_tokens))
                evidence['executor'] = runtime.executor
                if task.kind != 'probe':
                    evidence.update(files=files,tests={'answer_returns_42':True},
                                    delivery_status='NOT_DELIVERED')
                return _finish(conn,job_id,'PROBE_VERIFIED' if task.kind=='probe' else
                               'DELIVERY_READY','VERIFIED_LOCAL',now(),**evidence)
    except Exception:
        # A committed provider candidate must survive validator/storage errors.
        # It is never a successful delivery and never replayed to the model.
        if checkpoint is not None:
            return checkpoint
        # Never copy exception strings, child stderr or local paths into UI.
        with db() as conn:
            return _finish(conn,job_id,'UNCERTAIN','EXECUTION_OR_STORAGE_UNCERTAIN',now())
    finally:
        with _LOCK:
            _ACTIVE.pop(job_id,None)
