#!/usr/bin/python3
"""Root-owned fixed Unix capability endpoint, never a command service."""
import sys
from pathlib import Path
# -I excludes caller-controlled Python paths. Only immutable installed code loads.
INSTALL=Path('/usr/local/lib/jotasks-runner')
sys.path.insert(0,str(INSTALL))
import json
import os
import signal
import socket
import sqlite3
import stat
import struct
import subprocess
import threading
import time
from contextlib import closing
import runner_start as cap
from backend import Backend
import native_runner

STATE=Path('/var/lib/jotasks-runner')
SOCKET=Path('/run/jotasks-runner/control.sock')
OWNER_CODE=Path('/opt/jotasks-managed/owner/jotasks.py')
JOURNAL=Path('/home/jo-operator/.local/share/jotasks-reference/jobs.sqlite3')

def owner_pid():
    def drop():os.setgroups([]);os.setgid(1000);os.setuid(1000)
    text=subprocess.check_output(['/usr/bin/systemctl','--user','show','jotasks.service','-p','MainPID','--value'],
        env={'PATH':'/usr/bin:/bin','HOME':'/home/jo-operator','XDG_RUNTIME_DIR':'/run/user/1000',
             'DBUS_SESSION_BUS_ADDRESS':'unix:path=/run/user/1000/bus'},preexec_fn=drop,text=True,timeout=5)
    return int(text.strip())

def peer(conn):
    pid,uid,gid=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    if uid!=1000 or pid!=owner_pid():raise ValueError('NOT_CURRENT_OWNER')
    args=Path('/proc',str(pid),'cmdline').read_bytes().split(b'\0')
    if str(OWNER_CODE).encode() not in args or b'serve' not in args:raise ValueError('OWNER_SOURCE')
    return pid

def journal_binding(binding):
    # Read as UID1000 in a bounded subprocess. No root sqlite parser opens a
    # user-controlled DB, and the runner cannot access this journal or code.
    script="""import sqlite3,json,sys,hashlib
from contextlib import closing
with closing(sqlite3.connect('file:/home/jo-operator/.local/share/jotasks-reference/jobs.sqlite3?mode=ro',uri=True,timeout=1)) as c:
 c.row_factory=sqlite3.Row
 row=c.execute('SELECT c.job_id,c.receipt,c.phase,j.status,s.binding,s.phase AS stage_phase FROM codex_tasks c JOIN jobs j ON j.id=c.job_id JOIN runner_stages s ON s.job_id=c.job_id WHERE c.request_id=?',(sys.argv[1],)).fetchone()
 if row is None:raise ValueError('MISSING')
 row=dict(row)
 if sys.argv[2]=='managed':
  grant=c.execute('SELECT grant_id,profile_sha256,expires FROM ci_grants WHERE job_id=?',(row['job_id'],)).fetchone()
  row['grant']=dict(grant) if grant else None
 print(json.dumps(row))
"""
    def drop():os.setgroups([]);os.setgid(1000);os.setuid(1000)
    result=subprocess.run(['/usr/bin/python3','-I','-c',script,binding['task_id'],'managed' if cap.managed(binding) else 'legacy'],preexec_fn=drop,
        env={'PATH':'/usr/bin:/bin'},capture_output=True,text=True,timeout=5)
    if result.returncode or len(result.stdout)>32768:raise ValueError('OWNER_JOURNAL')
    row=json.loads(result.stdout)
    import hashlib
    artifact=json.loads(row['receipt'])
    digest=hashlib.sha256(json.dumps(artifact,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if (json.loads(row['binding'])!=binding or digest!=binding['artifact_sha256']
        or row['phase']!='DELIVERY_READY' or row['status']!='paused'
        or row['stage_phase'] not in ('START_INTENT','REGISTERED') or artifact['task_id']!=binding['task_id']
        or artifact['parent_sha']!=binding['parent_sha'] or artifact['hardware_action']!='NONE'
        or artifact.get('files')!=[{'path':'smoke.py','content':'def answer():\n    return 42\n',
            'sha256':hashlib.sha256(b'def answer():\n    return 42\n').hexdigest()}]):
        raise ValueError('OWNER_STAGE_CHANGED')
    if cap.managed(binding):
        if row.get('grant')!={'grant_id':binding['grant_id'],'profile_sha256':binding['profile_sha256'],'expires':binding['grant_expires']}:raise ValueError('OWNER_GRANT_CHANGED')
        if time.time()>=binding['grant_expires']:raise ValueError('OWNER_GRANT_EXPIRED')
    return True

def receive(conn):
    data=b''
    while not data.endswith(b'\n'):
        part=conn.recv(4097-len(data))
        if not part or len(data)+len(part)>4096:raise ValueError('FRAME_LIMIT')
        data+=part
    def unique(pairs):
        value=dict(pairs)
        if len(value)!=len(pairs):raise ValueError('DUPLICATE_FRAME_FIELD')
        return value
    value=json.loads(data,object_pairs_hook=unique)
    if type(value) is not dict or set(value)!={'operation','binding'}:raise ValueError('FRAME_SCHEMA')
    if value['operation']=='native-turn':
        native_runner.validate(value['binding'])
    else:
        cap.validate(value['binding'])
        if value['operation'] not in ('start','status','cleanup'):raise ValueError('OPERATION')
    return value

def reap(gate):
    ok=True
    try:native_runner.reap()
    except Exception:ok=False
    for path in STATE.glob('*.json'):
        state=cap.read_state(path)
        if state['phase']!='CLEANED':
            try:gate.cleanup(state['binding'])
            except Exception:ok=False
    return ok

def inherited_listener():
    if (os.environ.get('LISTEN_PID')!=str(os.getpid()) or os.environ.get('LISTEN_FDS')!='1'
        or os.environ.get('LISTEN_FDNAMES')!='control'):
        raise ValueError('FIXED_SOCKET_ACTIVATION_REQUIRED')
    listener=socket.fromfd(3,socket.AF_UNIX,socket.SOCK_STREAM)
    try:
        if (listener.family!=socket.AF_UNIX or listener.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)!=socket.SOCK_STREAM
            or listener.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)!=1
            or listener.getsockname()!=str(SOCKET)):
            raise ValueError('WRONG_ACTIVATION_SOCKET')
        os.close(3)
        for name in ('LISTEN_PID','LISTEN_FDS','LISTEN_FDNAMES'):os.environ.pop(name,None)
        return listener
    except BaseException:
        listener.close();raise


def main():
    if os.geteuid()!=0:raise SystemExit('ROOT_INSTALL_REQUIRED')
    backend=Backend();backend.authorized=journal_binding;gate=cap.Gate(STATE,backend)
    if sys.argv[1:]==['--reap']:
        if not reap(gate):raise SystemExit('CLEANUP_UNCONFIRMED')
        return
    if sys.argv[1:]:raise SystemExit('NO_ARGUMENTS')
    # Interrupted start is never repeated. Clean its uniquely named remote
    # registration before opening the endpoint; retain audit tombstones.
    if not reap(gate):raise SystemExit('STARTUP_CLEANUP_UNCONFIRMED')
    stop=threading.Event()
    for signum in (signal.SIGTERM,signal.SIGINT):signal.signal(signum,lambda *a:stop.set())
    with inherited_listener() as listener:
        listener.settimeout(.5)
        try:
            while not stop.is_set():
                # Independent timer also reaps on daemon crash. This loop
                # handles normal completion/error without waiting 20 minutes.
                externally_cleaned=False
                if backend.binding is not None:
                    try:externally_cleaned=gate.status(backend.binding)['phase']=='CLEANED'
                    except ValueError:externally_cleaned=True
                if backend.binding is not None and (backend.stop.is_set() or externally_cleaned):
                    if externally_cleaned and backend.cleanup(backend.binding,None) is not True:raise ValueError('EXTERNAL_CLEANUP_UNCONFIRMED')
                    gate.cleanup(backend.binding);backend=Backend();backend.authorized=journal_binding;gate.backend=backend
                try:conn,_=listener.accept()
                except socket.timeout:continue
                with conn:
                    conn.settimeout(2)
                    operation=None
                    try:
                        peer(conn);request=receive(conn);operation=request['operation'];binding=request['binding']
                        if operation=='native-turn':
                            if backend.binding is not None:raise ValueError('CI_RUNNER_BUSY')
                            # Peer check already admitted the current owner;
                            # native runner independently verifies the signed
                            # journal and exact once-only public task pins.
                            public=native_runner.run(binding)
                        else:
                            if operation=='start':
                                native_runner.idle()
                                journal_binding(binding)
                            if operation=='status':
                                try:result=gate.status(binding)
                                except FileNotFoundError:
                                    journal_binding(binding)
                                    result=gate.unclaimed(binding)
                            else:result=getattr(gate,operation)(binding)
                            public={key:result[key] for key in ('binding','phase','runner_id','created','deadline')}
                            if cap.managed(binding):
                                public['approved_job']=result.get('evidence',{}).get('approved_job')
                                public['cleanup_verified']=result['phase']=='CLEANED'
                        out={'ok':True,'result':public}
                    except Exception as exc:
                        # No input, exception text, GitHub payload or credential logging.
                        out=(native_runner.profile.native_error_frame(exc)
                             if operation=='native-turn' else
                             {'ok':False,'error':type(exc).__name__})
                    try:conn.sendall(json.dumps(out).encode()+b'\n')
                    except OSError:pass
        finally:
            if not reap(gate):raise RuntimeError('CLEANUP_UNCONFIRMED')

if __name__=='__main__':main()
