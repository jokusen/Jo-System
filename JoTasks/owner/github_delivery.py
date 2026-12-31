"""Bounded GitHub delivery, invoked only by the existing JoTasks owner.

No credentials are copied or provisioned. Runtime is trusted local wiring, never
request data. Only the previously validated README-only acceptance artifact is
admitted. Every external write has a committed intent; uncertain intents are
read-reconciled, never replayed. No merge, deployment, model or hardware call.
"""
from dataclasses import dataclass
import base64
import hashlib
import json
import re
import subprocess
from urllib.parse import quote

import codex_provider
import acceptance_workflow


@dataclass(frozen=True)
class Runtime:
    repository: str
    base: str
    parent_sha: str
    workflows: tuple
    transport: object
    runner_profile: str = acceptance_workflow.HOSTED
    runner_id: int | None = None
    ci_profile: object = None
    cleanup_verified: bool = False
    approved_job: object = None

    def validate(self):
        acceptance_workflow.validate(self.runner_profile,self.repository,self.runner_id)
        if self.runner_profile==acceptance_workflow.MANAGED:
            import ci_profiles
            if (type(self.ci_profile) is not ci_profiles.Profile or self.ci_profile.validate().repository!=self.repository
                or self.ci_profile.parent_sha!=self.parent_sha or self.base!=self.ci_profile.base
                or type(self.cleanup_verified) is not bool):raise ValueError('MANAGED_DELIVERY_SCOPE')
        elif self.ci_profile is not None or self.cleanup_verified or self.approved_job is not None:raise ValueError('LEGACY_POLICY_CHANGED')
        if (not re.fullmatch(r'jo-reference-owner/[A-Za-z0-9_.-]{1,100}', self.repository)
                or self.base != (self.ci_profile.base if self.runner_profile==acceptance_workflow.MANAGED else 'main')
                or not re.fullmatch('[0-9a-f]{40}', self.parent_sha)
                or self.workflows != (acceptance_workflow.NAME,)
                or any(type(n) is not str or not 1 <= len(n) <= 100 for n in self.workflows)
                or not callable(getattr(self.transport, 'inspect', None))
                or not callable(getattr(self.transport, 'write', None))):
            raise ValueError('DELIVERY_RUNTIME_NOT_AUTHORIZED')


def target(runtime):
    runtime.validate()
    fields=[runtime.repository,runtime.base,runtime.parent_sha,runtime.workflows]
    if runtime.runner_profile in (acceptance_workflow.ISOLATED,acceptance_workflow.MANAGED):
        fields.extend([runtime.runner_profile,runtime.runner_id])
    if runtime.runner_profile==acceptance_workflow.MANAGED:fields.append(runtime.ci_profile.fingerprint)
    return json.dumps(fields,separators=(',', ':'))


def create_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS github_deliveries(
        job_id INTEGER PRIMARY KEY, target TEXT NOT NULL,
        phase TEXT NOT NULL DEFAULT 'NEW', commit_sha TEXT NOT NULL DEFAULT '',
        pr_number INTEGER, receipt TEXT NOT NULL DEFAULT '',
        last_checked INTEGER NOT NULL DEFAULT 0)''')


def _artifact(receipt, runtime):
    data = json.loads(receipt)
    task = data['task_id']
    if (data.get('phase') != 'DELIVERY_READY'
            or data.get('delivery_status') != 'NOT_DELIVERED'
            or data.get('hardware_action') != 'NONE'
            or type(task) is not str or not re.fullmatch('[0-9a-f]{32}', task)
            or data.get('parent_sha') != runtime.parent_sha
            or data.get('branch') != 'feature/codex-smoke-'+task
            or data.get('tests') != {'answer_returns_42': True}
            or type(data.get('files')) is not list or len(data['files']) != 1):
        raise ValueError('INVALID_DELIVERY_ARTIFACT')
    file = data['files'][0]
    if (set(file) != {'path', 'content', 'sha256'} or file['path'] != 'smoke.py'
            or type(file['content']) is not str
            or codex_provider.validate_smoke_source(file['content']) != file['content']
            or hashlib.sha256(file['content'].encode()).hexdigest() != file['sha256']):
        raise ValueError('INVALID_DELIVERY_FILE')
    return data


def _report(db, job, now, outcome, **evidence):
    result = json.dumps(dict(schema='jotasks-github-delivery-v1',
        task_id=job['request_id'], parent_sha=evidence.pop('parent_sha', ''),
        hardware_action='NONE', outcome=outcome, **evidence), sort_keys=True)
    with db() as conn:
        changed = conn.execute('''UPDATE jobs SET status=?,last_outcome=?,result=?,finished=?,
                        github_synced=0 WHERE id=? AND status='paused' ''',
                     ('done' if outcome == 'delivered' else 'paused', outcome,
                      result, now(), job['job_id']))
        if outcome == 'delivered' and changed.rowcount == 1:
            conn.execute("UPDATE github_deliveries SET phase='VERIFIED',receipt=? WHERE job_id=?",
                         (result, job['job_id']))
            conn.execute("UPDATE codex_tasks SET phase='DELIVERED' WHERE job_id=?", (job['job_id'],))


def tick(db, runtime, now, *, job_id=None):
    """One bounded reconciliation by sole owner; no model relaunch or DB sidecar.

    A caller controls polling interval. This function performs at most three
    writes, each preceded by durable intent and fresh remote readback.
    """
    if type(runtime) is not Runtime:
        return False
    runtime.validate()
    bound_target = target(runtime)
    with db() as conn:
        create_schema(conn)
        job = conn.execute('''SELECT c.* FROM codex_tasks c JOIN jobs j ON j.id=c.job_id
            LEFT JOIN github_deliveries d ON d.job_id=c.job_id
            WHERE c.phase='DELIVERY_READY' AND j.status='paused'
            AND (? IS NULL OR c.job_id=?)
            AND j.last_outcome IN ('delivery_pending','waiting_ci','ci_failed','delivery_uncertain','waiting_cleanup')
            ORDER BY COALESCE(d.last_checked,0),j.priority DESC,j.id LIMIT 1''', (job_id,job_id)).fetchone()
        if job is None:
            return False
        job = dict(job)
    try:
        artifact = _artifact(job['receipt'], runtime)
        with db() as conn:
            conn.execute('INSERT OR IGNORE INTO github_deliveries(job_id,target) VALUES(?,?)',
                         (job['job_id'], bound_target))
            state = dict(conn.execute('SELECT * FROM github_deliveries WHERE job_id=?',
                                      (job['job_id'],)).fetchone())
            conn.execute('''UPDATE github_deliveries SET last_checked=
                (SELECT COALESCE(MAX(last_checked),0)+1 FROM github_deliveries)
                WHERE job_id=?''', (job['job_id'],))
        if state['target'] != bound_target:
            raise ValueError('DELIVERY_TARGET_CHANGED')
        # Reload and verify before each stage, including read-only recovery.
        for _ in range(4):
            with db() as conn:
                status = conn.execute('SELECT status FROM jobs WHERE id=?', (job['job_id'],)).fetchone()
            if status is None or status['status'] != 'paused':
                return False
            seen = runtime.transport.inspect(runtime, artifact)
            if seen['base_sha'] != runtime.parent_sha:
                raise ValueError('STALE_BASE')
            head, pr = seen['head_sha'], seen['pr']
            if head is not None and not re.fullmatch('[0-9a-f]{40}', head):
                raise ValueError('INVALID_REMOTE_HEAD')
            if state['commit_sha'] and head != state['commit_sha']:
                raise ValueError('REMOTE_HEAD_CHANGED')
            if head is None:
                operation, intent = 'branch', 'BRANCH_INTENT'
            elif head == runtime.parent_sha:
                if pr is not None:
                    raise ValueError('UNEXPECTED_PR')
                operation, intent = 'file', 'FILE_INTENT'
            else:
                if seen['file_verified'] is not True:
                    raise ValueError('REMOTE_ARTIFACT_MISMATCH')
                if not state['commit_sha']:
                    with db() as conn:
                        conn.execute('UPDATE github_deliveries SET commit_sha=? WHERE job_id=?',
                                     (head, job['job_id']))
                    state['commit_sha'] = head
                if pr is None:
                    operation, intent = 'pr', 'PR_INTENT'
                else:
                    if type(pr) is not int or pr < 1 or (state['pr_number'] and pr != state['pr_number']):
                        raise ValueError('REMOTE_PR_CHANGED')
                    with db() as conn:
                        conn.execute('UPDATE github_deliveries SET phase=?,pr_number=? WHERE job_id=?',
                                     ('CI', pr, job['job_id']))
                    managed_evidence={}
                    if runtime.runner_profile==acceptance_workflow.MANAGED and seen['ci_passed']:
                        import github_broker
                        seen=github_broker.metadata(seen)
                        ci=seen.get('ci_evidence');approved=runtime.approved_job
                        if (not ci or not approved or approved!={'task_id':artifact['task_id'],'head':head,'pr':pr,'run_id':ci['run_id'],'job_id':ci['job_id']}
                            or ci['runner_id']!=runtime.runner_id):raise ValueError('ROOT_CI_EVIDENCE_MISMATCH')
                        managed_evidence=dict(ci=ci,cleanup_verified=runtime.cleanup_verified,profile_sha256=runtime.ci_profile.fingerprint,tests=artifact['tests'])
                    outcome = ('waiting_cleanup' if runtime.runner_profile==acceptance_workflow.MANAGED and seen['ci_passed'] is True and not runtime.cleanup_verified else 'delivered' if seen['ci_passed'] is True else
                               'ci_failed' if seen.get('ci_state') == 'FAILED' else 'waiting_ci')
                    _report(db, job, now, outcome,
                        parent_sha=runtime.parent_sha, repository=runtime.repository,
                        commit_sha=head, pr_number=pr,
                        pr_url=f'https://github.com/{runtime.repository}/pull/{pr}',
                        ci_verified=seen['ci_passed'] is True,**managed_evidence)
                    return True
            # Previously committed same-stage intent means write outcome unknown.
            # Never resubmit merely because an API read shows no effect yet.
            if state['phase'] == intent:
                _report(db, job, now, 'delivery_uncertain', parent_sha=runtime.parent_sha,
                        reason='WRITE_OUTCOME_UNCONFIRMED', stage=intent)
                return True
            # An unrelated existing branch is not proof this task created it.
            allowed = {'branch': ('NEW',), 'file': ('BRANCH_INTENT',),
                       'pr': ('FILE_INTENT',)}
            if state['phase'] not in allowed[operation]:
                raise ValueError('UNEXPECTED_REMOTE_STATE')
            with db() as conn:
                changed = conn.execute('''UPDATE github_deliveries SET phase=? WHERE job_id=?
                    AND EXISTS(SELECT 1 FROM jobs WHERE id=job_id AND status='paused')''',
                             (intent, job['job_id']))
                if changed.rowcount != 1:
                    return False
            state['phase'] = intent
            def allow_write():
                with db() as conn:
                    current=conn.execute('SELECT status FROM jobs WHERE id=?',
                                         (job['job_id'],)).fetchone()
                return current is not None and current['status']=='paused'
            runtime.transport.write(operation, runtime, artifact, allow_write=allow_write)
    except ValueError:
        _report(db, job, now, 'delivery_blocked', parent_sha=runtime.parent_sha,
                reason='TARGET_SCOPE_OR_REMOTE_VERIFICATION_FAILED')
    except Exception:
        # Raw stderr/API bodies/credentials/paths never reach SQLite or the UI.
        _report(db, job, now, 'delivery_uncertain', parent_sha=runtime.parent_sha,
                reason='TRANSPORT_OR_STORAGE_UNCERTAIN')
    return True


class GitHubCLI:
    """Existing owner gh login only. Never pass this transport to an executor.

    Construction does not enable a runtime; operator-reviewed local wiring is
    still required. No generic endpoint or command can arrive via an artifact.
    """
    def __init__(self, executable, *, expected_sha256=None):
        from pathlib import Path
        import os
        import stat
        path = Path(executable)
        info = path.lstat()
        pinned = False
        if expected_sha256 is not None:
            if type(expected_sha256) is not str or not re.fullmatch('[0-9a-f]{64}',expected_sha256):
                raise ValueError('UNTRUSTED_GH_EXECUTABLE')
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
            with os.fdopen(fd,'rb') as stream:
                actual=os.fstat(stream.fileno())
                if (actual.st_dev,actual.st_ino)!=(info.st_dev,info.st_ino) or actual.st_size>64*1024*1024:
                    raise ValueError('UNTRUSTED_GH_EXECUTABLE')
                digest=hashlib.file_digest(stream,'sha256').hexdigest()
            if digest!=expected_sha256:raise ValueError('UNTRUSTED_GH_EXECUTABLE')
            pinned=True
        if (not path.is_absolute() or path.is_symlink() or not stat.S_ISREG(info.st_mode)
                or (info.st_uid not in (0, os.getuid()) and not pinned) or info.st_mode & 0o022
                or not info.st_mode & 0o111):
            raise ValueError('UNTRUSTED_GH_EXECUTABLE')
        self.executable = str(path)
        self.expected_sha256 = expected_sha256

    def _api(self, runtime, path, payload=None, absent=False, method=None):
        if self.expected_sha256 is not None:
            GitHubCLI(self.executable,expected_sha256=self.expected_sha256)
        command = [self.executable, 'api', '--hostname', 'github.com',
                   '--method', method or ('GET' if payload is None else 'POST'),
                   '/repos/'+runtime.repository+('/'+path if path else '')]
        if payload is not None:
            command += ['--input', '-']
        result = subprocess.run(command, input=None if payload is None else json.dumps(payload),
            capture_output=True, text=True, timeout=15, shell=False)
        if result.returncode:
            # gh's JSON error body has numeric status; stderr is never parsed/copied.
            if absent:
                try:
                    if str(json.loads(result.stdout).get('status')) == '404': return None
                except (ValueError, AttributeError): pass
            raise RuntimeError('GITHUB_REQUEST_FAILED')
        if len(result.stdout) > 1_000_000:
            raise RuntimeError('GITHUB_RESPONSE_LIMIT')
        return json.loads(result.stdout)

    def mark_reviewed_ready(self,repository,number):
        # Narrow metadata transition for the already pinned reviewed PR.
        # No model controls this call or the executable/repository selection.
        need_repo=repository in ("jo-reference-owner/JoData","jo-reference-owner/JoDiag")
        if not need_repo or type(number) is not int or not 0<number<=9999999:
            raise ValueError("PROJECT_REVIEW_SCOPE")
        if self.expected_sha256 is not None:
            GitHubCLI(self.executable,expected_sha256=self.expected_sha256)
        result=subprocess.run([self.executable,"pr","ready",str(number),"--repo","github.com/"+repository],
                              capture_output=True,text=True,timeout=15,shell=False)
        if result.returncode:raise RuntimeError("GITHUB_REQUEST_FAILED")

    def inspect(self, runtime, artifact):
        runtime.validate()
        self._ci_evidence=None
        branch = artifact['branch']
        base = self._api(runtime, 'git/ref/heads/'+quote(runtime.base, safe=''))
        ref = self._api(runtime, 'git/ref/heads/'+quote(branch, safe=''), absent=True)
        head = ref['object']['sha'] if ref else None
        verified = False
        if head and head != runtime.parent_sha:
            commit = self._api(runtime, 'commits/'+head)
            files = commit.get('files', [])
            verified = ([p['sha'] for p in commit['parents']] == [runtime.parent_sha]
                and commit['commit']['message'] == 'JoTasks '+artifact['task_id']
                and len(files) == 1 and files[0]['filename'] == 'smoke.py'
                and files[0]['status'] == 'added')
            file = self._api(runtime, 'contents/smoke.py?ref='+head)
            content = base64.b64decode(file['content'])
            verified = verified and hashlib.sha256(content).hexdigest() == artifact['files'][0]['sha256']
        prs = self._api(runtime, 'pulls?state=all&per_page=100&head='+
                        quote('jo-reference-owner:'+branch, safe=''))
        if len(prs) > 1:
            raise ValueError('DUPLICATE_PR')
        pr = None
        if prs:
            candidate = prs[0]
            if (candidate['state'] != 'open' or candidate['draft'] is not True
                    or candidate['head']['sha'] != head
                    or candidate['head']['repo']['full_name'] != runtime.repository
                    or candidate['base']['ref'] != runtime.base
                    or candidate['base']['sha'] != runtime.parent_sha
                    or candidate.get('body') != '<!-- jotasks:'+artifact['task_id']+' -->'):
                raise ValueError('PR_BINDING_MISMATCH')
            pr = candidate['number']
        passed = False
        ci_state = 'PENDING'
        if pr and verified:
            runs = self._api(runtime, 'actions/runs?head_sha='+head+'&event=pull_request&per_page=100')
            items = runs['workflow_runs']
            if runs['total_count'] > len(items):
                raise ValueError('CI_PAGINATION_REQUIRED')
            if runtime.runner_profile==acceptance_workflow.MANAGED and items and (len(items)!=1 or items[0].get('run_attempt')!=1):raise ValueError('MANAGED_CI_RUN_SCOPE')
            latest = {}
            for run in items:
                if run['head_sha'] != head or run['event'] != 'pull_request':
                    raise ValueError('CI_HEAD_MISMATCH')
                if run.get('path') != acceptance_workflow.PATH:
                    continue
                if not any(p.get('number') == pr for p in run.get('pull_requests', [])):
                    continue
                if run['name'] not in latest or run['id'] > latest[run['name']]['id']:
                    latest[run['name']] = run
            passed = all(n in latest and latest[n]['status'] == 'completed' and
                         latest[n]['conclusion'] == 'success' and
                         self._runner_job_verified(runtime,latest[n]) for n in runtime.workflows)
            if passed:
                ci_state = 'PASSED'
            elif any(n in latest and latest[n]['status'] == 'completed' and
                     latest[n]['conclusion'] != 'success' for n in runtime.workflows):
                ci_state = 'FAILED'
            # Catch head drift during the multi-request evidence collection.
            current = self._api(runtime, 'git/ref/heads/'+quote(branch, safe=''))
            if current['object']['sha'] != head:
                raise ValueError('HEAD_CHANGED_DURING_CI_READ')
        result=dict(base_sha=base['object']['sha'], head_sha=head,
                    file_verified=bool(verified), pr=pr, ci_passed=passed,ci_state=ci_state)
        if passed and runtime.runner_profile==acceptance_workflow.MANAGED:result['ci_evidence']=self._ci_evidence
        return result

    def _runner_job_verified(self,runtime,run):
        if runtime.runner_profile == acceptance_workflow.HOSTED:
            return True
        runtime.validate()
        run_id=run.get('id'); attempt=run.get('run_attempt')
        if (type(run_id) is not int or run_id < 1 or type(attempt) is not int or attempt < 1):
            return False
        result=self._api(runtime,f'actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100')
        items=result.get('jobs',[])
        if type(result.get('total_count')) is not int or result['total_count'] != 1 or len(items) != 1:
            return False
        job=items[0]
        managed=runtime.runner_profile==acceptance_workflow.MANAGED
        if managed:
            approved=runtime.approved_job
            steps=job.get('steps')
            if (attempt!=1 or not approved or approved.get('run_id')!=run_id
                or approved.get('head')!=run['head_sha'] or approved.get('job_id')!=job.get('id')
                or type(steps) is not list or not 4<=len(steps)<=10
                or any(type(x) is not dict or x.get('status')!='completed' or x.get('conclusion') not in ('success','skipped') for x in steps)
                or not any(x.get('name')=='Verify exact PR head and harmless change' and x.get('conclusion')=='success' for x in steps)):
                return False
        verified=(job.get('name') == 'smoke' and job.get('head_sha') == run['head_sha']
                and job.get('status') == 'completed' and job.get('conclusion') == 'success'
                and type(job.get('runner_id')) is int and job['runner_id'] == runtime.runner_id
                and type(job.get('labels')) is list
                and 'self-hosted' in job['labels'] and (runtime.ci_profile.runner_label if managed else acceptance_workflow.RUNNER_LABEL) in job['labels'])
        if verified and managed:
            self._ci_evidence=dict(run_id=run_id,job_id=job['id'],runner_id=job['runner_id'],attempt=1,head=run['head_sha'],steps_verified=True)
        return verified

    def _mutate(self,runtime,path,payload,allow_write,**kwargs):
        if allow_write() is not True:
            raise ValueError('DELIVERY_CANCELLED')
        return self._api(runtime,path,payload,**kwargs)

    def write(self, operation, runtime, artifact, *, allow_write):
        if operation == 'branch':
            self._mutate(runtime, 'git/refs', dict(ref='refs/heads/'+artifact['branch'],
                          sha=runtime.parent_sha),allow_write)
        elif operation == 'file':
            self._commit_file(runtime, artifact,allow_write)
        elif operation == 'pr':
            self._mutate(runtime, 'pulls', dict(title='JoTasks '+artifact['task_id'],
                head=artifact['branch'], base=runtime.base, draft=True,
                body='<!-- jotasks:'+artifact['task_id']+' -->', maintainer_can_modify=False),allow_write)
        else:
            raise ValueError('UNADMITTED_WRITE')

    def _commit_file(self, runtime, artifact,allow_write):
        # Build immutable Git objects on the exact parent. A non-forced ref
        # update rejects intervening unrelated branch commits. Contents API
        # would instead commit on whichever head exists at request time.
        parent = self._api(runtime, 'git/commits/'+runtime.parent_sha)
        tree = self._api(runtime, 'git/trees/'+parent['tree']['sha'])
        # The exact baseline workflow is needed for pull_request CI. It is data
        # in local execution and must match the pinned safe workflow bytewise.
        recursive = self._api(runtime, 'git/trees/'+parent['tree']['sha']+'?recursive=1')
        flat = {e['path']:e for e in recursive['tree']}
        if (tree.get('truncated') or recursive.get('truncated') or
                set(flat) != {'README.md','.github','.github/workflows',acceptance_workflow.PATH}
                or flat['README.md']['mode'] != '100644'
                or flat[acceptance_workflow.PATH]['mode'] != '100644'
                or not 1 <= flat['README.md']['size'] <= 4096):
            raise ValueError('REMOTE_PARENT_SCOPE_MISMATCH')
        workflow = self._api(runtime, 'git/blobs/'+flat[acceptance_workflow.PATH]['sha'])
        if base64.b64decode(workflow['content']) != acceptance_workflow.content(runtime.runner_profile).encode():
            raise ValueError('REMOTE_WORKFLOW_NOT_TRUSTED')
        blob = self._mutate(runtime, 'git/blobs', dict(content=artifact['files'][0]['content'],
                          encoding='utf-8'),allow_write)
        new_tree = self._mutate(runtime, 'git/trees', dict(base_tree=parent['tree']['sha'],
            tree=[dict(path='smoke.py', mode='100644', type='blob', sha=blob['sha'])]),allow_write)
        commit = self._mutate(runtime, 'git/commits', dict(message='JoTasks '+artifact['task_id'],
            tree=new_tree['sha'], parents=[runtime.parent_sha]),allow_write)
        current = self._api(runtime, 'git/ref/heads/'+quote(artifact['branch'], safe=''))
        if current['object']['sha'] != runtime.parent_sha:
            raise ValueError('STALE_DELIVERY_BRANCH')
        self._mutate(runtime, 'git/refs/heads/'+quote(artifact['branch'], safe=''),
                  dict(sha=commit['sha'], force=False),allow_write, method='PATCH')
