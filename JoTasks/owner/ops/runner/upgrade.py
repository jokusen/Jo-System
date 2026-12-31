"""Separately approved, pinned upgrade of the EXISTING owner/root interface.

Not a service, scheduler, runner engine or request endpoint. Build into a
root-staged immutable transaction with build_upgrade.py; never run a mutable
checkout as root. No SQLite write connection to the live journal, no DB restore,
no claim deletion and no sudo/polkit rule installation.
"""
from contextlib import closing
import hashlib,json,os,re,secrets,shutil,sqlite3,stat,subprocess,sys,time
from pathlib import Path

OLD_HEAD='4e10901681baa67a489bbf62a596630ef5d15786'
# The managed predecessor is bound per immutable transaction manifest to the
# currently installed, root-owned release. Never hardcode a prior commit here.
PR46_PARENT='b09cba2354d47a3ccef95e6186fe16f9e859e84d'
PR48_BASE='dce1cc4d4c2bd8a2f300986329060d7a25ab753b'
INSTALL=Path('/usr/local/lib/jotasks-runner')
STATE=Path('/var/lib/jotasks-runner')
OPT=Path('/opt/jotasks-managed')
HOME=Path('/home/jo-operator')
CFG=HOME/'.config/jotasks-reference'
DATA=HOME/'.local/share/jotasks-reference'
USER_UNITS=('jotasks.service','jotasks-control.service')
ROOT_UNITS=('jotasks-runner.socket','jotasks-runner.service')
PROTECTED_SYSTEM=()
# Permanent protected services remain mandatory for the entire cutover.
PROTECTED_USER=('johome-app.service','joenergy-dashboard.service','joenergy-modbus-capture.service','jopower-recorder.service')
# Only the historically time-limited media task may be truly absent.
PROTECTED_OPTIONAL_USER=('jo-reference-optional.service',)
DROP='92-managed-ci.conf'

def digest(data):return hashlib.sha256(data).hexdigest()
def protected(path,uid=0,stop=Path('/')):
    path=Path(path);stop=Path(stop)
    if not path.is_absolute() or stop not in (path,*path.parents):raise ValueError('PROTECTED_PATH')
    while True:
        s=path.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid!=uid or s.st_mode&0o022:raise ValueError('UNTRUSTED_PARENT')
        if path==stop:return
        path=path.parent

def root_curl_attestation(head):
    """Host-root observation only; never execute curl or authorize a request."""
    if os.getuid()!=0 or os.geteuid()!=0:raise ValueError('CURL_ATTESTATION_ROOT_REQUIRED')
    if not re.fullmatch('[0-9a-f]{40}',head):raise ValueError('CURL_ATTESTATION_HEAD')
    path=Path('/usr/bin/curl')
    protected(path.parent)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022
                or st.st_nlink!=1 or not 1<=st.st_size<=8388608
                or not st.st_mode&0o111):
            raise ValueError('CURL_ATTESTATION_UNTRUSTED')
        raw=f.read(st.st_size+1)
        end=os.fstat(f.fileno())
        if (len(raw)!=st.st_size or end.st_uid!=0 or
                (end.st_dev,end.st_ino,end.st_mode,end.st_size,end.st_ctime_ns)!=
                (st.st_dev,st.st_ino,st.st_mode,st.st_size,st.st_ctime_ns)):
            raise ValueError('CURL_ATTESTATION_CHANGED')
    current=path.lstat()
    if (current.st_dev,current.st_ino,current.st_mode,current.st_uid,current.st_size,current.st_ctime_ns)!=(
            st.st_dev,st.st_ino,st.st_mode,0,st.st_size,st.st_ctime_ns):
        raise ValueError('CURL_ATTESTATION_CHANGED')
    return json.dumps(dict(schema='jotasks-root-curl-attestation-v1',owner_head=head,
        path=str(path),host_uid=0,device=st.st_dev,inode=st.st_ino,
        mode=stat.S_IMODE(st.st_mode),size=st.st_size,ctime_ns=st.st_ctime_ns,sha256=digest(raw)),
        sort_keys=True).encode()

def source_bytes(item):
    if (type(item) is not dict or set(item)!={'source','size','sha256'}
        or type(item['size']) is not int or not 0<=item['size']<=240000000
        or type(item['sha256']) is not str or not re.fullmatch('[0-9a-f]{64}',item['sha256'])
        or type(item['source']) is not str or not Path(item['source']).is_absolute()):raise ValueError('SOURCE_MANIFEST')
    fd=os.open(item['source'],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_size!=item['size']:raise ValueError('SOURCE_METADATA')
        raw=f.read(s.st_size+1)
    if digest(raw)!=item['sha256']:raise ValueError('SOURCE_DIGEST')
    return raw

def private_json(path,uid=0):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=uid or s.st_mode&0o077 or s.st_nlink!=1 or s.st_size>65536:raise ValueError('PRIVATE_AUDIT')
        return json.loads(f.read(65537))

def idle_claims(root,uid=0):
    protected(root,uid,root)
    if list(root.glob('*.tmp')):raise ValueError('UNCERTAIN_CLAIM')
    for p in root.glob('*.json'):
        if not re.fullmatch('[0-9a-f]{32}.json',p.name):raise ValueError('UNKNOWN_CLAIM')
        if private_json(p,uid).get('phase')!='CLEANED':raise ValueError('ACTIVE_OR_UNCONFIRMED_CLAIM')
    native=root/'native-turns'
    if native.exists() or native.is_symlink():
        protected(native,uid,root)
        if native.lstat().st_mode&0o077:raise ValueError('NATIVE_CLAIM_DIRECTORY_NOT_PRIVATE')
        for p in native.iterdir():
            if not re.fullmatch(r'[0-9a-f]{32}\.json',p.name):raise ValueError('UNKNOWN_NATIVE_CLAIM')
            if private_json(p,uid).get('phase') not in ('COMPLETE_CLEANED','FAILED_CLEANED'):
                raise ValueError('ACTIVE_OR_UNCONFIRMED_NATIVE_CLAIM')

def fsync_dir(path):
    fd=os.open(path,os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)

def opt_parent(*,create=False):
    # /opt is optional on jo-operator. Validate its trusted ancestor before allowing
    # absence, and reject existing symlinks/unsafe modes without repairing them.
    protected(OPT.parent.parent)
    try:protected(OPT.parent)
    except FileNotFoundError:
        if not create:return
        OPT.parent.mkdir(mode=0o755)
        OPT.parent.chmod(0o755)
        fsync_dir(OPT.parent.parent)
        protected(OPT.parent)

def atomic(path,raw,uid,mode):
    path=Path(path)
    if path.is_symlink():raise ValueError('SYMLINK_DESTINATION')
    tmp=path.with_name(path.name+'.new')
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw);f.flush();os.fsync(f.fileno());os.fchmod(f.fileno(),mode)
            if os.geteuid()==0:os.fchown(f.fileno(),uid,uid)
        os.replace(tmp,path);fsync_dir(path.parent)
    finally:
        if tmp.exists():tmp.unlink()

def user_mutate(operation,path,other=None,raw=None):
    if os.getuid()!=1000 or os.geteuid()!=1000:raise PermissionError('UID1000_FILES_ONLY')
    path=Path(path)
    if operation=='atomic':atomic(path,raw,1000,0o600)
    elif operation=='unlink':
        if path.is_symlink():raise ValueError('USER_DESTINATION_SYMLINK')
        path.unlink(missing_ok=True);fsync_dir(path.parent)
    elif operation=='rename':
        if path.is_symlink() or Path(other).exists() or Path(other).is_symlink():raise ValueError('USER_RENAME_SCOPE')
        os.rename(path,other);fsync_dir(path.parent)
    else:raise ValueError('USER_FILE_OPERATION')


def backup_sqlite(source,dest):
    # Called only in the UID1000 helper. The source is mode=ro/query_only;
    # writable connections are to NEW backup/scratch files exclusively.
    backup=Path(dest)/'jobs.sqlite3';restored=Path(dest)/'restored.sqlite3'
    if backup.exists() or restored.exists():raise ValueError('BACKUP_ALREADY_EXISTS')
    with closing(sqlite3.connect(Path(source).as_uri()+'?mode=ro',uri=True,timeout=5)) as a,closing(sqlite3.connect(backup)) as b:
        a.execute('PRAGMA query_only=ON');a.backup(b)
    shutil.copyfile(backup,restored)
    result=backup_sqlite_check(dest)
    atomic(Path(dest)/'sqlite.json',json.dumps(result,sort_keys=True).encode(),os.getuid(),0o600)
    return result

def backup_sqlite_check(dest):
    files=[Path(dest)/n for n in ('jobs.sqlite3','restored.sqlite3')]
    hashes=[digest(p.read_bytes()) for p in files]
    if hashes[0]!=hashes[1]:raise ValueError('SQLITE_RESTORE_HASH')
    count=[]
    for path in files:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as c:
            c.execute('PRAGMA query_only=ON')
            if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('SQLITE_RESTORE_INTEGRITY')
            count.append(c.execute('SELECT count(*) FROM jobs').fetchone()[0])
    if count[0]!=count[1]:raise ValueError('SQLITE_RESTORE_COUNT')
    return dict(sha256=hashes[0],jobs=count[0],restore_verified=True)

def command(args,*,user=False,timeout=90):
    def drop():os.setgroups([]);os.setgid(1000);os.setuid(1000)
    env={'PATH':'/usr/bin:/bin','HOME':str(HOME) if user else '/root','LANG':'C.UTF-8',
         'PYTHONDONTWRITEBYTECODE':'1','GIT_OPTIONAL_LOCKS':'0','GIT_TERMINAL_PROMPT':'0',
         'XDG_RUNTIME_DIR':'/run/user/1000','DBUS_SESSION_BUS_ADDRESS':'unix:path=/run/user/1000/bus'}
    result=subprocess.run(args,env=env,preexec_fn=drop if user and os.geteuid()==0 else None,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=timeout)
    if result.returncode or len(result.stdout)>1000000:raise RuntimeError('UPGRADE_COMMAND_FAILED')
    return result.stdout.strip()

def userctl(*args):return command(['/usr/bin/systemctl','--user',*args],user=True)
def rootctl(*args):return command(['/usr/bin/systemctl',*args])
def github(path):return json.loads(command(['/usr/bin/gh','api','--hostname','github.com',path],user=True))
def git(path,*args):return command(['/usr/bin/git','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false','-C',str(path),*args],user=True)
def protected_services():
    fields=('-p','ActiveState','-p','MainPID','-p','ExecMainStartTimestampMonotonic')
    result={u:rootctl('show',u,*fields) for u in PROTECTED_SYSTEM}
    result.update({u:userctl('show',u,*fields) for u in PROTECTED_USER})
    for unit in PROTECTED_OPTIONAL_USER:
        status=userctl('show',unit,*fields,'-p','LoadState')
        values=dict(line.split('=',1) for line in status.splitlines() if '=' in line)
        if values.get('LoadState')=='not-found':
            # Only a fully absent/inactive dated task can be omitted.
            if (values.get('ActiveState')!='inactive' or values.get('MainPID')!='0'
                or values.get('ExecMainStartTimestampMonotonic')!='0'):
                raise ValueError('PROTECTED_SERVICE_UNCERTAIN_ABSENCE')
            continue
        if values.get('LoadState')!='loaded':
            raise ValueError('PROTECTED_SERVICE_UNCERTAIN_LOAD_STATE')
        result[unit]=status
    for value in result.values():
        values=dict(line.split('=',1) for line in value.splitlines() if '=' in line)
        if (values.get('ActiveState')!='active'
            or not (values.get('MainPID','').isdigit() and int(values['MainPID'])>0)
            or not (values.get('ExecMainStartTimestampMonotonic','').isdigit()
                    and int(values['ExecMainStartTimestampMonotonic'])>0)):
            raise ValueError('PROTECTED_SERVICE_NOT_ACTIVE')
    return result



def managed_predecessor(manifest):
    # This identity is NOT permission to install: verify_managed_previous()
    # checks root-owned release metadata, full source digest, alias, profile,
    # config, grants and unit drop-ins against this exact manifest identity.
    prev=manifest.get('previous_owner_head')
    head=manifest.get('head')
    if (manifest.get('upgrade_from_managed') is not True
            or manifest.get('schema')!='jotasks-managed-upgrade-v1'
            or type(prev) is not str or not re.fullmatch('[0-9a-f]{40}',prev)
            or prev==OLD_HEAD or type(head) is not str
            or not re.fullmatch('[0-9a-f]{40}',head) or prev==head):
        raise ValueError('MANAGED_PREVIOUS_POLICY')
    return prev


def managed_target(manifest):
    n=manifest.get('target_pr_number')
    base=manifest.get('target_pr_base_sha')
    if (type(n) is not int or not 1<=n<=999999999
            or type(base) is not str or not re.fullmatch('[0-9a-f]{40}',base)):
        raise ValueError('MANAGED_TARGET_POLICY')
    # Preserve the already-reviewed special stacked PR48/PR46 ancestry.
    if n==48 and base!=PR48_BASE:raise ValueError('MANAGED_PR48_BASE_CHANGED')
    return n,base


def fresh_remote(manifest,*,for_cleanup=False):
    p=manifest['profile'];repo=p['repository']
    if not for_cleanup:
        pr_number=manifest.get('target_pr_number',44)
        if manifest.get('upgrade_from_managed'):
            managed_predecessor(manifest)
            pr_number,base_sha=managed_target(manifest)
            candidate=github(f'repos/jo-reference-owner/JoTasks/pulls/{pr_number}')
            if (candidate['number']!=pr_number or candidate['state']!='open'
                or candidate['draft'] is not True
                or candidate['head']['sha']!=manifest['head']
                or candidate['base']['sha']!=base_sha
                or candidate['head']['repo']['full_name']!='jo-reference-owner/JoTasks'
                or candidate['base']['repo']['full_name']!='jo-reference-owner/JoTasks'):
                raise ValueError('REMOTE_OWNER_HEAD_OR_BASE_CHANGED')
            if pr_number==48:
                # Preserve the reviewed PR48 -> PR46 -> PR44 boundary.
                parent=github('repos/jo-reference-owner/JoTasks/pulls/46')
                if (parent['head']['sha']!=PR48_BASE
                    or parent['base']['sha']!=PR46_PARENT):
                    raise ValueError('REMOTE_OWNER_HEAD_OR_BASE_CHANGED')
        elif pr_number!=44 or github('repos/jo-reference-owner/JoTasks/pulls/44')['head']['sha']!=manifest['head']:
            raise ValueError('REMOTE_OWNER_HEAD_CHANGED')
    identity=github('repos/'+repo)
    if identity['id']!=p['repository_id'] or identity['private'] is not True or identity['archived'] is not False:raise ValueError('REMOTE_PROFILE_IDENTITY')
    if not for_cleanup:
        from urllib.parse import quote
        if github('repos/'+repo+'/git/ref/heads/'+quote(p['base'],safe=''))['object']['sha']!=p['parent_sha']:raise ValueError('FROZEN_BASE_CHANGED')
        import base64
        wf=github('repos/'+repo+'/contents/.github/workflows/smoke.yml?ref='+p['parent_sha'])
        if digest(base64.b64decode(wf['content']))!=p['workflow_sha256']:raise ValueError('WORKFLOW_CHANGED')
    runners=github('repos/'+repo+'/actions/runners?per_page=100')
    if runners.get('total_count')!=0 or runners.get('runners')!=[]:raise ValueError('REMOTE_RUNNERS_NOT_EMPTY')

def verify_previous(manifest):
    protected(INSTALL)
    raw=(INSTALL/'release.json').read_bytes()
    if digest(raw)!=manifest['previous_release_sha256']:raise ValueError('PREVIOUS_RELEASE_CHANGED')
    previous=json.loads(raw)
    if previous['owner_head']!=OLD_HEAD:raise ValueError('PREVIOUS_OWNER_CHANGED')
    for name,item in previous['files'].items():
        if not re.fullmatch('[A-Za-z0-9_.-]+',name):raise ValueError('PREVIOUS_PATH')
        path=INSTALL/name;s=path.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022 or s.st_nlink!=1:raise ValueError('PREVIOUS_METADATA')
        if digest(path.read_bytes())!=item['sha256']:raise ValueError('PREVIOUS_DIGEST')
    code=HOME/'jotasks-runner-interface-20261023/JoTasks'
    if git(code,'rev-parse','HEAD')!=OLD_HEAD or git(code,'status','--porcelain'):raise ValueError('PREVIOUS_OWNER_SOURCE')
    original=HOME/'JoTasks'
    if git(original,'rev-parse','HEAD')!='2c42f831e9140578562ac3c04e97078c0a3a1340' or git(original,'status','--porcelain'):raise ValueError('ORIGINAL_CHECKOUT_CHANGED')
    ahead=git(original,'log','--format=%H %s','@{u}..HEAD')+'\n'
    if digest(ahead.encode())!='17d393911ce99ec522dd865b23cfe00614f50af38e273f7bf6ee234363870e70':raise ValueError('ORIGINAL_AHEAD_CHANGED')

def pending_software():
    script="""import sqlite3,json
from contextlib import closing
with closing(sqlite3.connect('file:/home/jo-operator/.local/share/jotasks-reference/jobs.sqlite3?mode=ro',uri=True,timeout=2)) as c:
 c.execute('PRAGMA query_only=ON')
 running=c.execute("SELECT count(*) FROM jobs WHERE status='running'").fetchone()[0]
 software=c.execute("SELECT count(*) FROM codex_tasks c JOIN jobs j ON j.id=c.job_id WHERE j.status IN ('queued','running','paused') AND c.phase!='DELIVERED'").fetchone()[0]
 software+=c.execute("SELECT count(*) FROM jobs WHERE kind IN ('native_development_batch_v1','native_development_plan_v1','native_project_development_v1') AND status IN ('queued','running')").fetchone()[0]
 print(json.dumps([running,software]))
"""
    counts=json.loads(command(['/usr/bin/python3','-I','-c',script],user=True))
    if counts!=[0,0]:raise ValueError('OWNER_WORK_PENDING')

def health(expected_code):
    import ssl,urllib.request,urllib.error
    for unit in USER_UNITS:
        if userctl('is-active',unit)!='active':raise ValueError('OWNER_SERVICE_INACTIVE')
    if str(expected_code/'jotasks.py') not in userctl('show','jotasks.service','-p','ExecStart'):raise ValueError('OWNER_SOURCE_NOT_ACTIVE')
    for port,path in [(8782,'/api/jobs'),(8780,'/api/jotasks')]:
        for attempt in range(30):
            try:urllib.request.urlopen('https://127.0.0.1:'+str(port)+path,context=ssl._create_unverified_context(),timeout=2)
            except urllib.error.HTTPError as exc:
                if exc.code==401:break
                raise ValueError('AUTH_HEALTH_FAILED:'+str(port)+':'+str(exc.code))
            except OSError:
                if attempt==29:raise ValueError('OWNER_HEALTH_TIMEOUT')
                time.sleep(.25)
            else:raise ValueError('UNAUTHENTICATED_API')

def backup_user(dest,script):
    # Protected helper executable, while destination is a fresh private UID1000
    # directory. Restores are inspected in scratch, never over the originals.
    code='import sys,json;sys.path.insert(0,'+repr(str(Path(script).parent))+');import upgrade;print(json.dumps(upgrade.user_backup('+repr(str(dest))+')))';raw=command(['/usr/bin/python3','-I','-c',code],user=True,timeout=180)
    result=json.loads(raw)
    if result.get('restore_verified') is not True or result.get('sqlite',{}).get('restore_verified') is not True:raise ValueError('USER_BACKUP_UNVERIFIED')
    return result

def user_backup(dest):
    if os.getuid()!=1000:raise ValueError('USER_BACKUP_UID')
    os.umask(0o077);dest=Path(dest)
    if dest.exists():raise ValueError('BACKUP_EXISTS')
    dest.mkdir(mode=0o700)
    sql=backup_sqlite(DATA/'jobs.sqlite3',dest)
    results={}
    for key,source in [('original',HOME/'JoTasks'),('installed',HOME/'jotasks-runner-interface-20261023/JoTasks'),('control',HOME/'jotasks-install-20261023/candidate-control')]:
        bundle=dest/(key+'.bundle');git(source,'bundle','create',str(bundle),'--all','HEAD')
        restore=dest/(key+'-restored')
        command(['/usr/bin/git','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false','clone','--quiet',str(bundle),str(restore)],user=True)
        head=git(source,'rev-parse','HEAD');git(restore,'checkout','--detach',head);git(restore,'fsck','--full')
        if git(source,'rev-parse','HEAD^{tree}')!=git(restore,'rev-parse','HEAD^{tree}'):raise ValueError('GIT_RESTORE_TREE')
        results[key]=dict(head=head,bundle_sha256=digest(bundle.read_bytes()),restore_verified=True)
    return dict(restore_verified=True,sqlite=sql,git=results)

def managed_release_digest(root,uid=0):
    # Pin every byte of the CURRENT installed root-owned JoTasks source,
    # not merely the root-runner manifest. No symlinks or mutable paths.
    protected(root,uid)
    h=hashlib.sha256()
    for path in sorted(root.rglob('*')):
        stat_result=path.lstat()
        rel=str(path.relative_to(root))
        if stat_result.st_uid!=uid or stat_result.st_mode & 0o022:
            raise ValueError('MANAGED_SOURCE_METADATA')
        if stat.S_ISDIR(stat_result.st_mode):kind='d';value=''
        elif stat.S_ISREG(stat_result.st_mode) and stat_result.st_nlink==1:
            kind='f';value=digest(path.read_bytes())
        else:raise ValueError('MANAGED_SOURCE_UNTRUSTED_ENTRY')
        h.update((rel+'\0'+kind+'\0'+str(stat.S_IMODE(stat_result.st_mode))+'\0'+value+'\n').encode())
    return h.hexdigest()


def verify_managed_previous(manifest):
    # Fail closed on the actually installed managed owner. Only root-owned
    # release files + exact manifest fingerprints authorize an upgrade.
    previous_head=managed_predecessor(manifest)
    managed_target(manifest)
    protected(INSTALL)
    old=INSTALL/'release.json'
    raw=old.read_bytes()
    if digest(raw)!=manifest['previous_release_sha256']:raise ValueError('MANAGED_PREVIOUS_DIGEST')
    previous=json.loads(raw)
    if previous.get('owner_head')!=previous_head or set(previous)!=set('owner_head files hardware_action'.split()):
        raise ValueError('MANAGED_PREVIOUS_RELEASE')
    if previous.get('hardware_action')!='NONE':raise ValueError('MANAGED_PREVIOUS_OUTPUT')
    for name,item in previous['files'].items():
        if not re.fullmatch(r'[A-Za-z0-9_.-]+',name):raise ValueError('MANAGED_ROOT_NAME')
        path=INSTALL/name;s=path.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022 or s.st_nlink!=1:
            raise ValueError('MANAGED_ROOT_METADATA')
        if digest(path.read_bytes())!=item['sha256'] or len(path.read_bytes())!=item['size']:
            raise ValueError('MANAGED_ROOT_CHANGED')
    opt_parent()
    protected(OPT)
    releases=OPT/'releases'
    protected(releases)
    owner=releases/previous_head
    protected(owner)
    if not (owner/'jotasks.py').is_file() or not (owner/'control.py').is_file():
        raise ValueError('MANAGED_OWNER_SOURCE')
    if (not re.fullmatch('[0-9a-f]{64}',manifest.get('previous_owner_tree_sha256',''))
        or managed_release_digest(owner)!=manifest['previous_owner_tree_sha256']):
        raise ValueError('MANAGED_OWNER_TREE_CHANGED')
    alias=OPT/'owner'
    a=alias.lstat()
    if not stat.S_ISLNK(a.st_mode) or a.st_uid!=0 or alias.readlink()!=owner:
        raise ValueError('MANAGED_ALIAS_CHANGED')
    for unit,script in zip(USER_UNITS,('jotasks.py','control.py')):
        drop=HOME/'.config/systemd/user'/(unit+'.d')/DROP
        if drop.is_symlink() or not drop.is_file():raise ValueError('MANAGED_DROPIN_MISSING')
        expected=('[Service]\nWorkingDirectory='+str(alias)+
            '\nExecStart=\nExecStart=/usr/bin/python3 -u '+str(alias/script)+
            (' serve --bind 127.0.0.1' if script=='jotasks.py' else '')+'\n').encode()
        if drop.read_bytes()!=expected:raise ValueError('MANAGED_DROPIN_CHANGED')
    config=private_json(CFG/'runner-automatic.json',1000)
    if config!={'schema':'jotasks-runner-automatic-v2','approved':True}:
        raise ValueError('MANAGED_CONFIG_CHANGED')
    validate_managed_grants(private_json(CFG/'ci-approvals.json',1000))
    return owner


def validate_managed_grants(grants,now=None):
    # No unexpired/unknown/duplicate bearer may be carried into a rehearsal.
    # All existing bytes are retained for evidence; this function never writes.
    if type(grants) is not dict or set(grants)!=set(('schema','approvals')) or grants.get('schema')!='jotasks-ci-approvals-v1' or type(grants.get('approvals')) is not list:
        raise ValueError('MANAGED_APPROVALS_CHANGED')
    now=int(time.time()) if now is None else now
    seen=set()
    for row in grants['approvals']:
        if (type(row) is not dict or set(row)!=set(('grant_id','profile_sha256','expires'))
            or type(row.get('grant_id')) is not str or not re.fullmatch('[0-9a-f]{32}',row['grant_id'])
            or type(row.get('profile_sha256')) is not str or not re.fullmatch('[0-9a-f]{64}',row['profile_sha256'])
            or type(row.get('expires')) is not int or row['grant_id'] in seen):
            raise ValueError('MANAGED_GRANT_METADATA')
        seen.add(row['grant_id'])
        if row['expires']>now:raise ValueError('MANAGED_ACTIVE_GRANT_BLOCKS_REHEARSAL')
    return True


def health_managed(expected,*,development=False):
    # No JoHome dependency: this must remain safe once JoHome deletes its
    # legacy developer gateway in the later independently approved cutover.
    import ssl,urllib.request,urllib.error
    for unit in USER_UNITS:
        if userctl('is-active',unit)!='active':raise ValueError('MANAGED_OWNER_SERVICE_INACTIVE')
    active=userctl('show','jotasks.service','-p','ExecStart')
    if str(OPT/'owner'/'jotasks.py') not in active:raise ValueError('MANAGED_OWNER_EXEC_CHANGED')
    for path in (('/api/jobs','/development') if development else ('/api/jobs',)):
        for attempt in range(30):
            try:
                urllib.request.urlopen('https://127.0.0.1:8782'+path,
                    context=ssl._create_unverified_context(),timeout=2)
            except urllib.error.HTTPError as exc:
                if exc.code==401:break
                raise ValueError('MANAGED_AUTH_HEALTH_FAILED:'+path+':'+str(exc.code))
            except OSError:
                if attempt==29:raise ValueError('MANAGED_AUTH_HEALTH_TIMEOUT:'+path)
                time.sleep(.25)
            else:raise ValueError('MANAGED_API_UNAUTHENTICATED:'+path)


class Transaction:
    def __init__(self,manifest,stage):
        self.m=manifest;self.stage=Path(stage);self.record=self.stage/'state.json'
        self.owner=OPT/'releases'/manifest['head'];self.alias=OPT/'owner'
        self.previous=self.stage/'previous-root';self.files={}
        self.snapshots={}
    def user_fs(self,operation,path,other=None,raw=None):
        # Never write/chown/rename through UID1000-controlled parents as root.
        # Protected helper code executes with permanently dropped credentials.
        if os.geteuid()!=0:return user_mutate(operation,path,other,raw)
        import inspect
        code='import os\nfrom pathlib import Path\n'+'\n'.join(inspect.getsource(f) for f in (fsync_dir,atomic,user_mutate))+'\nuser_mutate('+repr(operation)+','+repr(str(path))+','+repr(str(other) if other is not None else None)+','+repr(raw)+')'
        command(['/usr/bin/python3','-I','-c',code],user=True)

    def save(self,phase,**kw):
        atomic(self.record,json.dumps(dict(phase=phase,head=self.m['head'],hardware_action='NONE',**kw),sort_keys=True).encode(),0,0o600)
    def verify_payload(self):
        if not re.fullmatch('[0-9a-f]{40}',self.m['head']):raise ValueError('HEAD')
        self.files={name:source_bytes(item) for name,item in self.m['files'].items()}
        for name in self.files:
            path=Path(name)
            if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0] not in ('owner','root','fixture.bundle'):raise ValueError('PAYLOAD_PATH')
        if 'fixture.bundle' not in self.files:raise ValueError('FROZEN_FIXTURE_MISSING')
        if 'root/curl-transport.json' in self.files:raise ValueError('CURL_ATTESTATION_RESERVED')
        return self.files
    def idle(self,*,cleanup=False):
        idle_claims(STATE)
        if list(Path('/run/jotasks-runner').glob('session*')):raise ValueError('RUNTIME_NOT_EMPTY')
        if list(Path('/run/jotasks-runner').glob('native-*')):raise ValueError('NATIVE_RUNTIME_NOT_EMPTY')
        fresh_remote(self.m,for_cleanup=cleanup)
    def snapshot(self):
        for name,path in [('config',CFG/'runner-automatic.json'),*[(u,HOME/'.config/systemd/user'/(u+'.d')/DROP) for u in USER_UNITS]]:
            if name!='config' and (path.exists() or path.is_symlink()):raise ValueError('UPGRADE_DROPIN_ALREADY_EXISTS')
            if name=='config':
                value=private_json(path,1000)
                if value!={'schema':'jotasks-runner-automatic-v1','approved':True,'repository':'jo-reference-owner/jotasks-reference-smoke','parent_sha':'d71e825f868e7e878ef3b00307ede5cd6ce2baaf'}:raise ValueError('OWNER_CONFIG_CHANGED')
                self.snapshots[name]=json.dumps(value,sort_keys=True).encode()
        if (CFG/'ci-approvals.json').exists() or (CFG/'ci-approvals.json').is_symlink():raise ValueError('EXISTING_APPROVALS_NOT_OVERWRITTEN')
        atomic(self.stage/'previous-config',self.snapshots['config'],0,0o600)
        shutil.copytree(INSTALL,self.previous,symlinks=True)
        for p in self.previous.rglob('*'):
            if p.is_symlink():raise ValueError('PREVIOUS_ROOT_SYMLINK')
        manifest={}
        for p in self.previous.rglob('*'):
            if p.is_file():
                fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
                try:os.fsync(fd)
                finally:os.close(fd)
                manifest[str(p.relative_to(self.previous))]=digest(p.read_bytes())
        manifest['@config']=digest((self.stage/'previous-config').read_bytes())
        atomic(self.stage/'root-backup.json',json.dumps(manifest,sort_keys=True).encode(),0,0o600)
        fsync_dir(self.previous);fsync_dir(self.stage)
    def verify_backup(self):
        manifest=private_json(self.stage/'root-backup.json',os.geteuid())
        actual={str(p.relative_to(self.previous)):digest(p.read_bytes()) for p in self.previous.rglob('*') if p.is_file() and not p.is_symlink()}
        actual['@config']=digest((self.stage/'previous-config').read_bytes())
        if actual!=manifest:raise ValueError('ROOT_BACKUP_CHANGED')
    def layout(self,*,create=False):
        opt_parent(create=create)
        if not OPT.exists() and not OPT.is_symlink():
            if not create:return
            OPT.mkdir(mode=0o755);OPT.chmod(0o755);fsync_dir(OPT.parent)
        protected(OPT)
        # An inactive retained release is an audit, never executable input.
        # Active/dangling aliases, unknown entries and unsafe parents block.
        if any(p.name!='releases' for p in OPT.iterdir()):raise ValueError('RETAINED_LAYOUT_UNKNOWN')
        releases=OPT/'releases'
        if not releases.exists() and not releases.is_symlink():
            if not create:return
            releases.mkdir(mode=0o755);releases.chmod(0o755);fsync_dir(OPT)
        protected(releases)
        for path in releases.iterdir():
            if not re.fullmatch('[0-9a-f]{40}',path.name):raise ValueError('RETAINED_RELEASE_UNKNOWN')
            protected(path)
        if self.owner.exists() or self.owner.is_symlink():raise ValueError('OWNER_RELEASE_ALREADY_EXISTS')
    def source_ready(self):
        target=DATA/'software-acceptance/managed-source'
        if target.is_symlink():raise ValueError('MANAGED_SOURCE_SYMLINK')
        if not target.exists():return False
        st=target.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=1000 or st.st_mode&0o077:raise ValueError('MANAGED_SOURCE_METADATA')
        if (git(target,'rev-parse','HEAD')!=self.m['profile']['parent_sha']
            or git(target,'status','--porcelain')):raise ValueError('MANAGED_SOURCE_CHANGED')
        archive=target.with_name('managed-source-retained-'+self.m['head'])
        if archive.exists() or archive.is_symlink():raise ValueError('MANAGED_SOURCE_ARCHIVE_EXISTS')
        return True
    def prepare(self):
        self.layout(create=True)
        self.owner.mkdir(mode=0o755);self.owner.chmod(0o755)
        for name,raw in self.files.items():
            if not name.startswith('owner/'):continue
            path=self.owner/name[6:];path.parent.mkdir(parents=True,exist_ok=True)
            for parent in path.parents:
                if parent==self.owner.parent:break
                parent.chmod(0o755)
            atomic(path,raw,0,0o644)
        # No .git, credentials, venv or runtime state is installed with owner.
        bundle=self.stage/'fixture.bundle';atomic(bundle,self.files['fixture.bundle'],0,0o644)
        # UID1000 cannot traverse stage0700. Copy exact public Git fixture into
        # a fresh user-owned private directory, then clone without network.
        target=DATA/'software-acceptance/managed-source'
        if self.source_ready():
            self.user_fs('rename',target,target.with_name('managed-source-retained-'+self.m['head']))
        public=HOME/('jotasks-managed-fixture-'+self.m['head']+'.bundle')
        if public.exists() or public.is_symlink():raise ValueError('FIXTURE_COPY_EXISTS')
        self.user_fs('atomic',public,raw=self.files['fixture.bundle'])
        try:
            command(['/usr/bin/git','-c','core.hooksPath=/dev/null','clone','--quiet','--no-hardlinks','--no-checkout',str(public),str(target)],user=True)
            git(target,'checkout','--detach',self.m['profile']['parent_sha'])
            if git(target,'rev-parse','HEAD')!=self.m['profile']['parent_sha']:raise ValueError('FROZEN_SOURCE_HEAD')
        finally:self.user_fs('unlink',public)
    def root_candidate(self,cycle):
        path=INSTALL.with_name('jotasks-runner.next-'+self.m['head']+'-'+str(cycle))
        path.mkdir(mode=0o755);path.chmod(0o755)
        entries={}
        for name,raw in self.files.items():
            if not name.startswith('root/'):continue
            key=name[5:]
            if '/' in key:raise ValueError('ROOT_PAYLOAD_PATH')
            atomic(path/key,raw,0,0o555 if key=='tar-compat' else 0o644)
            entries[key]=dict(source=str(path/key),sha256=digest(raw),size=len(raw))
        for key in ('runner.tar.gz','tar-compat','jotasks-runner.service','jotasks-runner.socket'):
            raw=(self.previous/key).read_bytes()
            if key not in entries:
                atomic(path/key,raw,0,0o555 if key=='tar-compat' else 0o644)
                entries[key]=dict(source=str(path/key),sha256=digest(raw),size=len(raw))
        if self.m.get('upgrade_from_managed') is True:
            # Generated by the existing root transaction, never supplied by
            # the user payload. Included in the same manifest and rollback.
            key='curl-transport.json'
            if key in entries:raise ValueError('CURL_ATTESTATION_RESERVED')
            raw=root_curl_attestation(self.m['head'])
            if raw!=self.curl_attestation:raise ValueError('CURL_ATTESTATION_DRIFT')
            atomic(path/key,raw,0,0o644)
            entries[key]=dict(source=str(path/key),sha256=digest(raw),size=len(raw))
        atomic(path/'release.json',json.dumps(dict(owner_head=self.m['head'],files=entries,hardware_action='NONE'),sort_keys=True).encode(),0,0o644)
        retired=self.stage/('retired-root-'+str(cycle));os.rename(INSTALL,retired);os.rename(path,INSTALL);fsync_dir(INSTALL.parent)
    def activate(self,cycle,approvals):
        self.root_candidate(cycle)
        if self.alias.exists() or self.alias.is_symlink():raise ValueError('OWNER_ALIAS_ALREADY_EXISTS')
        self.alias.symlink_to(self.owner);fsync_dir(OPT)
        self.user_fs('atomic',CFG/'runner-automatic.json',raw=b'{"schema":"jotasks-runner-automatic-v2","approved":true}')
        self.user_fs('atomic',CFG/'ci-approvals.json',raw=json.dumps(dict(schema='jotasks-ci-approvals-v1',approvals=approvals)).encode())
        for unit,script in zip(USER_UNITS,('jotasks.py','control.py')):
            raw=('[Service]\nWorkingDirectory='+str(self.alias)+'\nExecStart=\nExecStart=/usr/bin/python3 -u '+str(self.alias/script)+(' serve --bind 127.0.0.1' if script=='jotasks.py' else '')+'\n').encode()
            self.user_fs('atomic',HOME/'.config/systemd/user'/(unit+'.d')/DROP,raw=raw)
        rootctl('start',*ROOT_UNITS);userctl('daemon-reload');userctl('start',*USER_UNITS)
        health(self.alias)
    def stop(self,*,recovery=False):
        userctl('stop',*USER_UNITS)
        try:rootctl('stop',*ROOT_UNITS)
        except RuntimeError:
            # A process death can leave INSTALL between atomic directory moves,
            # so ExecStopPost may have no daemon path. Never assume stopped:
            # verify PID/state AND independent remote/local cleanup below.
            if not recovery:raise
        for ctl,units in ((userctl,USER_UNITS),(rootctl,ROOT_UNITS)):
            for unit in units:
                fields=dict(line.split('=',1) for line in ctl('show',unit,'-p','MainPID','-p','ActiveState').splitlines())
                # Socket units have no MainPID property; PID1 owned their FD.
                pid_ok=fields.get('MainPID')=='0' if unit.endswith('.service') else fields.get('MainPID') in (None,'0')
                if not pid_ok or fields.get('ActiveState') not in ('inactive','failed'):raise ValueError('STOP_UNCONFIRMED')
        # ExecStopPost uses installed code when available. Positive independent
        # claim/runtime/remote reconciliation also covers an absent INSTALL.
        self.idle(cleanup=True)
    def restore(self,cycle,*,recovery=False):
        self.stop(recovery=recovery)
        # KEEP jobs.sqlite3 and every root/task/grant tombstone. Restoring an
        # old DB would erase admissions made since the backup and is forbidden.
        self.verify_backup()
        archive=self.stage/('stopped-candidate-'+str(cycle))
        if INSTALL.exists():os.rename(INSTALL,archive)
        shutil.copytree(self.previous,INSTALL,symlinks=False);fsync_dir(INSTALL.parent)
        self.user_fs('atomic',CFG/'runner-automatic.json',raw=(self.stage/'previous-config').read_bytes())
        grants=CFG/'ci-approvals.json'
        if grants.exists():
            # Archive, never reset a grant. Restoration is only after positive
            # remote/local cleanup; old owner cannot admit managed grants.
            self.user_fs('rename',grants,CFG/('ci-approvals-retired-'+self.m['head']+'-'+str(cycle)+'.json'))
        for unit in USER_UNITS:
            path=HOME/'.config/systemd/user'/(unit+'.d')/DROP
            if path.is_symlink():raise ValueError('ROLLBACK_DROPIN_CHANGED')
            self.user_fs('unlink',path)
        if self.alias.is_symlink() and self.alias.readlink()==self.owner:self.alias.unlink()
        elif self.alias.exists():raise ValueError('ROLLBACK_ALIAS_CHANGED')
        rootctl('start',*ROOT_UNITS);userctl('daemon-reload');userctl('start',*USER_UNITS)
        health(HOME/'jotasks-runner-interface-20261023/JoTasks')
    def recover(self):
        state=private_json(self.record,os.geteuid())
        if state.get('head')!=self.m['head']:raise ValueError('RECOVERY_HEAD')
        allowed={'PREPARED','BACKUP_RESTORED_TO_SCRATCH','REHEARSAL_ACTIVE','ROLLBACK_REHEARSED',
                 'INSTALLED_TWO_FRESH_APPROVALS','FAILED_RESTORED_WITH_AUDIT_RETAINED',
                 'FAILED_CLEANUP_UNCONFIRMED_CODE_RETAINED'}
        if state['phase']=='ROLLED_BACK_AUDITS_RETAINED':
            self.idle(cleanup=True);health(HOME/'jotasks-runner-interface-20261023/JoTasks');return
        if state['phase'] not in allowed:raise ValueError('UNKNOWN_RECOVERY_PHASE')
        self.verify_backup()
        # New cycle name avoids overwriting any earlier partial recovery audit.
        # This path never prepares/activates a runner or creates fresh grants.
        self.restore('recovery-'+str(time.time_ns()),recovery=True)
        self.save('ROLLED_BACK_AUDITS_RETAINED',recovered_phase=state['phase'])

    def install(self):
        if self.record.exists():raise ValueError('UPGRADE_ALREADY_CLAIMED')
        self.layout()
        self.verify_payload();verify_previous(self.m);self.idle();pending_software();before=protected_services()
        self.source_ready();health(HOME/'jotasks-runner-interface-20261023/JoTasks')
        self.snapshot()
        self.save('PREPARED',protected_services=before)
        try:
            self.stop();self.idle();pending_software()
            self.prepare()
            backup=backup_user(HOME/('jotasks-managed-backup-'+self.m['head']),self.owner/'ops/runner/upgrade.py')
            self.save('BACKUP_RESTORED_TO_SCRATCH',backup=backup,protected_services=before)
            # Real service switch/rollback rehearsal WITH ZERO approvals. No
            # request can acquire a managed runner during this health check.
            self.activate(1,[]);self.save('REHEARSAL_ACTIVE');self.restore(1)
            verify_previous(self.m);self.save('ROLLBACK_REHEARSED')
            self.stop()
            grants=[dict(grant_id=secrets.token_hex(16),profile_sha256=self.m['profile_sha256'],expires=int(time.time())+7200) for _ in range(2)]
            self.activate(2,grants)
            if protected_services()!=before:raise ValueError('PROTECTED_SERVICES_CHANGED')
            self.save('INSTALLED_TWO_FRESH_APPROVALS',rollback_rehearsed=True,protected_services=before)
            print(json.dumps(dict(phase='INSTALLED_TWO_FRESH_APPROVALS',head=self.m['head'],rollback_rehearsed=True,hardware_action='NONE')))
        except BaseException:
            try:
                if self.previous.exists() and self.owner.exists():self.restore('failure')
                elif not (OPT/'owner').exists():
                    # Before activation only the existing services were stopped.
                    userctl('start',*USER_UNITS);rootctl('start',*ROOT_UNITS)
                self.save('FAILED_RESTORED_WITH_AUDIT_RETAINED')
            except BaseException:self.save('FAILED_CLEANUP_UNCONFIRMED_CODE_RETAINED')
            raise

# Independently installed, immutable official native runtime. This is
# a layout observation, not an installer grant or a provider authorization.
CODEX_LAYOUT_VERSION = 'rust-v0.177.3'
CODEX_LAYOUT_BINARY = 'codex-x86_64-unknown-linux-musl'
CODEX_LAYOUT_GID = 0
CODEX_LAYOUT_SIZE = 300445368
CODEX_LAYOUT_SHA = '09896056e5ecc23fa753f5bc300cdde6bf0226f5d09aa2fe9f3e7271bfc72d5e'

def review_codex_layout(root, uid):
    """Check exact, optional managed runtime tree without executing it."""
    root=Path(root)
    try:root.lstat()
    except FileNotFoundError:return
    version=root/'releases'/CODEX_LAYOUT_VERSION
    for parent,child in ((root,'releases'),(root/'releases',CODEX_LAYOUT_VERSION),
                         (version,CODEX_LAYOUT_BINARY)):
        protected(parent,uid)
        if {p.name for p in parent.iterdir()}!={child}:
            raise ValueError('MANAGED_CODEX_LAYOUT_UNKNOWN')
    path=version/CODEX_LAYOUT_BINARY
    def identity(st):
        return (st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,
                st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=uid
                or st.st_gid!=CODEX_LAYOUT_GID or stat.S_IMODE(st.st_mode)!=0o555
                or st.st_nlink!=1 or st.st_size!=CODEX_LAYOUT_SIZE):
            raise ValueError('MANAGED_CODEX_METADATA')
        h=hashlib.sha256()
        remaining=CODEX_LAYOUT_SIZE
        while remaining:
            block=f.read(min(1048576,remaining))
            if not block:raise ValueError('MANAGED_CODEX_TRUNCATED')
            h.update(block);remaining-=len(block)
        if (f.read(1) or h.hexdigest()!=CODEX_LAYOUT_SHA
                or identity(st)!=identity(os.fstat(f.fileno()))
                or identity(st)!=identity(path.lstat())):
            raise ValueError('MANAGED_CODEX_CHANGED')
    # Recheck directory custody and exact membership after reading.
    for parent,child in ((root,'releases'),(root/'releases',CODEX_LAYOUT_VERSION),
                         (version,CODEX_LAYOUT_BINARY)):
        protected(parent,uid)
        if {p.name for p in parent.iterdir()}!={child}:
            raise ValueError('MANAGED_CODEX_LAYOUT_UNKNOWN')


class ManagedTransaction(Transaction):
    """Managed v2 -> managed v2, reusing the existing single-owner root transaction.

    The old owner is already root-selected by an alias. Neither grants nor
    DB/claim journals are ever rewritten. No new grant is issued.
    """
    def __init__(self,manifest,stage):
        super().__init__(manifest,stage)
        self.old_owner=OPT/'releases'/managed_predecessor(manifest)
        self.curl_attestation=None

    def layout_managed(self):
        opt_parent()
        protected(OPT,os.geteuid())
        releases=OPT/'releases'
        protected(releases,os.geteuid())
        if any(p.name not in ('owner','releases','codex') for p in OPT.iterdir()):
            raise ValueError('MANAGED_LAYOUT_UNKNOWN')
        review_codex_layout(OPT/'codex',os.geteuid())
        for path in releases.iterdir():
            if not re.fullmatch('[0-9a-f]{40}',path.name):raise ValueError('MANAGED_RELEASE_UNKNOWN')
            protected(path,os.geteuid())
        if self.owner.exists() or self.owner.is_symlink():raise ValueError('MANAGED_TARGET_EXISTS')
        if not self.alias.is_symlink() or self.alias.readlink()!=self.old_owner:
            raise ValueError('MANAGED_OLD_ALIAS_CHANGED')
        if self.alias.lstat().st_uid!=os.geteuid():raise ValueError('MANAGED_OLD_ALIAS_OWNER')

    def snapshot_managed(self):
        if self.previous.exists() or self.record.exists():raise ValueError('MANAGED_AUDIT_EXISTS')
        self.snapshots={}
        names=[
            ('config',CFG/'runner-automatic.json'),
            ('approvals',CFG/'ci-approvals.json'),
        ]+[(unit,HOME/'.config/systemd/user'/(unit+'.d')/DROP) for unit in USER_UNITS]
        for name,path in names:
            if path.is_symlink() or not path.is_file():raise ValueError('MANAGED_STATE_MISSING:'+name)
            if name in ('config','approvals'):private_json(path,1000)
            self.snapshots[name]=path.read_bytes()
            atomic(self.stage/('previous-'+name),self.snapshots[name],os.geteuid(),0o600)
        shutil.copytree(INSTALL,self.previous,symlinks=True)
        rootfiles={}
        for path in self.previous.rglob('*'):
            if path.is_symlink():raise ValueError('MANAGED_ROOT_BACKUP_SYMLINK')
            if path.is_file():
                rootfiles[str(path.relative_to(self.previous))]=digest(path.read_bytes())
        for name,value in self.snapshots.items():rootfiles['@'+name]=digest(value)
        atomic(self.stage/'root-backup.json',json.dumps(rootfiles,sort_keys=True).encode(),
               os.geteuid(),0o600)
        fsync_dir(self.previous);fsync_dir(self.stage)

    def verify_backup(self):
        expected=private_json(self.stage/'root-backup.json',os.geteuid())
        actual={}
        for path in self.previous.rglob('*'):
            if path.is_symlink():raise ValueError('MANAGED_BACKUP_SYMLINK')
            if path.is_file():actual[str(path.relative_to(self.previous))]=digest(path.read_bytes())
        for name in ('config','approvals',*USER_UNITS):
            path=self.stage/('previous-'+name)
            actual['@'+name]=digest(path.read_bytes())
        if actual!=expected:raise ValueError('MANAGED_BACKUP_CHANGED')
        return True

    def prepare_owner(self):
        self.layout_managed()
        self.owner.mkdir(mode=0o755)
        self.owner.chmod(0o755)
        for name,raw in self.files.items():
            if not name.startswith('owner/'):continue
            relative=Path(name[6:])
            if not relative.parts or any(p in ('','..','.') for p in relative.parts):
                raise ValueError('MANAGED_OWNER_RELATIVE_PATH')
            path=self.owner/relative
            path.parent.mkdir(parents=True,exist_ok=True)
            for folder in (path.parent,*path.parents):
                if folder==self.owner.parent:break
                if folder.is_dir():folder.chmod(0o755)
            atomic(path,raw,os.geteuid(),0o644)
        # Existing managed-source and fixture profile remain intact. This
        # cannot overwrite/rearm grants or reset an existing git source.

    def swap_alias(self,expected,target):
        if not self.alias.is_symlink() or self.alias.readlink()!=expected:
            raise ValueError('MANAGED_ALIAS_COMPARE_AND_SWAP')
        if self.alias.lstat().st_uid!=os.geteuid():raise ValueError('MANAGED_ALIAS_OWNER')
        tmp=self.alias.with_name('owner.next-'+self.m['head'])
        if tmp.exists() or tmp.is_symlink():raise ValueError('MANAGED_ALIAS_TEMP_EXISTS')
        tmp.symlink_to(target)
        try:os.replace(tmp,self.alias);fsync_dir(OPT)
        finally:
            if tmp.is_symlink():tmp.unlink()

    def activate_managed(self,cycle):
        self.root_candidate(cycle)
        self.swap_alias(self.old_owner,self.owner)
        rootctl('start',*ROOT_UNITS)
        userctl('daemon-reload')
        userctl('start',*USER_UNITS)
        health_managed(self.alias,development=True)

    def restore_managed(self,cycle,*,recovery=False):
        self.stop(recovery=recovery)
        self.verify_backup()
        # Never reset/restore approval files, consumed grant state or live jobs.
        # V2 config and existing unit drop-ins must remain byte-for-byte same.
        for name,path in [
                ('config',CFG/'runner-automatic.json'),
                *[(unit,HOME/'.config/systemd/user'/(unit+'.d')/DROP) for unit in USER_UNITS]]:
            if path.is_symlink() or path.read_bytes()!=(self.stage/('previous-'+name)).read_bytes():
                raise ValueError('MANAGED_CONFIG_OR_DROPIN_DRIFT')
        # A crash between creating the pending alias and atomic replace leaves
        # only this known root-owned temporary symlink. Preserve unknown data.
        temporary=self.alias.with_name('owner.next-'+self.m['head'])
        if temporary.is_symlink():
            if temporary.lstat().st_uid!=os.geteuid() or temporary.readlink()!=self.owner:
                raise ValueError('MANAGED_ALIAS_TEMP_CHANGED')
            temporary.unlink();fsync_dir(OPT)
        elif temporary.exists():raise ValueError('MANAGED_ALIAS_TEMP_FOREIGN')
        protected(self.old_owner,os.geteuid())
        if not self.alias.is_symlink():raise ValueError('MANAGED_ALIAS_MISSING_ON_ROLLBACK')
        target=self.alias.readlink()
        if target==self.owner:self.swap_alias(self.owner,self.old_owner)
        elif target!=self.old_owner:raise ValueError('MANAGED_ALIAS_FOREIGN_ON_ROLLBACK')
        retired=self.stage/('retired-current-root-'+str(cycle))
        if INSTALL.exists():
            if retired.exists():raise ValueError('MANAGED_RETIRE_COLLISION')
            os.rename(INSTALL,retired)
        shutil.copytree(self.previous,INSTALL,symlinks=False);fsync_dir(INSTALL.parent)
        rootctl('start',*ROOT_UNITS)
        userctl('daemon-reload');userctl('start',*USER_UNITS)
        health_managed(self.alias,development=False)

    def install(self):
        if self.record.exists():raise ValueError('MANAGED_UPGRADE_ALREADY_CLAIMED')
        self.verify_payload()
        verify_managed_previous(self.m)
        self.layout_managed()
        self.curl_attestation=root_curl_attestation(self.m['head'])
        if self.files.get('root/profiles.json')!= (INSTALL/'profiles.json').read_bytes():
            raise ValueError('MANAGED_PROFILE_MUTATION')
        self.idle();pending_software()
        before=protected_services()
        health_managed(self.alias,development=False)
        self.snapshot_managed()
        self.save('PREPARED',protected_services=before)
        try:
            self.stop();self.idle();pending_software()
            self.prepare_owner()
            backup=backup_user(HOME/('jotasks-managed-backup-'+self.m['head']),
                               self.owner/'ops/runner/upgrade.py')
            self.save('BACKUP_RESTORED_TO_SCRATCH',backup=backup)
            # Root + owner rehearsal with ZERO NEW grants and an exact rollback.
            self.activate_managed(1);self.save('REHEARSAL_ACTIVE')
            self.restore_managed(1);self.save('ROLLBACK_REHEARSED')
            verify_managed_previous(self.m)
            self.stop()
            self.activate_managed(2)
            if protected_services()!=before:raise ValueError('PROTECTED_SERVICES_CHANGED')
            self.save('INSTALLED_NO_NEW_APPROVALS',rollback_rehearsed=True,
                      protected_services=before)
            print(json.dumps(dict(phase='INSTALLED_NO_NEW_APPROVALS',
                head=self.m['head'],new_grants=0,hardware_action='NONE')))
        except BaseException:
            try:
                if self.previous.exists():
                    self.restore_managed('failure',recovery=True)
                self.save('FAILED_RESTORED_WITH_AUDIT_RETAINED')
            except BaseException:
                self.save('FAILED_CLEANUP_UNCONFIRMED_CODE_RETAINED')
            raise

    def recover(self):
        state=private_json(self.record,os.geteuid())
        if state.get('head')!=self.m['head']:raise ValueError('MANAGED_RECOVERY_HEAD')
        if state.get('phase')=='ROLLED_BACK_AUDITS_RETAINED':
            self.idle(cleanup=True);health_managed(self.alias,development=False);return
        if state.get('phase') not in (
            'PREPARED','BACKUP_RESTORED_TO_SCRATCH','REHEARSAL_ACTIVE',
            'ROLLBACK_REHEARSED','INSTALLED_NO_NEW_APPROVALS',
            'FAILED_RESTORED_WITH_AUDIT_RETAINED',
            'FAILED_CLEANUP_UNCONFIRMED_CODE_RETAINED'):
            raise ValueError('MANAGED_RECOVERY_PHASE')
        self.verify_backup()
        self.restore_managed('recovery-'+str(time.time_ns()),recovery=True)
        self.save('ROLLED_BACK_AUDITS_RETAINED',recovered_phase=state['phase'])


def main(manifest):
    os.umask(0o077)
    if len(sys.argv)==3 and sys.argv[1]=='--user-backup':
        print(json.dumps(user_backup(sys.argv[2])));return
    if sys.argv[1:] not in (['--check'],['--install'],['--rollback']):raise ValueError('FIXED_OPERATION_REQUIRED')
    stage=STATE/'upgrades'/manifest['head']
    managed=manifest.get('upgrade_from_managed') is True
    transaction_type=ManagedTransaction if managed else Transaction
    if sys.argv[1:]==['--check']:
        transaction_type(manifest,stage).verify_payload()
        print('SOURCE_CHECK_OK_NO_INSTALL_NO_RUNNER');return
    if os.geteuid()!=0 or os.environ.get('SUDO_UID')!='1000':raise PermissionError('LOCAL_ADMIN_REQUIRED')
    protected(stage)
    if Path(__file__).resolve()!=stage/'transaction.py':raise ValueError('ROOT_STAGED_TRANSACTION_REQUIRED')
    transaction=transaction_type(manifest,stage)
    if sys.argv[1:]==['--rollback']:
        transaction.recover();print('ROLLBACK_COMPLETE_NO_DATABASE_RESTORE_NO_NEW_GRANTS')
    else:transaction.install()
