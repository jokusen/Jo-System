"""Declarative managed CI policy; requests never supply this authority.

Only the existing SQLite owner calls admit. Root independently loads the same
root-installed profile and verifies its fingerprint in every capability binding.
"""
from dataclasses import asdict,dataclass
import hashlib,json,os,re,stat,time
from pathlib import Path
import acceptance_workflow as wf

REGISTRY=Path('/usr/local/lib/jotasks-runner/profiles.json')
SCHEMA='jotasks-ci-profiles-v1'

def _unique(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise ValueError('DUPLICATE_POLICY_KEY')
        out[k]=v
    return out

def read_json(path,uid,mode=0o600):
    path=Path(path);parent=path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=uid or parent.st_mode&0o022:
        raise ValueError('UNTRUSTED_POLICY_DIRECTORY')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid!=uid or stat.S_IMODE(s.st_mode)!=mode
            or s.st_nlink!=1 or not 1<=s.st_size<=65536):raise ValueError('UNTRUSTED_POLICY_FILE')
        return json.loads(f.read(65537),object_pairs_hook=_unique)

@dataclass(frozen=True)
class Profile:
    profile_id:str
    repository:str
    repository_id:int
    base:str
    parent_sha:str
    workflow_sha256:str
    runner_label:str
    test_plan:str
    def validate(self):
        if (self.profile_id!='repeatable-smoke-v1' or self.repository!=wf.REPOSITORY
            or type(self.repository_id) is not int or self.repository_id!=wf.REPOSITORY_ID
            or self.base!='ci-repeatable-v1' or self.runner_label!=wf.MANAGED_LABEL
            or self.test_plan!='smoke-answer42-v1'
            or type(self.parent_sha) is not str or not re.fullmatch('[0-9a-f]{40}',self.parent_sha)
            or self.workflow_sha256!=hashlib.sha256(wf.content(wf.MANAGED).encode()).hexdigest()):
            raise ValueError('CI_PROFILE_SCOPE')
        return self
    def value(self):return asdict(self)
    @property
    def fingerprint(self):
        self.validate()
        return hashlib.sha256(json.dumps(self.value(),sort_keys=True,separators=(',',':')).encode()).hexdigest()
    @classmethod
    def parse(cls,value):
        if type(value) is not dict or set(value)!=set(cls.__dataclass_fields__):raise ValueError('CI_PROFILE_FIELDS')
        return cls(**value).validate()

def load_registry():
    # The owner can have exactly the established UID1000-only user namespace.
    # Unmapped host root is65534 ONLY with this exact map, never a generic bypass.
    mapping=[tuple(map(int,l.split())) for l in Path('/proc/self/uid_map').read_text().splitlines()]
    uid=65534 if mapping==[(1000,1000,1)] else 0
    value=read_json(REGISTRY,uid,0o644)
    if type(value) is not dict or set(value)!={'schema','profiles'} or value['schema']!=SCHEMA:
        raise ValueError('CI_REGISTRY_SCHEMA')
    if type(value['profiles']) is not list or len(value['profiles'])!=1:raise ValueError('CI_REGISTRY_LIMIT')
    return Profile.parse(value['profiles'][0])

def approvals(path,profile,now):
    value=read_json(path,os.getuid())
    if type(value) is not dict or set(value)!={'schema','approvals'} or value['schema']!='jotasks-ci-approvals-v1':
        raise ValueError('CI_APPROVAL_SCHEMA')
    items=value['approvals']
    if type(items) is not list or not 1<=len(items)<=128:raise ValueError('CI_APPROVAL_LIMIT')
    seen=set();valid=[]
    for a in items:
        if (type(a) is not dict or set(a)!={'grant_id','profile_sha256','expires'}
            or type(a['grant_id']) is not str or not re.fullmatch('[0-9a-f]{32}',a['grant_id'])
            or a['grant_id'] in seen or a['profile_sha256']!=profile.fingerprint
            or type(a['expires']) is not int or a['expires']>now+86400):raise ValueError('CI_APPROVAL_SCOPE')
        seen.add(a['grant_id'])
        if a['expires']>now:valid.append(a)
    return valid

def create_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS ci_grants(
        grant_id TEXT PRIMARY KEY,job_id INTEGER UNIQUE NOT NULL,
        profile_sha256 TEXT NOT NULL,expires INTEGER NOT NULL)''')

def admit(conn,task,now,profile,path):
    import codex_jobs
    profile.validate();task.validate();create_schema(conn)
    if task.kind!='local_software_smoke' or task.parent_sha!=profile.parent_sha or task.external_grant_id is not None:
        raise ValueError('CI_TASK_SCOPE')
    old=conn.execute('SELECT job_id FROM codex_tasks WHERE request_id=?',(task.request_id,)).fetchone()
    if old is not None:
        job=codex_jobs.enqueue(conn,task,now)  # verify complete idempotency contract
        row=conn.execute('SELECT profile_sha256 FROM ci_grants WHERE job_id=?',(job,)).fetchone()
        if row is None or row[0]!=profile.fingerprint:raise ValueError('CI_REPLAY_SCOPE')
        return job
    available=[a for a in approvals(path,profile,int(time.time()) if type(now) is str else now) if conn.execute(
        'SELECT 1 FROM ci_grants WHERE grant_id=?',(a['grant_id'],)).fetchone() is None]
    if not available:raise ValueError('CI_FRESH_APPROVAL_REQUIRED')
    a=available[0];job=codex_jobs.enqueue(conn,task,now)
    conn.execute('INSERT INTO ci_grants VALUES(?,?,?,?)',(a['grant_id'],job,profile.fingerprint,a['expires']))
    return job
