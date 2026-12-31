"""Root-only fixed lifecycle using the proven two-DynamicUser isolation."""
import base64
import hashlib
import json
import os
import re
from pathlib import Path
import select
import subprocess
import threading
import time
import isolation as iso
import runner_start as cap
import ci_profiles

INSTALL=Path('/usr/local/lib/jotasks-runner')

STATE=Path('/var/lib/jotasks-runner')

def completed_prior_pr(pr):
    """Only immutable, root-attested completed jobs may coexist with a new job."""
    try:
        head=pr['head']['sha']
        if (pr['draft'] is not True or not re.fullmatch('[0-9a-f]{40}',pr['base']['sha'])
            or pr['head']['repo']['id']!=cap.REPOSITORY_ID):return False
        if pr['number']==1 and head=='8ea3320edfe2b024c79b387d8f53b5ad47142aec':
            # The explicitly accepted historical E2E predates this root journal.
            approved={'run_id':990000000099,'head':head};runner_id=27
        else:
            match=re.fullmatch(r'feature/codex-smoke-([0-9a-f]{32})',pr['head']['ref'])
            if match is None:return False
            task=match.group(1);claim=cap.read_state(STATE/(task+'.json'))
            cap.validate(claim['binding'])
            approved=claim['evidence']['approved_job'];runner_id=claim['runner_id']
            if pr['base']['sha']!=claim['binding']['parent_sha']:return False
            if (claim['phase']!='CLEANED' or claim['binding']['task_id']!=task
                or claim['evidence'].get('runner_exit')!=0
                or approved['task_id']!=task or approved['pr']!=pr['number']
                or approved['head']!=head or type(runner_id) is not int or runner_id<1
                or type(approved['job_id']) is not int or approved['job_id']<1):return False
        if type(approved['run_id']) is not int or approved['run_id']<1:return False
        runs=iso.gh(['repos/'+cap.REPOSITORY+'/actions/workflows/smoke.yml/runs?event=pull_request&head_sha='+head])['workflow_runs']
        if len(runs)!=1:return False
        run=runs[0]
        if (run['id']!=approved['run_id'] or run['head_sha']!=head or run['run_attempt']!=1
            or run['event']!='pull_request' or run['status']!='completed' or run['conclusion']!='success'):return False
        jobs=iso.gh(['repos/'+cap.REPOSITORY+'/actions/runs/'+str(run['id'])+'/attempts/1/jobs'])['jobs']
        if len(jobs)!=1:return False
        job=jobs[0]
        return (job['name']=='smoke' and job['runner_id']==runner_id and job['head_sha']==head
            and job['status']=='completed' and job['conclusion']=='success'
            and ('job_id' not in approved or job['id']==approved['job_id']))
    except (KeyError,TypeError,ValueError,OSError):return False

class Backend:
    def __init__(self):
        self.runner=None;self.monitor=None;self.binding=None;self.error=None;self.audit={}
        self.release_lock=threading.Lock()
        self.stop=threading.Event()
        self.authorized=None;self.approve_job=None
        self.repository=cap.REPOSITORY;self.parent=cap.PARENT;self.base='main';self.workflow_sha256=cap.WORKFLOW_SHA256

    def configure(self,binding):
        if cap.managed(binding):
            cap.validate(binding)
            p=ci_profiles.load_registry()
            self.repository=p.repository;self.parent=p.parent_sha;self.base=p.base;self.workflow_sha256=p.workflow_sha256
            iso.configure_session({'task_id':binding['task_id'],'parent_sha':self.parent})

    def reconcile(self,binding):
        self.configure(binding)
        repo=iso.gh(['repos/'+self.repository])
        parent=iso.gh(['repos/'+self.repository+'/commits/'+self.base])['sha']
        workflow=iso.gh(['repos/'+self.repository+'/contents/.github/workflows/smoke.yml?ref='+self.parent])
        digest=hashlib.sha256(base64.b64decode(workflow['content'])).hexdigest()
        runners=iso.gh(['repos/'+self.repository+'/actions/runners?per_page=100'])
        # Completed root-attested earlier PRs remain reviewable. Unknown, changed
        # or pending PRs cannot compete for this fixed runner label.
        prs=iso.gh(['repos/'+self.repository+'/pulls?state=open&per_page=100'])
        branches=iso.gh(['repos/'+self.repository+'/git/matching-refs/heads/feature/codex-smoke-'+binding['task_id']])
        clean=(branches==[] and repo['id']==cap.REPOSITORY_ID and repo['private'] is True
            and repo['archived'] is False and runners['total_count']==0
            and len(prs)<100 and all(completed_prior_pr(p) for p in prs)
            and type(runners.get('total_count')) is int and len(runners.get('runners',[]))==runners['total_count']
            and not iso.BASE.exists())
        return dict(clean=clean,parent_sha=parent,workflow_sha256=digest)

    def _line(self,expected,timeout):
        if not select.select([self.runner.stdout],[],[],timeout)[0]:raise TimeoutError('RUNNER_HANDSHAKE')
        line=self.runner.stdout.readline(4097)
        if line.strip()!=expected:raise ValueError('RUNNER_HANDSHAKE')

    def start(self,binding):
        self.configure(binding)
        if self.binding is not None:raise ValueError('BACKEND_ALREADY_USED')
        self.binding=dict(binding)
        if cap.managed(binding) and not callable(self.approve_job):raise ValueError('DURABLE_APPROVAL_REQUIRED')
        script=(INSTALL/'isolation.py').read_bytes()
        with (INSTALL/'runner.tar.gz').open('rb') as stream:
            archive_digest=hashlib.file_digest(stream,'sha256').hexdigest()
        helper=iso.checked_file(INSTALL/'tar-compat',1000000)
        if archive_digest!=iso.DIGEST or hashlib.sha256(helper).hexdigest()!=iso.TAR_DIGEST:
            raise ValueError('PAYLOAD_HASH')
        iso.BASE.mkdir(mode=0o755);(iso.BASE/'ipc').mkdir(mode=0o755)
        iso.BASE.chmod(0o755);(iso.BASE/'ipc').chmod(0o755)
        (iso.BASE/'ipc/allowed').write_text('-1');(iso.BASE/'ipc/allowed').chmod(0o644)
        for role in ('runner','proxy'):
            root=iso.BASE/role;root.mkdir(mode=0o755)
            for folder in ('usr','etc/ssl/certs','proc','dev','sys','home','root','run','mnt','media','tmp','work','ipc','payload'):
                (root/folder).mkdir(parents=True,exist_ok=True)
            for link,target in (('bin','usr/bin'),('sbin','usr/sbin'),('lib','usr/lib'),('lib64','usr/lib64')):(root/link).symlink_to(target)
            # The service keeps umask077; only this token-free immutable
            # runtime skeleton is readable/traversable by the two DynamicUsers.
            for directory in [root]+list(root.rglob('*')):
                if directory.is_dir() and not directory.is_symlink():directory.chmod(0o755)
            (root/'payload/installer.py').write_bytes(script);(root/'payload/installer.py').chmod(0o444)
            if cap.managed(binding):
                session=root/'payload/session.json';session.write_text(json.dumps({'task_id':binding['task_id'],'parent_sha':self.parent}));session.chmod(0o444)
            hook=root/'payload/head-hook.sh';hook.write_text('#!/bin/sh\nexec /usr/bin/python3 -I /payload/installer.py --head-hook\n');hook.chmod(0o555)
            if role=='runner':
                (root/'payload/tar-compat').write_bytes(helper);(root/'payload/tar-compat').chmod(0o555)
        sf=Path('/run/systemd/system/'+iso.UNIT+'.slice')
        if sf.exists():raise ValueError('RESIDUAL_SLICE')
        sf.write_text('[Slice]\nCPUQuota=25%\nMemoryMax=2G\nMemorySwapMax=0\nTasksMax=64\n')
        subprocess.run(['/usr/bin/systemctl','daemon-reload'],check=True,timeout=20)
        subprocess.run(['/usr/bin/systemd-run','--system','--no-ask-password','--quiet','--collect',
            '--unit='+iso.UNIT+'-reap','--on-active=20m','--timer-property=AccuracySec=1s',
            '/usr/bin/python3','-I',str(INSTALL/'daemon.py'),'--reap'],check=True,timeout=15)
        self.runner=iso.start('runner',True)
        evidence={}
        if not select.select([self.runner.stdout],[],[],30)[0]:raise TimeoutError('BOUNDARY')
        report=iso.initial_report(self.runner,evidence)
        if (not 61184<=report['uid']<=65519 or report['netns']==os.readlink('/proc/self/ns/net')
            or report['pidns']==os.readlink('/proc/self/ns/pid')):raise ValueError('RUNNER_BOUNDARY')
        self.audit['boundary']=report
        (iso.BASE/'ipc/allowed').write_text(str(report['uid']))
        proxy=iso.start('proxy',True)
        if not select.select([proxy.stdout],[],[],30)[0]:raise TimeoutError('PROXY_BOUNDARY')
        pr=iso.initial_report(proxy,evidence)
        if pr['uid']==report['uid'] or not 61184<=pr['uid']<=65519:raise ValueError('PROXY_IDENTITY')
        self.audit['proxy_boundary']=pr
        os.chown(iso.BASE/'ipc',pr['uid'],pr['uid']);(iso.BASE/'ipc/proxygo').write_text('READY')
        until=time.monotonic()+15
        while not (iso.BASE/'ipc/egress.sock').is_socket():
            if time.monotonic()>until:raise TimeoutError('PROXY_SOCKET')
            time.sleep(.1)
        self.runner.stdin.write('{"mode":"prepare"}\n');self.runner.stdin.flush()
        self._line('READY_TO_REGISTER',180)
        if not callable(self.authorized) or self.authorized(binding) is not True:raise ValueError('OWNER_REVOKED')
        token=iso.gh(['-X','POST','repos/'+self.repository+'/actions/runners/registration-token'])
        self.runner.stdin.write(json.dumps({'token':token['token']})+'\n');self.runner.stdin.flush();token.clear()
        self._line('CONFIGURED_EPHEMERAL_DISABLEUPDATE',180)
        registration=iso.gh(['repos/'+self.repository+'/actions/runners?per_page=100'])
        rows=registration['runners']
        if cap.managed(binding) and (registration.get('total_count')!=1 or len(rows)!=1
            or type(rows[0].get('id')) is not int or rows[0]['id']<1
            or {x['name'] for x in rows[0].get('labels',[])}!={'self-hosted',binding['runner_label']}):raise ValueError('EXACT_RUNNER_REGISTRATION')
        if len(rows)!=1 or rows[0]['name']!=iso.NAME:raise ValueError('RUNNER_REGISTRATION')
        rid=rows[0]['id']
        self.monitor=threading.Thread(target=self._monitor,args=(binding,rid),daemon=True);self.monitor.start()
        return rid

    def _monitor(self,binding,rid):
        try:
            until=time.monotonic()+850
            while time.monotonic()<until and not self.stop.wait(2):
                prs=iso.gh(['repos/'+self.repository+'/pulls?state=open&head=jo-reference-owner:feature/codex-smoke-'+binding['task_id']])
                if len(prs)>1:raise ValueError('DUPLICATE_PR')
                if not prs:continue
                pr=prs[0]
                if (pr['draft'] is not True or pr['base']['sha']!=self.parent or pr['head']['repo']['id']!=cap.REPOSITORY_ID):
                    raise ValueError('PR_BINDING')
                if cap.managed(binding) and (pr.get('state')!='open' or pr['base'].get('ref')!=self.base
                    or pr['head'].get('ref')!='feature/codex-smoke-'+binding['task_id']
                    or pr.get('body')!='<!-- jotasks:'+binding['task_id']+' -->'
                    or pr['head']['repo'].get('full_name')!=self.repository):raise ValueError('EXACT_PR_BINDING')
                head=pr['head']['sha'];commit=iso.gh(['repos/'+self.repository+'/commits/'+head])
                if ([p['sha'] for p in commit['parents']]!=[self.parent] or [f['filename'] for f in commit['files']]!=['smoke.py']):
                    raise ValueError('COMMIT_BINDING')
                if cap.managed(binding) and (commit['files'][0].get('status')!='added'
                    or commit.get('commit',{}).get('message')!='JoTasks '+binding['task_id']):raise ValueError('EXACT_COMMIT_BINDING')
                file=iso.gh(['repos/'+self.repository+'/contents/smoke.py?ref='+head])
                if base64.b64decode(file['content'])!=b'def answer():\n    return 42\n':raise ValueError('REMOTE_ARTIFACT')
                if not callable(self.authorized) or self.authorized(binding) is not True:raise ValueError('OWNER_REVOKED')
                result=iso.gh(['repos/'+self.repository+'/actions/workflows/smoke.yml/runs?event=pull_request&head_sha='+head+'&per_page=100'])
                runs=result['workflow_runs']
                if cap.managed(binding) and result.get('total_count')!=len(runs):raise ValueError('RUN_ENUMERATION_INCOMPLETE')
                if len(runs)>1:raise ValueError('DUPLICATE_RUN')
                if not runs:continue
                run=runs[0]
                if run['run_attempt']!=1 or run['head_sha']!=head:raise ValueError('RUN_BINDING')
                result=iso.gh(['repos/'+self.repository+'/actions/runs/'+str(run['id'])+'/attempts/1/jobs?per_page=100'])
                jobs=result['jobs']
                if cap.managed(binding) and result.get('total_count')!=len(jobs):raise ValueError('JOB_ENUMERATION_INCOMPLETE')
                if not jobs:continue
                if len(jobs)!=1 or jobs[0]['name']!='smoke' or jobs[0]['status']!='queued':raise ValueError('JOB_BINDING')
                if cap.managed(binding):
                    job=jobs[0]
                    if (type(run.get('id')) is not int or run['id']<1 or run.get('event')!='pull_request'
                        or run.get('path')!='.github/workflows/smoke.yml'
                        or not any(x.get('number')==pr['number'] for x in run.get('pull_requests',[]))
                        or run.get('status')!='queued' or run.get('conclusion') is not None
                        or type(job.get('id')) is not int or job['id']<1
                        or job.get('head_sha')!=head or job.get('runner_id') not in (None,0)
                        or set(job.get('labels',[]))!={'self-hosted',binding['runner_label']}
                        or job.get('conclusion') is not None):raise ValueError('EXACT_QUEUED_JOB')
                    wf=iso.gh(['repos/'+self.repository+'/contents/.github/workflows/smoke.yml?ref='+head])
                    if hashlib.sha256(base64.b64decode(wf['content'])).hexdigest()!=binding['workflow_sha256']:raise ValueError('WORKFLOW_CHANGED')
                fresh=iso.gh(['repos/'+self.repository+'/pulls/'+str(pr['number'])])
                if fresh['head']['sha']!=head or fresh['base']['sha']!=self.parent:raise ValueError('STALE_HEAD')
                if iso.gh(['repos/'+self.repository+'/commits/'+self.base])['sha']!=self.parent:raise ValueError('STALE_PARENT')
                if not callable(self.authorized) or self.authorized(binding) is not True:raise ValueError('OWNER_REVOKED')
                approved={'task_id':binding['task_id'],'run_id':run['id'],'job_id':jobs[0]['id'],'head':head,'pr':pr['number']}
                if cap.managed(binding) and self.approve_job(binding,approved,rid) is not True:raise ValueError('DURABLE_APPROVAL_REQUIRED')
                with self.release_lock:
                    if self.stop.is_set():raise ValueError('CLEANUP_STARTED')
                    if self.authorized(binding) is not True:raise ValueError('OWNER_REVOKED')
                    self.audit['approved_job']=approved
                    (iso.BASE/'runner/payload/approved-job.json').write_text(json.dumps(approved))
                    (iso.BASE/'runner/payload/approved-job.json').chmod(0o444)
                    self.runner.stdin.write('{"mode":"run-approved-pr"}\n');self.runner.stdin.flush()
                if self.runner.wait(timeout=400)!=0:raise ValueError('RUNNER_EXIT')
                self.audit['runner_exit']=0
                return
            raise TimeoutError('NO_AUTHORIZED_JOB')
        except BaseException as exc:
            self.error=type(exc).__name__;self.audit['error_class']=self.error
        finally:
            # The root daemon owns cleanup/audit and positive remote readback.
            # Success is subsequently certified by existing owner exact-head CI.
            self.stop.set()

    def cleanup(self,binding,runner_id):
        self.configure(binding)
        self.audit['resources']=iso.resource_summary()
        try:
            data=iso.checked_file(iso.BASE/'ipc/egress-summary.json',32768)
            self.audit['egress']=iso.safe_egress_summary(json.loads(data))
        except FileNotFoundError:pass
        with self.release_lock:
            self.stop.set()
            errors=iso.cleanup()
        if not iso.deregister() or errors:return False
        return not iso.cleanup(remove=True) and not iso.BASE.exists()
