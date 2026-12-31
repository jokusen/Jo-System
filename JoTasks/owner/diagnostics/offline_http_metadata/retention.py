"""Isolated retention candidate: no scheduler, provider, or production entrypoint."""
import fcntl, hashlib, json, os, re, stat
from datetime import datetime, timezone, timedelta
from uuid import UUID

DAYS=30
LIMIT=1000
MAX_BYTES=2048
NAME=re.compile(r'(claim|job)-([1-9][0-9]{0,18})\.json\Z')
CLAIM_KEYS={'schema','job_id','client_request_id','observed_at'}
JOB_KEYS={'schema','job_id','client_request_id','timestamp_utc','endpoint','model',
          'response_block_binding','http_status','curl_content_type_state','curl_content_type',
          'header_content_type_state','header_content_type','request_id_state','x_request_id'}
TERMINAL={('done','PROBE_VERIFIED'),('failed','FAILED'),('failed','BLOCKED')}
def utc(s):
    if not isinstance(s,str) or len(s)>40: raise ValueError('timestamp')
    t=datetime.fromisoformat(s.replace('Z','+00:00'))
    if t.utcoffset()!=timedelta(0): raise ValueError('timestamp')
    return t
def unique(pairs):
    out={}
    for k,v in pairs:
        if k in out: raise ValueError('duplicate key')
        out[k]=v
    return out
def identity(s):
    return (s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
def artifact(fd,name,kind,j):
    s=os.stat(name,dir_fd=fd,follow_symlinks=False)
    if not (stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode)==0o600 and
            s.st_uid==os.geteuid() and s.st_nlink==1 and 0<s.st_size<=MAX_BYTES):
        raise ValueError('not private regular artifact')
    f=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
    try:
        if identity(os.fstat(f))!=identity(s): raise ValueError('changed')
        raw=os.read(f,MAX_BYTES+1)
        if len(raw)!=s.st_size or identity(os.fstat(f))!=identity(s): raise ValueError('changed')
    finally: os.close(f)
    d=json.loads(raw,object_pairs_hook=unique)
    if type(d)!=dict or type(d.get('job_id'))!=int or d['job_id']!=j:
        raise ValueError('job binding')
    if kind=='claim':
        if set(d)!=CLAIM_KEYS or d['schema']!='jotasks-http-diagnostic-claim-v1': raise ValueError('schema')
        t=utc(d['observed_at'])
    else:
        if set(d)!=JOB_KEYS or d['schema']!='jotasks-private-http-diagnostic-v1': raise ValueError('schema')
        if d['endpoint']!='https://api.openai.com/v1/responses' or d['model']!='gpt-6.2-sol': raise ValueError('profile')
        if d['response_block_binding'] not in {'MATCHED','UNAVAILABLE','INVALID','AMBIGUOUS','INCOMPLETE','STATUS_UNBOUND'}: raise ValueError('binding')
        if d['http_status'] is not None and (type(d['http_status'])!=int or not 100<=d['http_status']<=599): raise ValueError('status')
        states={'PRESENT','MISSING','DUPLICATE','INVALID','EMPTY','UNVERIFIED'}
        mimes={'text/event-stream','application/json','application/problem+json','text/plain','text/html','application/octet-stream'}
        allowed=mimes|{m+'; '+p for m in mimes for p in ('charset=utf-8','PARAMETERS_OMITTED')}|{'OTHER'}
        for key in ('curl_content_type','header_content_type'):
            if d[key+'_state'] not in states or (d[key+'_state']=='PRESENT')!=(d[key] in allowed if isinstance(d[key],str) else False) or (d[key+'_state']!='PRESENT' and d[key] is not None): raise ValueError('mime')
        x=d['x_request_id']
        if d['request_id_state'] not in states or (d['request_id_state']=='PRESENT')!=(isinstance(x,str) and re.fullmatch(r'req_[0-9a-f]{16,64}',x) is not None) or (d['request_id_state']!='PRESENT' and x is not None): raise ValueError('request id')
        t=utc(d['timestamp_utc'])
    u=UUID(d['client_request_id'])
    if u.version!=4 or str(u)!=d['client_request_id']: raise ValueError('correlation')
    return (identity(s),hashlib.sha256(raw).hexdigest(),str(u),t,datetime.fromtimestamp(s.st_mtime,timezone.utc))
def finished(conn,j):
    r=conn.execute('SELECT j.status,j.attempts,j.kind,j.origin,j.finished,j.result,c.phase,c.receipt FROM jobs j JOIN codex_tasks c ON j.id=c.job_id WHERE j.id=?',(j,)).fetchone()
    if not r: return None
    status,attempts,kind,origin,stamp,result,phase,receipt=r
    if (status,phase) not in TERMINAL or attempts!=1 or kind!='codex_owner_v1' or origin!='codex_owner' or not receipt or receipt!=result: return None
    try:
        d=json.loads(receipt,object_pairs_hook=unique)
        if d.get('schema')!='jotasks-codex-v1' or d.get('phase')!=phase or d.get('hardware_action')!='NONE': return None
        return utc(stamp)
    except (ValueError,TypeError,AttributeError): return None
def scan(fd,conn,now,holds):
    if now.utcoffset()!=timedelta(0) or conn.in_transaction or conn.execute('PRAGMA query_only').fetchone()[0]!=1: raise ValueError('readonly UTC required')
    if not isinstance(holds,frozenset) or any(type(j)!=int or j<=0 for j in holds): raise ValueError('explicit holds required')
    names=[]
    with os.scandir(fd) as entries:
        for e in entries:
            names.append(e.name)
            if len(names)>LIMIT: raise ValueError('capacity exceeded; manual review')
    pairs={}
    for name in names:
        m=NAME.fullmatch(name)
        if m and int(m[2])<=2**63-1: pairs.setdefault(int(m[2]),{})[m[1]]=name
    eligible=[]
    cutoff=now-timedelta(days=DAYS)
    for j,p in sorted(pairs.items()):
        if j in holds or set(p)!={'claim','job'}: continue
        stamp=finished(conn,j)
        if stamp is None or stamp>cutoff: continue
        try:
            a=artifact(fd,p['claim'],'claim',j); b=artifact(fd,p['job'],'job',j)
            # Final projection uses milliseconds; claim marker has microseconds.
            # Compare at the producer's common precision, but keep full age checks.
            claim_ms=a[3].replace(microsecond=a[3].microsecond//1000*1000)
            if a[2]!=b[2] or claim_ms>b[3] or max(a[3],b[3])>stamp or max(a[3],a[4],b[3],b[4])>cutoff: continue
            eligible.append((j,p['job'],b[:2],p['claim'],a[:2],stamp))
        except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError): continue
    return tuple(eligible)
def review(directory_fd,conn,*,now,holds,expected=None):
    """Plan by default. Apply only exact caller-approved plan, under same writer lock.
    Caller must establish trusted ancestry and bind actual read-only DB; no CLI.
    Unknown, partial, linked, uncertain and held artifacts remain untouched.
    """
    fd=os.open('.',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=directory_fd)
    try:
        s=os.fstat(fd)
        if s.st_uid!=os.geteuid() or stat.S_IMODE(s.st_mode)!=0o700: raise ValueError('private directory required')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        plan=scan(fd,conn,now,holds)
        if expected is None: return plan
        if plan!=expected: raise ValueError('plan drift')
        removed=0
        for j,final,fi,marker,mi,stamp in plan:
            if finished(conn,j)!=stamp: raise ValueError('job drift')
            if artifact(fd,final,'job',j)[:2]!=fi or artifact(fd,marker,'claim',j)[:2]!=mi: raise ValueError('artifact drift')
            # Final first: interruption leaves exclusive marker, never an orphan final.
            os.unlink(final,dir_fd=fd);os.fsync(fd)
            os.unlink(marker,dir_fd=fd);os.fsync(fd)
            removed+=2
        return removed
    finally: os.close(fd)


HOLD_FILE = "http-diagnostic-holds.json"
HOLD_MAX = 32768


def private_config(root):
    """Open existing config only; match the diagnostic writer ancestry policy."""
    from pathlib import Path
    root = Path(root)
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("untrusted config")
    for parent in root.parents:
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or
                (info.st_mode & 0o022 and not
                 (parent == Path("/tmp") and info.st_uid == 0 and info.st_mode & stat.S_ISVTX))):
            raise ValueError("untrusted ancestry")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        os.close(fd)
        raise ValueError("private config required")
    return fd


def load_holds(fd):
    """Require an explicit private persistent allow-to-review list, even if empty."""
    before = os.stat(HOLD_FILE, dir_fd=fd, follow_symlinks=False)
    if (not stat.S_ISREG(before.st_mode) or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_uid != os.geteuid() or before.st_nlink != 1
            or not 1 <= before.st_size <= HOLD_MAX):
        raise ValueError("untrusted hold list")
    f = os.open(HOLD_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
    try:
        if identity(os.fstat(f)) != identity(before):
            raise ValueError("hold list changed")
        raw = os.read(f, HOLD_MAX + 1)
        if len(raw) != before.st_size or identity(os.fstat(f)) != identity(before):
            raise ValueError("hold list changed")
    finally:
        os.close(f)
    d = json.loads(raw, object_pairs_hook=unique)
    if (type(d) != dict or set(d) != {"schema", "held_job_ids"}
            or d["schema"] != "jotasks-http-diagnostic-holds-v1"
            or type(d["held_job_ids"]) != list
            or len(d["held_job_ids"]) > LIMIT
            or any(type(j) != int or not 1 <= j <= 2**63 - 1 for j in d["held_job_ids"])
            or len(set(d["held_job_ids"])) != len(d["held_job_ids"])):
        raise ValueError("invalid hold list")
    return frozenset(d["held_job_ids"]), identity(before)


def plan_private(config_root, conn, *, now):
    """Read-only integration point. Never creates directories or deletes files.

    Caller must supply the actual existing owner configuration root and read-only
    owner database connection. No grant, provider, service or export entrypoint.
    """
    base = private_config(config_root)
    try:
        held, before = load_holds(base)
        fd = os.open("http-diagnostics", os.O_RDONLY | os.O_DIRECTORY |
                     os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=base)
        try:
            plan = review(fd, conn, now=now, holds=held)
            if load_holds(base) != (held, before):
                raise ValueError("hold list changed")
            return plan
        finally:
            os.close(fd)
    finally:
        os.close(base)
