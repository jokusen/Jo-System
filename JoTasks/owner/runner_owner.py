"""Automatic lifecycle invoked only by JoTasks' existing SQLite owner.

Root owns the minimal start/cleanup capability. Delivery stays in the existing
owner and existing task-bound GitHub Authority; no additional DB writer or API.
"""
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import stat
import struct
import subprocess
import acceptance_workflow as workflow
import codex_jobs
import ci_profiles
import github_broker
import github_delivery
import runner_start as cap

SOCKET=Path('/run/jotasks-runner/control.sock')
# Exact installed gh binary approved on jo-operator; no request/config chooses this.
GH_SHA256='2a50166c5728e8fdbe5ea924c008c7ba09b476dfe448f6af17c1b3ecb471a791'
def gh_transport():
    return github_delivery.GitHubCLI('/usr/bin/gh',expected_sha256=GH_SHA256)

def create_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS runner_stages(
        job_id INTEGER PRIMARY KEY,binding TEXT NOT NULL,phase TEXT NOT NULL,
        runner_id INTEGER,reason TEXT NOT NULL DEFAULT '')''')


def root_service_pid():
    data=subprocess.check_output(['/usr/bin/systemctl','show','jotasks-runner.service',
        '-p','MainPID','-p','User','-p','DynamicUser'],text=True,timeout=5)
    fields=dict(line.split('=',1) for line in data.splitlines())
    if fields.get('User') not in ('','root') or fields.get('DynamicUser')!='no':
        raise ValueError('UNTRUSTED_ROOT_SERVICE')
    pid=int(fields['MainPID'])
    if pid<1:raise ValueError('ROOT_SERVICE_INACTIVE')
    return pid


def validate_socket_unit(fields):
    expected={'ActiveState':'active','Listen':'/run/jotasks-runner/control.sock (Stream)',
              'Triggers':'jotasks-runner.service','SocketUser':'1000','SocketMode':'0600'}
    if fields!=expected:raise ValueError('UNTRUSTED_ACTIVATION_SOCKET')
    return True


def root_listener_pid():
    # PID1 owns the listening socket; the fixed root service receives its FD.
    root_service_pid()
    data=subprocess.check_output(['/usr/bin/systemctl','show','jotasks-runner.socket',
        '-p','ActiveState','-p','Listen','-p','Triggers','-p','SocketUser','-p','SocketMode'],text=True,timeout=5)
    validate_socket_unit(dict(line.split('=',1) for line in data.splitlines()))
    return 1


def mapped_owner_namespace(mapping):
    try:return [tuple(map(int,line.split())) for line in mapping.splitlines() if line.strip()]==[(1000,1000,1)]
    except (TypeError,ValueError):return False


def validate_root_peer(credentials,expected_pid,mapping):
    pid,uid,gid=credentials
    expected_uid=65534 if mapped_owner_namespace(mapping) else 0
    if type(expected_pid) is not int or expected_pid<1 or pid!=expected_pid or uid!=expected_uid:
        raise ValueError('UNTRUSTED_ROOT_PEER')
    return True


class StateUnconfirmed(RuntimeError):
    def __init__(self,reason):
        allowed={'ROOT_PHASE_START_INTENT','ROOT_PHASE_BLOCKED','ROOT_PHASE_CLEANUP_INTENT',
            'ROOT_REPLY_ValueError','ROOT_REPLY_FileNotFoundError','ROOT_REPLY_PermissionError',
            'ROOT_REPLY_RuntimeError','ROOT_REPLY_TimeoutError'}
        self.reason=reason if reason in allowed else 'RUNNER_STATE_UNCONFIRMED'
        super().__init__(self.reason)


def call(operation,binding):
    cap.validate(binding)
    mapping=Path('/proc/self/uid_map').read_text()
    root_uid=65534 if mapped_owner_namespace(mapping) else 0
    expected_pid=root_listener_pid()
    st=SOCKET.lstat();parent=SOCKET.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=root_uid or parent.st_mode&0o022
        or not stat.S_ISSOCK(st.st_mode) or st.st_uid!=os.getuid() or stat.S_IMODE(st.st_mode)!=0o600):
        raise ValueError('UNTRUSTED_RUNNER_ENDPOINT')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.settimeout(450);conn.connect(str(SOCKET))
        credentials=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        validate_root_peer(credentials,expected_pid,mapping)
        conn.sendall(json.dumps({'operation':operation,'binding':binding}).encode()+b'\n')
        data=b''
        while not data.endswith(b'\n'):
            part=conn.recv(8193-len(data))
            if not part or len(data)+len(part)>8192:raise ValueError('ROOT_RESPONSE_LIMIT')
            data+=part
    out=json.loads(data)
    if out.get('ok') is not True:raise StateUnconfirmed('ROOT_REPLY_'+str(out.get('error','UNKNOWN')))
    state=out['result']
    if state['binding']!=binding:raise ValueError('ROOT_BINDING_CHANGED')
    return state


def native_runtime_ready(*, owner_source=None, install=Path("/usr/local/lib/jotasks-runner")):
    """Installed root release must match the current immutable owner."""
    source=Path(__file__).resolve().parent if owner_source is None else Path(owner_source)
    mapping=Path("/proc/self/uid_map").read_text()
    uid=65534 if mapped_owner_namespace(mapping) else 0
    try:
        info=install.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=uid or info.st_mode&0o022:
            raise ValueError("NATIVE_ROOT_CUSTODY")
        def checked(p):
            info=p.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid!=uid or info.st_mode&0o022
                    or info.st_nlink!=1 or info.st_size>1024*1024):
                raise ValueError("NATIVE_ROOT_FILE")
            return p.read_bytes()
        manifest=json.loads(checked(install/"release.json"))
        if manifest["owner_head"]!=source.name or manifest["hardware_action"]!="NONE":
            raise ValueError("NATIVE_ROOT_RELEASE_CHANGED")
        for name in ("daemon.py","native_runner.py","native_systemd.py","native_systemd_worker.py"):
            raw=checked(install/name)
            if hashlib.sha256(raw).hexdigest()!=manifest["files"][name]["sha256"]:
                raise ValueError("NATIVE_ROOT_DIGEST")
        return True
    except (OSError,ValueError,TypeError,KeyError):
        raise ValueError("NATIVE_SYSTEMD_RUNNER_NOT_CONNECTED") from None


def call_native(binding):
    """Fixed typed operation; no alternate subprocess or unconfined fallback."""
    from ops.runner import native_runner
    native_runner.validate(binding)
    native_runtime_ready()
    mapping=Path("/proc/self/uid_map").read_text()
    root_uid=65534 if mapped_owner_namespace(mapping) else 0
    expected_pid=root_listener_pid()
    st=SOCKET.lstat();parent=SOCKET.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=root_uid or parent.st_mode&0o022
        or not stat.S_ISSOCK(st.st_mode) or st.st_uid!=os.getuid() or stat.S_IMODE(st.st_mode)!=0o600):
        raise ValueError("UNTRUSTED_RUNNER_ENDPOINT")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.settimeout(3600);conn.connect(str(SOCKET))
        credentials=struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        validate_root_peer(credentials,expected_pid,mapping)
        conn.sendall(json.dumps({"operation":"native-turn","binding":binding}).encode()+b"\n")
        data=b""
        while not data.endswith(b"\n"):
            part=conn.recv(131073-len(data))
            if not part or len(data)+len(part)>131072:raise ValueError("NATIVE_ROOT_RESPONSE_LIMIT")
            data+=part
    return native_runner.profile.native_response(json.loads(data),binding)


class InlineBroker:
    def __init__(self,policy):
        self.authority=github_broker.Authority(policy,gh_transport())
    def inspect(self,runtime,artifact):
        return github_broker.metadata(self.authority.handle(github_broker.request('inspect',runtime,artifact)))
    def write(self,operation,runtime,artifact,*,allow_write):
        if allow_write() is not True:raise ValueError('OWNER_REVOKED')
        if self.authority.handle(github_broker.request(operation,runtime,artifact))!={'written':True}:
            raise ValueError('BROKER_UNCONFIRMED')


def keep_journal_readable(journal):
    # WAL read-only opens on a truly read-only mount require existing WAL/SHM.
    # The sole owner retains one RO connection, without a read transaction, so
    # its last short writer connection cannot remove those sidecars. Root still
    # opens a fresh RO transaction for every authorization; never immutable=1.
    conn=sqlite3.connect(Path(journal).absolute().as_uri()+'?mode=ro',uri=True,timeout=5)
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('SELECT count(*) FROM sqlite_schema').fetchall()
        if conn.in_transaction:raise ValueError('JOURNAL_READER_TRANSACTION')
        return conn
    except BaseException:
        conn.close();raise


class Owner:
    def __init__(self,journal,root,source,transport=call,*,profile=None,approvals_path=None):
        self.journal=Path(journal);self.root=Path(root);self.source=Path(source)
        self.transport=transport;self.current=None;self.runtime=None
        self.profile=profile;self.approvals_path=approvals_path
        self._journal_guard=keep_journal_readable(self.journal)

    def admit(self,conn,task,now):
        if self.profile is None:raise ValueError('CI_MANAGED_PROFILE_REQUIRED')
        if ci_profiles.load_registry()!=self.profile:raise ValueError('CI_INSTALLED_PROFILE_CHANGED')
        return ci_profiles.admit(conn,task,now,self.profile,self.approvals_path)

    def tick(self,db):
        with db() as conn:
            create_schema(conn)
            # Stop admission while any previous stage is unresolved. Cancelled
            # and completed jobs are also selected so cleanup is never skipped.
            active=conn.execute("SELECT s.*,c.request_id,c.receipt,c.phase AS task_phase,j.status FROM runner_stages s JOIN codex_tasks c ON c.job_id=s.job_id JOIN jobs j ON j.id=s.job_id WHERE s.phase!='CLEANED' OR (c.phase='DELIVERY_READY' AND j.status='paused') ORDER BY s.job_id LIMIT 1").fetchone()
            if active is None:
                job=conn.execute("SELECT c.* FROM codex_tasks c JOIN jobs j ON j.id=c.job_id LEFT JOIN runner_stages s ON s.job_id=c.job_id WHERE c.phase='DELIVERY_READY' AND j.status='paused' AND j.last_outcome='delivery_pending' AND s.job_id IS NULL ORDER BY j.priority DESC,j.id LIMIT 1").fetchone()
                if job is None:return None
                profile=self.profile
                artifact=github_delivery._artifact(job['receipt'],github_delivery.Runtime(cap.REPOSITORY,profile.base if profile else 'main',profile.parent_sha if profile else cap.PARENT,(workflow.NAME,),gh_transport(),workflow.MANAGED if profile else workflow.ISOLATED,1,ci_profile=profile))
                binding=dict(schema='jotasks-runner-stage-v1',repository=cap.REPOSITORY,
                    repository_id=cap.REPOSITORY_ID,parent_sha=cap.PARENT,
                    workflow_sha256=cap.WORKFLOW_SHA256,runner_label=cap.LABEL,
                    task_id=artifact['task_id'],artifact_sha256=github_broker._digest(artifact),
                    stage_intent=secrets.token_hex(32),phase='DELIVERY_READY')
                if profile is not None:
                    ci_profiles.create_schema(conn)
                    grant=conn.execute('SELECT * FROM ci_grants WHERE job_id=?',(job['job_id'],)).fetchone()
                    if grant is None or grant['profile_sha256']!=profile.fingerprint:raise ValueError('CI_ADMISSION_MISSING')
                    binding.update(schema='jotasks-runner-stage-v2',parent_sha=profile.parent_sha,workflow_sha256=profile.workflow_sha256,runner_label=profile.runner_label,profile_sha256=profile.fingerprint,grant_id=grant['grant_id'],grant_expires=grant['expires'])
                    cap.validate(binding)
                conn.execute('INSERT INTO runner_stages(job_id,binding,phase) VALUES(?,?,?)',
                    (job['job_id'],json.dumps(binding,sort_keys=True),'START_INTENT'))
                job_id=job['job_id'];operation='start'
            else:
                active=dict(active);job_id=active['job_id'];binding=json.loads(active['binding'])
                operation='cleanup' if active['status']!='paused' or active['task_phase']!='DELIVERY_READY' else 'status'
        # The committed intent precedes IPC. On timeout/crash the next call is
        # STATUS; only authoritative unclaimed/remote-clean proof permits first
        # root admission. Existing or uncertain root claims never replay.
        try:
            state=self.transport(operation,binding)
            if operation=='status' and state['phase']=='UNCLAIMED_REMOTE_CLEAN':
                # Root certified no durable claim AND fresh empty remote runner/
                # task-branch/PR state. Keep the original owner intent unchanged.
                state=self.transport('start',binding)
            rid=state['runner_id']
            if rid is not None and (type(rid) is not int or rid<1):raise ValueError('RUNNER_ID')
            if state['phase'] not in ('REGISTERED','CLEANED'):raise StateUnconfirmed('ROOT_PHASE_'+str(state['phase']))
            with db() as conn:
                conn.execute('UPDATE runner_stages SET phase=?,runner_id=?,reason=? WHERE job_id=?',
                    (state['phase'],rid,'',job_id))
            if state['phase']=='CLEANED' and (active is None or active['task_phase']!='DELIVERY_READY' or active['status']!='paused'):
                self.current=None;self.runtime=None
                return None
            profile=self.profile if cap.managed(binding) else None
            approved=state.get('approved_job') if profile else None
            cleaned=state['phase']=='CLEANED'
            if profile and cleaned and state.get('cleanup_verified') is not True:raise ValueError('ROOT_CLEANUP_UNCONFIRMED')
            identity=(job_id,state['phase'],json.dumps(approved,sort_keys=True)) if profile else (job_id,state['phase'])
            if self.current!=identity:
                policy=github_broker.Policy(cap.REPOSITORY,cap.REPOSITORY_ID,binding['parent_sha'],
                    binding['task_id'],self.journal,os.getuid(),binding['artifact_sha256'],state['phase']=='REGISTERED',workflow.MANAGED if profile else workflow.ISOLATED,rid,
                    ci_profile=profile,cleanup_verified=cleaned if profile else False,approved_job=approved)
                self.runtime=github_delivery.Runtime(cap.REPOSITORY,profile.base if profile else 'main',binding['parent_sha'],
                    (workflow.NAME,),InlineBroker(policy),workflow.MANAGED if profile else workflow.ISOLATED,rid,
                    ci_profile=profile,cleanup_verified=cleaned if profile else False,approved_job=approved)
                self.current=identity
            return self.runtime
        except Exception as exc:
            reason=exc.reason if type(exc) is StateUnconfirmed else 'RUNNER_STATE_UNCONFIRMED'
            import traceback
            frame=traceback.extract_tb(exc.__traceback__)[-1]
            print('Runner state warning:',reason,type(exc).__name__,Path(frame.filename).name,frame.lineno,flush=True)
            with db() as conn:
                conn.execute('UPDATE runner_stages SET reason=? WHERE job_id=?',(reason,job_id))
            return None


def load(config_dir,data_dir):
    path=Path(config_dir)/'runner-automatic.json'
    if not path.exists() and not path.is_symlink():return None,None
    # Reuse established bounded private configuration admission.
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno());parent=path.parent.lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or stat.S_IMODE(st.st_mode)!=0o600
            or st.st_nlink!=1 or st.st_size>4096 or parent.st_uid!=os.getuid() or parent.st_mode&0o077):
            raise ValueError('UNTRUSTED_AUTOMATIC_CONFIG')
        config=json.load(f)
    if config=={'schema':'jotasks-runner-automatic-v2','approved':True}:
        profile=ci_profiles.load_registry()
        root=Path(data_dir)/'software-acceptance';source=root/'managed-source'
        import codex_provider
        if not codex_provider._private_root(root) or source.is_symlink() or not source.is_dir():raise ValueError('SOURCE_ROOT')
        if codex_jobs._snapshot(source,profile.parent_sha,workflow.MANAGED)[4] is None:raise ValueError('SOURCE_WORKFLOW')
        return codex_jobs.Runtime(Path('/unused-local-executor'),root,source,executor='local_smoke_v1',runner_profile=workflow.MANAGED,ci_profile=profile),Owner(Path(data_dir)/'jobs.sqlite3',root,source,profile=profile,approvals_path=Path(config_dir)/'ci-approvals.json')
    if config!={'schema':'jotasks-runner-automatic-v1','approved':True,'repository':cap.REPOSITORY,'parent_sha':cap.PARENT}:
        raise ValueError('AUTOMATIC_NOT_APPROVED')
    root=Path(data_dir)/'software-acceptance';source=root/'source'
    import codex_provider
    if not codex_provider._private_root(root) or source.is_symlink() or not source.is_dir():raise ValueError('SOURCE_ROOT')
    if codex_jobs._snapshot(source,cap.PARENT,workflow.ISOLATED)[4] is None:raise ValueError('SOURCE_WORKFLOW')
    return codex_jobs.Runtime(Path('/unused-local-executor'),root,source,executor='local_smoke_v1',runner_profile=workflow.ISOLATED),Owner(Path(data_dir)/'jobs.sqlite3',root,source)
