"""Fixed runner capability and root-owned lease journal. No SQLite writer.

Only the installed, authenticated owner may submit a capability. Root keeps a
second *capability audit*, not a queue: a claimed task can never register twice.
Backend has no request-controlled command, path, endpoint, label or workflow.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
import ci_profiles

REPOSITORY='jo-reference-owner/jotasks-reference-smoke'
REPOSITORY_ID=990000000007
PARENT='d71e825f868e7e878ef3b00307ede5cd6ce2baaf'
LABEL='jtci-990000000007-20261023'
# Literal hash is generated from reviewed acceptance_workflow.ISOLATED_CONTENT.
WORKFLOW_SHA256='e283a41046f8e1c61e5a7b627415e297205a87e4728ff1dc0bde4e4e5ded8cc0'
FIELDS={'schema','repository','repository_id','task_id','parent_sha','workflow_sha256',
        'runner_label','artifact_sha256','stage_intent','phase'}

def managed(binding):
    return type(binding) is dict and binding.get('schema')=='jotasks-runner-stage-v2'

def validate(binding):
    if managed(binding):
        p=ci_profiles.load_registry()
        if (set(binding)!=FIELDS|{'profile_sha256','grant_id','grant_expires'}
            or binding['repository']!=p.repository or type(binding['repository_id']) is not int
            or binding['repository_id']!=p.repository_id or binding['parent_sha']!=p.parent_sha
            or binding['workflow_sha256']!=p.workflow_sha256 or binding['runner_label']!=p.runner_label
            or binding['profile_sha256']!=p.fingerprint or binding['phase']!='DELIVERY_READY'
            or type(binding['grant_expires']) is not int or binding['grant_expires']<1):raise ValueError('RUNNER_SCOPE')
        for key,length in [('task_id',32),('artifact_sha256',64),('stage_intent',64),('grant_id',32)]:
            if type(binding[key]) is not str or not re.fullmatch('[0-9a-f]{'+str(length)+'}',binding[key]):raise ValueError('RUNNER_BINDING')
        return binding
    if (type(binding) is not dict or set(binding)!=FIELDS
        or binding.get('schema')!='jotasks-runner-stage-v1'
        or type(binding.get('repository_id')) is not int
        or binding.get('repository_id')!=REPOSITORY_ID
        or binding.get('repository')!=REPOSITORY or binding.get('parent_sha')!=PARENT
        or binding.get('workflow_sha256')!=WORKFLOW_SHA256
        or binding.get('runner_label')!=LABEL or binding.get('phase')!='DELIVERY_READY'):
        raise ValueError('RUNNER_SCOPE')
    for key,length in [('task_id',32),('artifact_sha256',64),('stage_intent',64)]:
        if type(binding[key]) is not str or not re.fullmatch('[0-9a-f]{'+str(length)+'}',binding[key]):
            raise ValueError('RUNNER_BINDING')
    return binding


def read_state(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as stream:
        st=os.fstat(stream.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid()
            or stat.S_IMODE(st.st_mode)!=0o600 or st.st_nlink!=1 or st.st_size>65536):
            raise ValueError('UNTRUSTED_LEASE')
        return json.loads(stream.read(65537))


class Gate:
    def __init__(self,root,backend,clock=time.time):
        self.root=Path(root);self.backend=backend;self.clock=clock
        st=self.root.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077:
            raise ValueError('UNTRUSTED_LEASE_ROOT')
        self.lock=threading.RLock()

    @contextmanager
    def locked(self):
        with self.lock:
            fd=os.open(self.root/'gate.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
            try:
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_nlink!=1 or info.st_mode&0o077:
                    raise ValueError('UNTRUSTED_LOCK')
                fcntl.flock(fd,fcntl.LOCK_EX)
                yield
            finally:os.close(fd)

    def _path(self,binding):
        validate(binding)
        return self.root/(binding['task_id']+'.json')

    def _save(self,path,state,create=False):
        # Never truncate an audit record. Same-filesystem rename and directory
        # fsync keep both claims and transitions durable across power loss.
        tmp=self.root/(path.name+'.tmp')
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:
            with os.fdopen(fd,'w') as stream:
                json.dump(state,stream,sort_keys=True);stream.flush();os.fsync(stream.fileno())
            if create:
                os.link(tmp,path,follow_symlinks=False);tmp.unlink()
            else:os.replace(tmp,path)
            d=os.open(self.root,os.O_DIRECTORY)
            try:os.fsync(d)
            finally:os.close(d)
        finally:
            if tmp.exists():tmp.unlink()

    def _bound(self,binding):
        path=self._path(binding);state=read_state(path)
        if state['binding']!=binding:raise ValueError('LEASE_BINDING_CHANGED')
        return path,state

    def start(self,binding):
        with self.locked():
            path=self._path(binding)
            if path.exists() or path.is_symlink():raise ValueError('ALREADY_CLAIMED')
            if managed(binding) and not self.clock()<binding['grant_expires']<=self.clock()+86400:raise ValueError('GRANT_EXPIRED')
            # Residual temp files are crash evidence, never discarded to retry.
            if list(self.root.glob('*.tmp')):raise ValueError('UNCERTAIN_JOURNAL')
            for previous in self.root.glob('*.json'):
                old=read_state(previous)
                if managed(binding) and old['binding'].get('grant_id')==binding['grant_id']:raise ValueError('GRANT_REPLAY')
                if old['binding']['stage_intent']==binding['stage_intent']:raise ValueError('INTENT_REPLAY')
                if old['phase']!='CLEANED':raise ValueError('ACTIVE_LEASE')
            state={'binding':dict(binding),'phase':'START_INTENT','runner_id':None,
                   'created':self.clock(),'deadline':self.clock()+1200,
                   'events':[{'phase':'START_INTENT','time':self.clock()}]}
            self._save(path,state,create=True)
            seen=self.backend.reconcile(binding)
            if (seen.get('clean') is not True or seen.get('parent_sha')!=binding['parent_sha']
                or seen.get('workflow_sha256')!=binding['workflow_sha256']):
                state['phase']='BLOCKED';self._save(path,state)
                raise ValueError('REMOTE_NOT_CLEAN')
            self.backend.approve_job=self.approve_job
            runner_id=self.backend.start(binding)
            if type(runner_id) is not int or runner_id<1:raise ValueError('RUNNER_ID')
            state.update(phase='REGISTERED',runner_id=runner_id,evidence=getattr(self.backend,'audit',{}))
            state['events'].append({'phase':'REGISTERED','time':self.clock()})
            self._save(path,state)
            return dict(state)

    def unclaimed(self,binding):
        """Positive read reconciliation, never a reset of a claimed start."""
        with self.locked():
            path=self._path(binding)
            if path.exists() or path.is_symlink() or list(self.root.glob('*.tmp')):
                raise ValueError('START_ALREADY_OR_UNCERTAINLY_CLAIMED')
            for previous in self.root.glob('*.json'):
                old=read_state(previous)
                if old['phase']!='CLEANED' or old['binding']['stage_intent']==binding['stage_intent']:
                    raise ValueError('ACTIVE_OR_REPLAYED_LEASE')
            seen=self.backend.reconcile(binding)
            if (seen.get('clean') is not True or seen.get('parent_sha')!=binding['parent_sha']
                or seen.get('workflow_sha256')!=binding['workflow_sha256']):
                raise ValueError('REMOTE_NOT_CLEAN')
            proof={'binding':dict(binding),'phase':'UNCLAIMED_REMOTE_CLEAN',
                   'runner_id':None,'created':self.clock(),'deadline':self.clock()+30}
            directory=self.root/'reconciliations';directory.mkdir(mode=0o700,exist_ok=True)
            info=directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
                raise ValueError('UNTRUSTED_RECONCILIATION_AUDIT')
            if len(list(directory.iterdir()))>=128:raise ValueError('RECONCILIATION_AUDIT_FULL')
            fd=os.open(directory/(binding['task_id']+'-'+str(time.time_ns())+'.json'),
                       os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'w') as stream:
                json.dump(proof,stream,sort_keys=True);stream.flush();os.fsync(stream.fileno())
            fd=os.open(directory,os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
            return proof

    def approve_job(self,binding,job,runner_id):
        # Called before acquiring backend.release_lock; cleanup holds the gate
        # lock before that lock. This order avoids monitor/cleanup deadlock.
        with self.locked():
            path,state=self._bound(binding)
            if (state['phase']!='REGISTERED' or state['runner_id']!=runner_id
                or self.clock()>=state['deadline']
                or (managed(binding) and self.clock()>=binding['grant_expires'])
                or type(job) is not dict or set(job)!={'task_id','head','run_id','job_id','pr'}
                or job['task_id']!=binding['task_id'] or type(job['head']) is not str
                or not re.fullmatch('[0-9a-f]{40}',job['head'])
                or any(type(job[k]) is not int or job[k]<1 for k in ('run_id','job_id','pr'))):raise ValueError('APPROVED_JOB_SCOPE')
            if list(self.root.glob('*.tmp')):raise ValueError('UNCERTAIN_JOURNAL')
            for previous in self.root.glob('*.json'):
                old=read_state(previous);approved=old.get('evidence',{}).get('approved_job')
                if approved and any(approved.get(k)==job[k] for k in ('head','run_id','job_id')):raise ValueError('JOB_REPLAY')
            state.setdefault('evidence',{})['approved_job']=dict(job)
            self._save(path,state)
            return True

    def status(self,binding):
        with self.locked():
            _,state=self._bound(binding)
            if self.clock()>=state['deadline'] and state['phase']!='CLEANED':
                raise ValueError('EXPIRED')
            return dict(state)

    def cleanup(self,binding):
        with self.locked():
            path,state=self._bound(binding)
            if state['phase']=='CLEANED':return dict(state)
            state['phase']='CLEANUP_INTENT';state['events'].append({'phase':'CLEANUP_INTENT','time':self.clock()});self._save(path,state)
            confirmed=self.backend.cleanup(binding,state['runner_id'])
            state['evidence']={**state.get('evidence',{}),**getattr(self.backend,'audit',{})}
            self._save(path,state)
            if confirmed is not True:raise ValueError('CLEANUP_UNCONFIRMED')
            state['phase']='CLEANED';state['events'].append({'phase':'CLEANED','time':self.clock()});self._save(path,state)
            return dict(state)
