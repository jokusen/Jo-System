import os,sqlite3,tempfile,unittest,json,fcntl
from pathlib import Path
from datetime import datetime,timezone,timedelta
from uuid import uuid4
from diagnostics.offline_http_metadata.retention import review
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.p=Path(self.tmp.name);self.fd=os.open(self.p,os.O_RDONLY|os.O_DIRECTORY);self.addCleanup(os.close,self.fd)
  self.c=sqlite3.connect(':memory:');self.addCleanup(self.c.close)
  self.c.executescript('CREATE TABLE jobs(id,status,attempts,kind,origin,finished,result); CREATE TABLE codex_tasks(job_id,phase,receipt);')
  self.now=datetime.now(timezone.utc);self.old=self.now-timedelta(days=31)
  self.u=str(uuid4());self.make()
 def write(self,n,d):
  p=self.p/n;p.write_text(json.dumps(d));p.chmod(0o600);os.utime(p,(self.old.timestamp(),self.old.timestamp()))
 def make(self,phase='PROBE_VERIFIED',status='done'):
  r=json.dumps(dict(schema='jotasks-codex-v1',phase=phase,hardware_action='NONE'))
  self.c.execute('PRAGMA query_only=OFF');self.c.execute('DELETE FROM jobs');self.c.execute('DELETE FROM codex_tasks')
  self.c.execute('INSERT INTO jobs VALUES(1,?,1,?,?,?,?)',(status,'codex_owner_v1','codex_owner',self.old.isoformat(),r))
  self.c.execute('INSERT INTO codex_tasks VALUES(1,?,?)',(phase,r));self.c.commit();self.c.execute('PRAGMA query_only=ON')
  self.write('claim-1.json',dict(schema='jotasks-http-diagnostic-claim-v1',job_id=1,client_request_id=self.u,observed_at=(self.old-timedelta(seconds=2)).isoformat()))
  self.write('job-1.json',dict(schema='jotasks-private-http-diagnostic-v1',job_id=1,client_request_id=self.u,timestamp_utc=(self.old-timedelta(seconds=1)).isoformat(),endpoint='https://api.openai.com/v1/responses',model='gpt-6.2-sol',response_block_binding='MATCHED',http_status=200,curl_content_type_state='PRESENT',curl_content_type='text/event-stream',header_content_type_state='PRESENT',header_content_type='text/event-stream',request_id_state='PRESENT',x_request_id='req_0123456789abcdef'))
 def plan(self,holds=frozenset()):return review(self.fd,self.c,now=self.now,holds=holds)
 def test_eligible_plan_is_readonly(self):self.assertEqual(len(self.plan()),1);self.assertEqual(len(list(self.p.iterdir())),2)
 def test_apply_only_fixture(self):
  p=self.plan();(self.p/'receipt.json').write_text('KEEP');self.assertEqual(review(self.fd,self.c,now=self.now,holds=frozenset(),expected=p),2);self.assertEqual((self.p/'receipt.json').read_text(),'KEEP')
 def test_hold(self):self.assertEqual(self.plan(frozenset({1})),())
 def test_uncertain(self):self.make('UNCERTAIN','failed');self.assertEqual(self.plan(),())
 def test_paused(self):self.make('FAILED','paused');self.assertEqual(self.plan(),())
 def test_running(self):self.make('RUNNING','running');self.assertEqual(self.plan(),())
 def test_recent_mtime(self):os.utime(self.p/'job-1.json',None);self.assertEqual(self.plan(),())
 def test_orphan(self):(self.p/'job-1.json').unlink();self.assertEqual(self.plan(),())
 def test_symlink(self):
  (self.p/'job-1.json').unlink();(self.p/'job-1.json').symlink_to(self.p/'claim-1.json');self.assertEqual(self.plan(),())
 def test_hardlink(self):os.link(self.p/'job-1.json',self.p/'extra');self.assertEqual(self.plan(),())
 def test_mode(self):(self.p/'job-1.json').chmod(0o644);self.assertEqual(self.plan(),())
 def test_pending(self):(self.p/'.pending-abc').write_text('KEEP');self.assertEqual(len(self.plan()),1)
 def test_drift(self):
  p=self.plan();os.utime(self.p/'job-1.json',None)
  with self.assertRaises(ValueError):review(self.fd,self.c,now=self.now,holds=frozenset(),expected=p)
  self.assertTrue((self.p/'claim-1.json').exists())
 def test_writer_lock(self):
  other=os.open(self.p,os.O_RDONLY|os.O_DIRECTORY)
  try:
   fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
   with self.assertRaises(BlockingIOError):self.plan()
  finally:os.close(other)
 def test_bad_correlation(self):self.u=str(uuid4());d=json.loads((self.p/'job-1.json').read_text());d['client_request_id']=self.u;self.write('job-1.json',d);self.assertEqual(self.plan(),())
 def test_wrong_schema(self):
  d=json.loads((self.p/'job-1.json').read_text());d['extra']='bad';self.write('job-1.json',d);self.assertEqual(self.plan(),())
 def test_writable_db(self):
  self.c.execute('PRAGMA query_only=OFF')
  with self.assertRaises(ValueError):self.plan()
 def test_bad_directory_mode(self):
  self.p.chmod(0o755)
  with self.assertRaises(ValueError):self.plan()
 def test_capacity_limit(self):
  for i in range(999):(self.p/('unrelated-%d'%i)).touch()
  with self.assertRaises(ValueError):self.plan()
  self.assertTrue((self.p/'job-1.json').exists())
 def test_capacity_exact(self):
  for i in range(998):(self.p/('unrelated-%d'%i)).touch()
  self.assertEqual(len(self.plan()),1)
 def test_30_day_boundary(self):
  self.now=self.old+timedelta(days=30)
  self.assertEqual(len(self.plan()),1)
  self.now-=timedelta(seconds=1)
  self.assertEqual(self.plan(),())
 def test_same_millisecond_producer_precision(self):
  stamp=(self.old-timedelta(seconds=1)).replace(microsecond=123000)
  marker=json.loads((self.p/'claim-1.json').read_text())
  final=json.loads((self.p/'job-1.json').read_text())
  marker['observed_at']=(stamp+timedelta(microseconds=999)).isoformat()
  final['timestamp_utc']=stamp.isoformat(timespec='milliseconds')
  self.write('claim-1.json',marker);self.write('job-1.json',final)
  self.assertEqual(len(self.plan()),1)
  marker['observed_at']=(stamp+timedelta(milliseconds=1)).isoformat()
  self.write('claim-1.json',marker);self.assertEqual(self.plan(),())
 def test_future_timestamp(self):
  d=json.loads((self.p/'job-1.json').read_text());d['timestamp_utc']=self.now.isoformat();self.write('job-1.json',d);self.assertEqual(self.plan(),())
 def test_invalid_receipt(self):
  self.c.execute('PRAGMA query_only=OFF');self.c.execute("UPDATE codex_tasks SET receipt='{}'");self.c.commit();self.c.execute('PRAGMA query_only=ON');self.assertEqual(self.plan(),())
 def test_no_database_mutation(self):
  before=list(self.c.iterdump());p=self.plan()
  review(self.fd,self.c,now=self.now,holds=frozenset(),expected=p)
  self.assertEqual(list(self.c.iterdump()),before)
 def test_plan_cannot_override_hold(self):
  p=self.plan()
  with self.assertRaises(ValueError):review(self.fd,self.c,now=self.now,holds=frozenset({1}),expected=p)
 def test_final_first_on_interruption(self):
  from unittest.mock import patch
  real_unlink=os.unlink
  def interrupted(name,**kwargs):
   if name=='claim-1.json':raise OSError('synthetic interruption')
   return real_unlink(name,**kwargs)
  p=self.plan()
  with patch('diagnostics.offline_http_metadata.retention.os.unlink',side_effect=interrupted):
   with self.assertRaises(OSError):review(self.fd,self.c,now=self.now,holds=frozenset(),expected=p)
  self.assertFalse((self.p/'job-1.json').exists());self.assertTrue((self.p/'claim-1.json').exists())
  self.assertEqual(self.plan(),())



class PersistentHoldTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);self.cfg=self.root/"cfg";self.cfg.mkdir(mode=0o700)
  self.diag=self.cfg/"http-diagnostics";self.diag.mkdir(mode=0o700)
  self.c=sqlite3.connect(":memory:");self.addCleanup(self.c.close)
  self.c.executescript("CREATE TABLE jobs(id,status,attempts,kind,origin,finished,result); CREATE TABLE codex_tasks(job_id,phase,receipt);")
  self.c.execute("PRAGMA query_only=ON")
  self.h=self.cfg/"http-diagnostic-holds.json"
  self.now=datetime.now(timezone.utc)
 def write(self,ids):
  self.h.write_text(json.dumps(dict(schema="jotasks-http-diagnostic-holds-v1",held_job_ids=ids)));self.h.chmod(0o600)
 def plan(self):
  from diagnostics.offline_http_metadata.retention import plan_private
  return plan_private(self.cfg,self.c,now=self.now)
 def test_explicit_empty_hold_list(self):
  self.write([]);self.assertEqual(self.plan(),());self.assertEqual(list(self.diag.iterdir()),[])
 def test_missing_holds_fail_closed(self):
  with self.assertRaises(FileNotFoundError):self.plan()
 def test_bad_hold_mode(self):
  self.write([]);self.h.chmod(0o644)
  with self.assertRaises(ValueError):self.plan()
 def test_duplicate_holds(self):
  self.write([1,1])
  with self.assertRaises(ValueError):self.plan()
 def test_bool_hold(self):
  self.write([True])
  with self.assertRaises(ValueError):self.plan()
 def test_symlink_hold(self):
  outside=self.root/"external";outside.write_text("{}");outside.chmod(0o600);self.h.symlink_to(outside)
  with self.assertRaises(ValueError):self.plan()
 def test_symlink_diagnostic_root(self):
  self.write([]);self.diag.rmdir();self.diag.symlink_to(self.root)
  with self.assertRaises(OSError):self.plan()
 def test_missing_diag_not_created(self):
  self.write([]);self.diag.rmdir()
  with self.assertRaises(FileNotFoundError):self.plan()
  self.assertFalse(self.diag.exists())
 def test_hold_file_preserved(self):
  self.write([1,2]);old=self.h.read_bytes();self.plan();self.assertEqual(self.h.read_bytes(),old)

class ActualOwnerTests(unittest.TestCase):
 def setUp(self):
  from test_http_diagnostic_claim import ClaimTests
  self.fixture=ClaimTests("test_exact_claim_and_single_private_record")
  self.addCleanup(self.fixture.doCleanups)
  self.fixture.setUp()
  f=self.fixture
  self.bound=f.bind()
  self.assertTrue(self.bound.record(f.raw,b"200\ttext/event-stream\n"))
  self.bound.close()
  self.h=f.root/"http-diagnostic-holds.json"
  self.h.write_text(json.dumps(dict(schema="jotasks-http-diagnostic-holds-v1",held_job_ids=[])))
  self.h.chmod(0o600)
  self.now=datetime.now(timezone.utc)
 def set_phase(self,phase):
  import jotasks,codex_jobs
  with jotasks.db() as c:
   codex_jobs._finish(c,self.fixture.job,phase,"SYNTHETIC_OFFLINE_TEST",(self.now+timedelta(seconds=1)).isoformat())
 def plan(self):
  from diagnostics.offline_http_metadata.retention import plan_private
  import jotasks
  with jotasks.db() as c:
   c.execute("PRAGMA query_only=ON")
   return plan_private(self.fixture.root,c,now=self.now+timedelta(days=31))
 def test_actual_writer_and_terminal_database(self):
  self.set_phase("FAILED")
  self.assertEqual(len(self.plan()),1)
  self.assertEqual(len(list(self.fixture.diag.iterdir())),2)
 def test_actual_uncertain_preserved(self):
  self.set_phase("UNCERTAIN");self.assertEqual(self.plan(),())
 def test_actual_support_hold_preserved(self):
  self.set_phase("FAILED")
  self.h.write_text(json.dumps(dict(schema="jotasks-http-diagnostic-holds-v1",held_job_ids=[self.fixture.job])))
  self.assertEqual(self.plan(),())
 def test_actual_running_preserved(self):self.assertEqual(self.plan(),())

if __name__=='__main__':unittest.main(verbosity=2)
