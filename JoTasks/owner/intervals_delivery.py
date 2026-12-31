"""One tightly-scoped intervals.py delivery lifecycle in the existing SQLite owner.

This does NOT extend the legacy smoke.py/answer42 GitHub broker. The owner must
supply a separate trusted transport, receipt-bound automated validation, one-use
operator grant and hard cost-limit evidence. No defaults enable writing.
Each possible external write is preceded by a durable intent. On uncertain
results, read back and NEVER repeat that write.
"""
from dataclasses import dataclass
import hashlib
import json
import re
import time

import ai_software
import intervals_ci_contract as contract
import intervals_functional

HEX32 = re.compile(r'[0-9a-f]{32}\Z')
HEX40 = re.compile(r'[0-9a-f]{40}\Z')
HEX64 = re.compile(r'[0-9a-f]{64}\Z')
PHASES = {'branch': 'BRANCH_INTENT', 'file': 'FILE_INTENT', 'pr': 'PR_INTENT'}
BRANCH_PREFIX = 'feature/jotasks-intervals-'


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _validation_digest(artifact):
    # Bind the fresh operator grant to already checked source and functional
    # receipt. This is NOT an independent or operator-signed code approval.
    # _artifact validates the bounded source and exact pinned 157-case receipt.
    return _digest({
        'schema': 'jotasks-intervals-automated-validation-v1',
        'task_id': artifact['task_id'],
        'parent_sha': artifact['parent_sha'],
        'source_sha256': artifact['file']['sha256'],
        'verifier_sha256': intervals_functional.VERIFIER_SHA256,
        'functional_receipt': artifact['functional_receipt'],
    })


@dataclass(frozen=True)
class Runtime:
    """Locally provisioned authority, never filled from requests or model text."""
    transport: object
    grant: dict
    hard_budget_verified: bool = False

    def validate(self, artifact, epoch, *, require_fresh=True):
        task = artifact['task_id']
        parent = artifact['parent_sha']
        source = artifact['file']['sha256']
        if (self.hard_budget_verified is not True
                or type(self.grant) is not dict
                or set(self.grant) != {'grant_id', 'task_id', 'parent_sha', 'source_sha256',
                                      'validation_sha256', 'expires_epoch', 'repository_id',
                                      'base_sha', 'scope'}
                or type(self.grant['grant_id']) is not str
                or not HEX32.fullmatch(self.grant['grant_id'])
                or self.grant['task_id'] != task
                or self.grant['parent_sha'] != parent
                or self.grant['source_sha256'] != source
                or self.grant['validation_sha256'] != _validation_digest(artifact)
                or type(self.grant['expires_epoch']) is not int
                or (require_fresh and not epoch < self.grant['expires_epoch'] <= epoch + 1200)
                or type(self.grant['repository_id']) is not int
                or self.grant['repository_id'] != contract.REPOSITORY_ID
                or self.grant['base_sha'] != contract.BASELINE_SHA
                or self.grant['scope'] != 'intervals.py:draft-pr:once'
                or not callable(getattr(self.transport, 'observe', None))
                or not callable(getattr(self.transport, 'write', None))):
            raise ValueError('INTERVALS_FRESH_AUTHORITY_REQUIRED')
        return _digest(self.grant)


def _artifact(raw):
    """Prove candidate identity and 157-case verification; no source execution."""
    value = json.loads(raw)
    if (type(value) is not dict or value.get('phase') != 'VALIDATION_REQUIRED'
            or value.get('delivery_status') != 'NOT_DELIVERED'
            or value.get('hardware_action') != 'NONE'
            or value.get('executor') != 'codex_appserver_v1'
            or value.get('model_identity_verified') is not True
            or value.get('model_call_verified') is not True
            or type(value.get('cost_cents')) is not int
            or value.get('cost_cents') != 0
            or value.get('token_limit_policy') != 'HARD_ENFORCED'
            or value.get('functional_tests') != 'PASSED'):
        raise ValueError('INTERVALS_VALIDATION_INCOMPLETE')
    task, parent = value.get('task_id'), value.get('parent_sha')
    if (type(task) is not str or not HEX32.fullmatch(task)
            or type(parent) is not str or not HEX40.fullmatch(parent)
            or value.get('spec_sha256') != hashlib.sha256(ai_software.SPECIFICATION.encode()).hexdigest()
            or type(value.get('files')) is not list or len(value['files']) != 1):
        raise ValueError('INTERVALS_TASK_SCOPE')
    f = value['files'][0]
    if (type(f) is not dict or set(f) != {'path', 'content', 'sha256'}
            or f['path'] != 'intervals.py' or type(f['content']) is not str
            or not 1 <= len(f['content'].encode()) <= 4096
            or type(f['sha256']) is not str or not HEX64.fullmatch(f['sha256'])
            or hashlib.sha256(f['content'].encode()).hexdigest() != f['sha256']):
        raise ValueError('INTERVALS_SOURCE_SCOPE')
    receipt = value.get('functional_receipt')
    expected = {'schema': 'jotasks-functional-gate-v1', 'task_id': task,
                'parent_sha': parent,
                'verifier_sha256': intervals_functional.VERIFIER_SHA256,
                'source_sha256': f['sha256'], 'functional_pass': True, 'cases': 157}
    if type(receipt) is not dict or receipt != expected:
        raise ValueError('INTERVALS_FUNCTIONAL_RECEIPT_INVALID')
    return dict(task_id=task, parent_sha=parent, file=f,
                branch=BRANCH_PREFIX + task, functional_receipt=receipt)


def create_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS intervals_deliveries(
      job_id INTEGER PRIMARY KEY, grant_id TEXT NOT NULL UNIQUE,
      grant_sha256 TEXT NOT NULL UNIQUE,
      phase TEXT NOT NULL, commit_sha TEXT NOT NULL DEFAULT '',
      pr_number INTEGER, receipt TEXT NOT NULL DEFAULT '',
      last_checked INTEGER NOT NULL DEFAULT 0)""")


def _status(db, job, outcome, *, commit='', pr=None, reason=''):
    # Existing owner database is the only writer and source of UI receipts.
    # Status also needs to work when the candidate itself is rejected.
    try:
        parent = json.loads(job['receipt']).get('parent_sha')
        if type(parent) is not str or not HEX40.fullmatch(parent):
            parent = ''
    except (ValueError, TypeError, AttributeError):
        parent = ''
    def value(current, current_reason):
        return _json(dict(schema='jotasks-intervals-delivery-v1',
                          task_id=job['request_id'], parent_sha=parent,
                          repository=contract.REPOSITORY, commit_sha=commit,
                          pr_number=pr, outcome=current, reason=current_reason,
                          hardware_action='NONE'))
    with db() as conn:
        if outcome == 'delivered':
            # The decision to finish and the cancel check share one owner
            # transaction. A CI result arriving after cancellation is NOT DONE.
            changed = conn.execute("""UPDATE jobs SET status='done',
                last_outcome='delivered',result=?,github_synced=0
                WHERE id=? AND status='paused'
                  AND EXISTS (SELECT 1 FROM codex_tasks
                    WHERE codex_tasks.job_id=jobs.id AND cancel_requested=0)""",
                (value(outcome, reason), job['job_id']))
            if changed.rowcount == 1:
                conn.execute("UPDATE codex_tasks SET phase='DELIVERED' WHERE job_id=?",
                             (job['job_id'],))
                recorded = conn.execute("""UPDATE intervals_deliveries
                    SET phase='VERIFIED',receipt=?
                    WHERE job_id=? AND phase='CI_PENDING'""",
                    (value('delivered', reason), job['job_id']))
                if recorded.rowcount != 1:
                    # Roll back jobs.DONE too; a stale owner-stage must never
                    # leave a completed job without durable delivery proof.
                    raise ValueError('INTERVALS_VERIFIED_STAGE_MISSING')
            else:
                conn.execute("""UPDATE jobs SET last_outcome='delivery_blocked',
                     result=?,github_synced=0 WHERE id=? AND status='paused'""",
                     (value('delivery_blocked','CANCELLED_OR_JOB_CHANGED_BEFORE_FINAL'),
                      job['job_id']))
        else:
            conn.execute("""UPDATE jobs SET status='paused',last_outcome=?,
                result=?,github_synced=0 WHERE id=? AND status='paused'""",
                (outcome, value(outcome, reason), job['job_id']))


def tick(db, runtime, *, job_id=None, clock=time.time):
    """Perform at most one authorized write per tick; never replay old intents."""
    if type(runtime) is not Runtime:
        return False
    bound_task = (runtime.grant.get('task_id')
                  if type(runtime.grant) is dict else None)
    if type(bound_task) is not str or not HEX32.fullmatch(bound_task):
        return False
    with db() as conn:
        create_schema(conn)
        row = conn.execute("""SELECT c.*,j.status,j.last_outcome
            FROM codex_tasks c JOIN jobs j ON j.id=c.job_id
            WHERE c.phase='VALIDATION_REQUIRED' AND j.status='paused'
            AND j.last_outcome IN ('validation_pending','delivery_pending','waiting_ci','ci_failed','delivery_uncertain')
            AND c.request_id=?
            AND (? IS NULL OR c.job_id=?)
            ORDER BY j.priority DESC,c.job_id LIMIT 1""",
            (bound_task, job_id, job_id)).fetchone()
        if row is None:
            return False
        job = dict(row)
    # A saved but untested result belongs to local verification, not delivery.
    from codex_jobs import is_validation_checkpoint
    if is_validation_checkpoint(job['receipt']):
        return False
    try:
        artifact = _artifact(job['receipt'])
        epoch = int(clock())
        with db() as conn:
            existing = conn.execute('SELECT * FROM intervals_deliveries WHERE job_id=?',
                                    (job['job_id'],)).fetchone()
        grant_hash = runtime.validate(artifact, epoch, require_fresh=(
            existing is None or existing['phase'] in ('NEW','BRANCH_INTENT','FILE_INTENT')))
        with db() as conn:
            conn.execute("""INSERT OR IGNORE INTO intervals_deliveries
                (job_id,grant_id,grant_sha256,phase) VALUES (?,?,?,'NEW')""",
                (job['job_id'],runtime.grant['grant_id'],grant_hash))
            stored = conn.execute(
                'SELECT * FROM intervals_deliveries WHERE job_id=?',
                (job['job_id'],)).fetchone()
            if stored is None:
                raise ValueError('INTERVALS_GRANT_ID_ALREADY_CONSUMED')
            state = dict(stored)
        if (state['grant_sha256'] != grant_hash
                or state['grant_id'] != runtime.grant['grant_id']):
            raise ValueError('INTERVALS_GRANT_CHANGED')
        observed = runtime.transport.observe(artifact)
        if type(observed) is not dict or set(observed) != {
                'baseline','branch_sha','file_verified','pr','ci'}:
            raise ValueError('INTERVALS_REMOTE_PROOF_INVALID')
        contract.check_baseline(observed['baseline'])
        branch, pr = observed['branch_sha'], observed['pr']
        if branch is not None and (type(branch) is not str or not HEX40.fullmatch(branch)):
            raise ValueError('INTERVALS_REMOTE_HEAD_INVALID')
        if pr is not None and (type(pr) is not dict
                or set(pr) != {'number','draft','head','base','base_sha','body'}
                or type(pr['number']) is not int or pr['number'] < 1
                or pr['draft'] is not True or pr['head'] != branch
                or pr['base'] != contract.BASE_BRANCH
                or pr['base_sha'] != contract.BASELINE_SHA
                or pr['body'] != '<!-- jotasks-intervals:' + artifact['task_id'] + ' -->'):
            raise ValueError('INTERVALS_REMOTE_PR_INVALID')
        phase = state['phase']
        if phase == 'NEW':
            if branch is not None or pr is not None:
                raise ValueError('INTERVALS_BRANCH_PREEXISTS')
            operation = 'branch'
        elif phase == 'BRANCH_INTENT':
            if branch != contract.BASELINE_SHA or pr is not None:
                return _status(db, job, 'delivery_uncertain', reason='BRANCH_OUTCOME_UNCONFIRMED') or True
            operation = 'file'
        elif phase == 'FILE_INTENT':
            if (branch in (None, contract.BASELINE_SHA) or observed['file_verified'] is not True
                    or pr is not None):
                return _status(db, job, 'delivery_uncertain', reason='FILE_OUTCOME_UNCONFIRMED') or True
            operation = 'pr'
        elif phase in ('PR_INTENT', 'CI_PENDING'):
            if branch in (None, contract.BASELINE_SHA) or observed['file_verified'] is not True or pr is None:
                return _status(db, job, 'delivery_uncertain', reason='PR_OUTCOME_UNCONFIRMED') or True
            with db() as conn:
                conn.execute("""UPDATE intervals_deliveries SET phase='CI_PENDING',
                     commit_sha=?,pr_number=? WHERE job_id=?""",
                     (branch, pr['number'], job['job_id']))
            ci = observed['ci']
            if ci is None:
                _status(db, job, 'waiting_ci', commit=branch, pr=pr['number'])
                return True
            if ci.get('ci_status') == 'failed':
                _status(db, job, 'ci_failed', commit=branch, pr=pr['number'])
                return True
            if ci.get('ci_status') != 'success':
                _status(db, job, 'waiting_ci', commit=branch, pr=pr['number'])
                return True
            if (type(ci) is not dict
                    or ci.get('pr_number') != pr['number']
                    or type(ci.get('pr_number')) is not int):
                raise ValueError('INTERVALS_CI_PR_NUMBER_MISMATCH')
            contract.check_head(ci, task_id=artifact['task_id'], expected_head=branch,
                                source_sha256=artifact['file']['sha256'])
            _status(db, job, 'delivered', commit=branch, pr=pr['number'])
            return True
        else:
            raise ValueError('INTERVALS_DELIVERY_STATE_INVALID')
        intent = PHASES[operation]
        with db() as conn:
            updated = conn.execute(
                'UPDATE intervals_deliveries SET phase=? WHERE job_id=? AND phase=?',
                (intent, job['job_id'], phase))
            if updated.rowcount != 1:
                return True
        # Cancellation and approval are rechecked immediately before each write.
        def permitted():
            with db() as conn:
                current = conn.execute('SELECT status,cancel_requested FROM jobs '
                    'JOIN codex_tasks ON codex_tasks.job_id=jobs.id WHERE jobs.id=?',
                    (job['job_id'],)).fetchone()
            return (current is not None and current['status'] == 'paused'
                    and current['cancel_requested'] == 0
                    and runtime.validate(artifact, int(clock())) == grant_hash)
        runtime.transport.write(operation, artifact, expected_branch=branch,
                                allow_write=permitted)
        _status(db, job, 'delivery_pending', commit=state['commit_sha'],
                pr=state['pr_number'])
    except ValueError:
        _status(db, job, 'delivery_blocked', reason='INTERVALS_SCOPE_OR_APPROVAL_REJECTED')
    except Exception:
        _status(db, job, 'delivery_uncertain', reason='INTERVALS_TRANSPORT_UNCERTAIN')
    return True
