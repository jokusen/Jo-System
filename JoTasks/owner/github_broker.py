"""Short-lived, fixed-task gh authority. No queue, journal writer or retry.

Run only in the trusted host context. Mount only its socket into the isolated
owner, never into the executor. The journal is opened read-only. Credentials,
API bodies, generic endpoints and caller-supplied artifacts never cross IPC.
"""
from dataclasses import dataclass
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
import struct
import time

import acceptance_workflow
import github_delivery as delivery

LIMIT = 4096
INTENTS = dict(branch='BRANCH_INTENT', file='FILE_INTENT', pr='PR_INTENT')


def _private_dir(path):
    info=Path(path).lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError('UNTRUSTED_BROKER_DIRECTORY')


def _digest(artifact):
    return hashlib.sha256(json.dumps(artifact,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def request(operation,runtime,artifact):
    runtime.validate()
    delivery._artifact(json.dumps(artifact),runtime)
    return dict(runner_profile=runtime.runner_profile,runner_id=runtime.runner_id,operation=operation,repository=runtime.repository,parent_sha=runtime.parent_sha,
                task_id=artifact['task_id'],artifact_sha256=_digest(artifact))


@dataclass(frozen=True)
class Policy:
    repository: str
    repository_id: int
    parent_sha: str
    task_id: str
    journal: Path
    uid: int
    artifact_sha256: str
    writes_enabled: bool = False
    runner_profile: str = acceptance_workflow.HOSTED
    runner_id: int | None = None
    ci_profile: object = None
    cleanup_verified: bool = False
    approved_job: object = None

    def validate(self):
        delivery.Runtime(self.repository,self.ci_profile.base if self.ci_profile else 'main',self.parent_sha,
                         (acceptance_workflow.NAME,),Client,self.runner_profile,self.runner_id,self.ci_profile,self.cleanup_verified,self.approved_job).validate()
        if self.runner_profile in (acceptance_workflow.ISOLATED,acceptance_workflow.MANAGED) and self.repository_id != acceptance_workflow.REPOSITORY_ID:
            raise ValueError('INVALID_RUNNER_REPOSITORY_ID')
        if (type(self.repository_id) is not int or self.repository_id < 1
                or type(self.task_id) is not str or not re.fullmatch('[0-9a-f]{32}',self.task_id)
                or type(self.uid) is not int or self.uid != os.getuid()
                or type(self.artifact_sha256) is not str
                or not re.fullmatch('[0-9a-f]{64}',self.artifact_sha256)
                or type(self.writes_enabled) is not bool
                or not Path(self.journal).is_absolute()):
            raise ValueError('INVALID_BROKER_POLICY')
        _private_dir(Path(self.journal).parent)
        info=Path(self.journal).lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid
                or info.st_nlink != 1 or info.st_mode & 0o022):
            raise ValueError('UNTRUSTED_BROKER_JOURNAL')


class Authority:
    def __init__(self,policy,transport,*,identity=None,lifetime=1200):
        policy.validate()
        if not 1 <= lifetime <= 1200: raise ValueError('INVALID_BROKER_LIFETIME')
        self.policy=policy
        self.runtime=delivery.Runtime(policy.repository,policy.ci_profile.base if policy.ci_profile else 'main',policy.parent_sha,
                                      (acceptance_workflow.NAME,),transport,policy.runner_profile,policy.runner_id,policy.ci_profile,policy.cleanup_verified,policy.approved_job)
        self.identity=identity or (lambda: transport._api(self.runtime,''))
        self.deadline=time.monotonic()+lifetime
        self.claimed=set()
        # A broker restart must not turn an already committed uncertain intent
        # into permission to replay it. Only read reconciliation is then allowed.
        row=self._row(required=False)
        if row and row['delivery_phase'] in INTENTS.values():
            self.claimed.add(row['delivery_phase'])

    def _row(self,required=True):
        self.policy.validate()
        uri=Path(self.policy.journal).as_uri()+'?mode=ro'
        with closing(sqlite3.connect(uri,uri=True,timeout=1)) as conn:
            conn.row_factory=sqlite3.Row
            conn.execute('PRAGMA query_only=ON')
            row=conn.execute('''SELECT c.*,j.status,d.phase AS delivery_phase,d.target
                FROM codex_tasks c JOIN jobs j ON j.id=c.job_id
                LEFT JOIN github_deliveries d ON d.job_id=c.job_id
                WHERE c.request_id=?''',(self.policy.task_id,)).fetchone()
        if row is None and required: raise ValueError('BROKER_TASK_MISSING')
        return row

    def _bound(self):
        if time.monotonic() >= self.deadline: raise ValueError('BROKER_EXPIRED')
        row=self._row()
        if row['phase'] != 'DELIVERY_READY' or row['status'] != 'paused':
            raise ValueError('BROKER_TASK_NOT_READY')
        artifact=delivery._artifact(row['receipt'],self.runtime)
        if (artifact['task_id'] != self.policy.task_id
                or _digest(artifact) != self.policy.artifact_sha256):
            raise ValueError('BROKER_TASK_MISMATCH')
        return row,artifact

    def _allow(self,operation):
        row,_=self._bound()
        target=delivery.target(self.runtime)
        return (self.policy.writes_enabled is True and row['delivery_phase']==INTENTS[operation]
                and row['target']==target)

    def handle(self,data):
        row,artifact=self._bound()
        if (type(data) is not dict or set(data)!=set(request('inspect',self.runtime,artifact))
                or data.get('operation') not in ('inspect',*INTENTS)
                or data != request(data['operation'],self.runtime,artifact)):
            raise ValueError('BROKER_SCOPE_MISMATCH')
        identity=self.identity()
        if (identity.get('id') != self.policy.repository_id
                or type(identity.get('id')) is not int
                or identity.get('full_name') != self.policy.repository
                or identity.get('private') is not True or identity.get('archived') is not False):
            raise ValueError('BROKER_REPOSITORY_MISMATCH')
        operation=data['operation']
        if operation=='inspect':
            return metadata(self.runtime.transport.inspect(self.runtime,artifact))
        intent=INTENTS[operation]
        if intent in self.claimed or not self._allow(operation):
            raise ValueError('BROKER_WRITE_NOT_AUTHORIZED')
        seen=metadata(self.runtime.transport.inspect(self.runtime,artifact))
        if (seen['base_sha']!=self.policy.parent_sha
                or (operation=='branch' and seen['head_sha'] is not None)
                or (operation=='file' and (seen['head_sha']!=self.policy.parent_sha or seen['pr'] is not None))
                or (operation=='pr' and (seen['head_sha'] in (None,self.policy.parent_sha)
                    or seen['file_verified'] is not True or seen['pr'] is not None))):
            raise ValueError('BROKER_REMOTE_STATE_CHANGED')
        self.claimed.add(intent)  # before any external write, including timeout
        self.runtime.transport.write(operation,self.runtime,artifact,
                                      allow_write=lambda: self._allow(operation))
        return {'written':True}


def metadata(data):
    result={k:data[k] for k in ('base_sha','head_sha','file_verified','pr','ci_passed')}
    result['ci_state']=data.get('ci_state','PASSED' if data['ci_passed'] else 'PENDING')
    if (type(result['base_sha']) is not str or not re.fullmatch('[0-9a-f]{40}',result['base_sha'])
            or (result['head_sha'] is not None and (type(result['head_sha']) is not str
                or not re.fullmatch('[0-9a-f]{40}',result['head_sha'])))
            or type(result['file_verified']) is not bool or type(result['ci_passed']) is not bool
            or (result['pr'] is not None and (type(result['pr']) is not int or result['pr']<1))
            or result['ci_state'] not in ('PENDING','PASSED','FAILED')
            or result['ci_passed'] != (result['ci_state']=='PASSED')
            or (result['ci_passed'] and (not result['file_verified'] or not result['pr']))):
        raise ValueError('INVALID_BROKER_METADATA')
    if 'ci_evidence' in data:
        e=data['ci_evidence']
        if (type(e) is not dict or set(e)!={'run_id','job_id','runner_id','attempt','head','steps_verified'}
            or any(type(e.get(k)) is not int or e[k]<1 for k in ('run_id','job_id','runner_id'))
            or type(e['attempt']) is not int or e['attempt']!=1 or e['head']!=result['head_sha']
            or e['steps_verified'] is not True or not result['ci_passed']):raise ValueError('INVALID_CI_EVIDENCE')
        result['ci_evidence']=dict(e)
    return result


def peer_uid(sock):
    return struct.unpack('3i',sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]


def _receive(sock):
    data=bytearray()
    while b'\n' not in data:
        chunk=sock.recv(min(1024,LIMIT+1-len(data)))
        if not chunk: raise ValueError('BROKER_INCOMPLETE_FRAME')
        data.extend(chunk)
        if len(data)>LIMIT: raise ValueError('BROKER_FRAME_LIMIT')
    if not data.endswith(b'\n') or data.count(b'\n')!=1:
        raise ValueError('BROKER_INVALID_FRAME')
    return json.loads(data)


def _send(sock,data):
    payload=json.dumps(data,separators=(',',':')).encode()+b'\n'
    if len(payload)>LIMIT: raise ValueError('BROKER_FRAME_LIMIT')
    sock.sendall(payload)


class Client:
    def __init__(self,path):
        self.path=Path(path)
        if not self.path.is_absolute(): raise ValueError('INVALID_BROKER_SOCKET')
        _private_dir(self.path.parent)

    def _check_socket(self):
        _private_dir(self.path.parent)
        info=self.path.lstat()
        if (not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid()
                or stat.S_IMODE(info.st_mode)!=0o600):
            raise ValueError('UNTRUSTED_BROKER_SOCKET')

    def _call(self,operation,runtime,artifact):
        payload=request(operation,runtime,artifact)
        try:
            self._check_socket()
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
                sock.settimeout(180)
                sock.connect(str(self.path))
                if peer_uid(sock)!=os.getuid(): raise ValueError('UNTRUSTED_BROKER_PEER')
                _send(sock,payload)
                response=_receive(sock)
            if (type(response) is not dict or set(response)!={'ok','result'}
                    or response['ok'] is not True):
                raise ValueError('BROKER_REQUEST_FAILED')
            return response['result']
        except (OSError,ValueError,TypeError):
            raise RuntimeError('BROKER_REQUEST_FAILED') from None

    def inspect(self,runtime,artifact):
        return metadata(self._call('inspect',runtime,artifact))

    def write(self,operation,runtime,artifact,*,allow_write):
        if operation not in INTENTS or allow_write() is not True:
            raise ValueError('BROKER_WRITE_NOT_AUTHORIZED')
        if self._call(operation,runtime,artifact)!={'written':True}:
            raise RuntimeError('BROKER_WRITE_UNCONFIRMED')


class Listener:
    def __init__(self,path,authority):
        self.path=Path(path); self.authority=authority; self.sock=None

    def __enter__(self):
        if not self.path.is_absolute(): raise ValueError('INVALID_BROKER_SOCKET')
        _private_dir(self.path.parent)
        if self.path.exists() or self.path.is_symlink():
            raise ValueError('BROKER_SOCKET_EXISTS')
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        try:
            self.sock.bind(str(self.path)); self.path.chmod(0o600)
            self.inode=self.path.lstat().st_ino
            self.sock.listen(1); self.sock.settimeout(.2)
        except Exception:
            self.sock.close(); raise
        return self

    def serve(self,stop):
        count=0
        while not stop.is_set() and time.monotonic()<self.authority.deadline and count<128:
            try: conn,_=self.sock.accept()
            except socket.timeout: continue
            count+=1
            with conn:
                conn.settimeout(2)
                try:
                    if peer_uid(conn)!=self.authority.policy.uid:
                        raise ValueError('BROKER_PEER_DENIED')
                    result=self.authority.handle(_receive(conn))
                    _send(conn,{'ok':True,'result':result})
                except Exception:
                    try: _send(conn,{'ok':False,'result':None})
                    except OSError: pass

    def __exit__(self,*args):
        self.sock.close()
        try:
            if self.path.lstat().st_ino==self.inode: self.path.unlink()
        except FileNotFoundError: pass


def main():
    """Trusted host launcher; no caller can toggle writes through the socket."""
    import argparse
    import threading
    parser=argparse.ArgumentParser()
    parser.add_argument('--policy',required=True)
    args=parser.parse_args()
    path=Path(args.policy)
    _private_dir(path.parent)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid()
                or stat.S_IMODE(info.st_mode)!=0o600 or info.st_nlink!=1 or info.st_size>4096):
            raise ValueError('UNTRUSTED_BROKER_POLICY')
        config=json.loads(os.read(fd,4097))
    finally: os.close(fd)
    # New dataclass defaults may be serialized by legacy local callers.
    # Managed authority is wired inline by Owner, never enabled by this file.
    for key,default in [('ci_profile',None),('cleanup_verified',False),('approved_job',None)]:
        if key in config:
            if config[key] is not default:raise ValueError('MANAGED_INLINE_OWNER_REQUIRED')
            config.pop(key)
    if (set(config)!={'schema','repository','repository_id','parent_sha','task_id','journal',
                      'uid','artifact_sha256','writes_enabled','socket'}
            and set(config)!={'schema','repository','repository_id','parent_sha','task_id','journal',
                      'uid','artifact_sha256','writes_enabled','socket','runner_profile','runner_id'}
            or config.pop('schema')!='jotasks-gh-broker-v1'):
        raise ValueError('INVALID_BROKER_POLICY')
    sock=config.pop('socket'); config['journal']=Path(config['journal'])
    authority=Authority(Policy(**config),delivery.GitHubCLI('/usr/bin/gh'))
    import signal
    stop=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_: stop.set())
    signal.signal(signal.SIGINT,lambda *_: stop.set())
    with Listener(sock,authority) as listener: listener.serve(stop)


if __name__=='__main__': main()
