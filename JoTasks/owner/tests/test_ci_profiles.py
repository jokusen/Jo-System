"""Managed policy admission uses the real sole-owner SQLite transaction."""
import hashlib,json,os,sqlite3,tempfile,time,unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
import acceptance_workflow as wf
import codex_jobs,jotasks
import ci_profiles as ci


def profile():
    return ci.Profile('repeatable-smoke-v1',wf.REPOSITORY,wf.REPOSITORY_ID,
        'ci-repeatable-v1','b'*40,hashlib.sha256(wf.content(wf.MANAGED).encode()).hexdigest(),
        'jtci-990000000007-repeatable-v1','smoke-answer42-v1')

class Profiles(unittest.TestCase):
    def test_exact_bounded_profile_and_fingerprint(self):
        p=profile();p.validate()
        self.assertEqual(ci.Profile.parse(p.value()),p)
        self.assertEqual(len(p.fingerprint),64)
        for k,v in [('repository','evil/repo'),('repository_id',True),('base','main'),
                    ('parent_sha','z'*40),('runner_label','self-hosted'),('test_plan','shell')]:
            with self.subTest(k=k),self.assertRaises(ValueError):replace(p,**{k:v}).validate()
        with self.assertRaises(ValueError):ci.Profile.parse(dict(p.value(),command='id'))
    def test_private_policy_files_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'policy';p.write_text('{}');p.chmod(0o600)
            self.assertEqual(ci.read_json(p,os.getuid()),{})
            p.chmod(0o644)
            with self.assertRaises(ValueError):ci.read_json(p,os.getuid())
            p.chmod(0o600);q=Path(tmp)/'link';q.symlink_to(p)
            with self.assertRaises(OSError):ci.read_json(q,os.getuid())
            p.write_text('{"x":1,"x":2}')
            with self.assertRaises(ValueError):ci.read_json(p,os.getuid())

class Grants(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.p=profile()
        p=patch.multiple(jotasks,DATA=self.root/'data',DB=self.root/'data/jobs.sqlite3',
            CFG=self.root/'cfg',CONF=self.root/'cfg/config.json',BOOT=self.root/'cfg/pair')
        p.start();self.addCleanup(p.stop);jotasks.init()
        self.file=self.root/'grants.json'
        self.write([self.grant('a'),self.grant('b')])
    def grant(self,c,**kw):
        return dict(grant_id=c*32,profile_sha256=self.p.fingerprint,expires=1100,**kw)
    def write(self,items):
        self.file.write_text(json.dumps(dict(schema='jotasks-ci-approvals-v1',approvals=items)));self.file.chmod(0o600)
    def admit(self,c,priority=50):
        with jotasks.db() as conn:
            return ci.admit(conn,codex_jobs.Task(c*32,self.p.parent_sha,kind='local_software_smoke',priority=priority),
                            1000,self.p,self.file)
    def test_new_task_consumes_one_grant_duplicate_returns_same_job(self):
        first=self.admit('c');self.assertEqual(first,self.admit('c'))
        second=self.admit('d');self.assertNotEqual(first,second)
        with self.assertRaises(ValueError):self.admit('e')
        with jotasks.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM ci_grants').fetchone()[0],2)
            self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],2)
    def test_conflict_does_not_consume_another_grant(self):
        self.admit('c')
        with self.assertRaises(ValueError):self.admit('c',70)
        self.admit('d')
    def test_rollback_is_same_owner_transaction(self):
        with self.assertRaises(RuntimeError):
            with jotasks.db() as conn:
                ci.admit(conn,codex_jobs.Task('c'*32,self.p.parent_sha,kind='local_software_smoke'),1000,self.p,self.file)
                raise RuntimeError('power loss before commit')
        self.admit('c');self.admit('d')
    def test_expired_changed_duplicate_unknown_and_extra_approval_rejected(self):
        bad=[dict(self.grant('a'),expires=999),dict(self.grant('a'),profile_sha256='f'*64),
             dict(self.grant('a'),expires=True),dict(self.grant('a'),command='id')]
        for item in bad:
            self.write([item])
            with self.subTest(item=item),self.assertRaises(ValueError):self.admit('c')
        self.write([self.grant('a'),self.grant('a')])
        with self.assertRaises(ValueError):self.admit('c')
    def test_arbitrary_task_contract_cannot_borrow_local_approval(self):
        with jotasks.db() as conn:
            for task in [codex_jobs.Task('c'*32,self.p.parent_sha),codex_jobs.Task('c'*32,'d'*40,kind='local_software_smoke')]:
                with self.assertRaises(ValueError):ci.admit(conn,task,1000,self.p,self.file)

class EpochAdmission(Grants):
    def test_owner_iso_timestamp_is_not_approval_clock(self):
        self.write([dict(self.grant('a'),expires=int(time.time())+600)])
        with jotasks.db() as conn:
            job=ci.admit(conn,codex_jobs.Task('c'*32,self.p.parent_sha,kind='local_software_smoke'),jotasks.now(),self.p,self.file)
            self.assertGreater(job,0)

class ConcurrentAdmission(Grants):
    def test_two_threads_cannot_spend_one_approval_twice(self):
        import threading
        self.write([self.grant('a')]);ready=threading.Barrier(2);results=[];errors=[]
        enqueue=codex_jobs.enqueue
        def concurrent_insert(*args,**kwargs):
            # Both real readers selected the same grant before either writes.
            ready.wait(timeout=5)
            return enqueue(*args,**kwargs)
        def run(c):
            try:results.append(('ok',self.admit(c)))
            except (ValueError,sqlite3.OperationalError):results.append(('blocked',None))
            except sqlite3.IntegrityError as exc:
                if (exc.sqlite_errorname=='SQLITE_CONSTRAINT_PRIMARYKEY'
                    and str(exc)=='UNIQUE constraint failed: ci_grants.grant_id'):
                    results.append(('blocked',None))
                else:errors.append(exc)
            except BaseException as exc:errors.append(exc)
        a=threading.Thread(target=run,args=('c',));b=threading.Thread(target=run,args=('d',))
        with patch.object(codex_jobs,'enqueue',side_effect=concurrent_insert):
            a.start();b.start();a.join(10);b.join(10)
        self.assertFalse(a.is_alive() or b.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(sorted(x[0] for x in results),['blocked','ok'])
        with jotasks.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM ci_grants').fetchone()[0],1)
            self.assertEqual(conn.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_tasks').fetchone()[0],1)

class Snapshot(unittest.TestCase):
    def test_managed_snapshot_accepts_only_exact_canonical_workflow(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'README.md').write_text('Harmless managed baseline\n')
            path=root/wf.PATH;path.parent.mkdir(parents=True);path.write_text(wf.content(wf.MANAGED))
            def git(*a):return subprocess.check_output(['git','-C',tmp,*a],text=True).strip()
            git('init','-q');git('add','.');git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','baseline')
            head=git('rev-parse','HEAD')
            self.assertIsNotNone(codex_jobs._snapshot(root,head,wf.MANAGED)[4])
            with self.assertRaises(ValueError):codex_jobs._snapshot(root,head,wf.ISOLATED)
