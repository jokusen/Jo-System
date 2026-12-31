"""Real socket/SQLite boundaries; remote API is explicitly simulated."""
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
import github_delivery as delivery
import acceptance_workflow
import test_github_delivery as fixtures

try:
    import github_broker as broker
except ImportError:
    broker = None


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(broker, 'Missing bounded auth transport')
        self.fixture = fixtures.DeliveryTests('test_exact_head_ci_and_duplicate')
        self.fixture.setUp(); self.addCleanup(self.fixture.doCleanups)
        import jotasks
        self.jotasks = jotasks
        self.remote = fixtures.Remote()
        self.runtime = self.fixture.runtime(self.remote)
        with self.jotasks.db() as conn:
            self.artifact = json.loads(conn.execute('SELECT receipt FROM codex_tasks').fetchone()[0])
            delivery.create_schema(conn)
        self.policy = broker.Policy(self.runtime.repository, 123, self.runtime.parent_sha,
            self.fixture.task.request_id, self.jotasks.DB, os.getuid(), broker._digest(self.artifact), False)

    def authority(self, writes=False):
        from dataclasses import replace
        return broker.Authority(replace(self.policy, writes_enabled=writes), self.remote,
            identity=lambda: dict(id=123,full_name='jo-reference-owner/acceptance',private=True,archived=False))

    def request(self, operation='inspect'):
        return broker.request(operation, self.runtime, self.artifact)

    def intent(self, phase):
        target=json.dumps([self.runtime.repository,'main',self.runtime.parent_sha,
                           self.runtime.workflows],separators=(',',':'))
        with self.jotasks.db() as conn:
            conn.execute('INSERT OR REPLACE INTO github_deliveries(job_id,target,phase) VALUES(?,?,?)',
                (self.fixture.job,target,phase))

    def test_repository_identity_uses_canonical_endpoint_without_trailing_slash(self):
        # GitHub returns 404 for /repos/owner/repo/ (live characterized).
        import subprocess
        adapter=delivery.GitHubCLI('/usr/bin/gh')
        def endpoint(command,**kwargs):
            if command[-1]!='/repos/jo-reference-owner/acceptance':
                return subprocess.CompletedProcess(command,1,'{"status":404}','')
            return subprocess.CompletedProcess(command,0,'{"id":123}','')
        with patch.object(delivery.subprocess,'run',side_effect=endpoint):
            self.assertEqual(adapter._api(self.runtime,''),{'id':123})

    def test_inspect_returns_only_fixed_metadata_and_never_remote_secrets(self):
        auth=self.authority()
        original=self.remote.inspect
        self.remote.inspect=lambda *a: {**original(*a),'token':'SECRET'}
        result=auth.handle(self.request())
        self.assertEqual(result,dict(base_sha='b'*40,head_sha=None,file_verified=False,
                                    pr=None,ci_passed=False,ci_state='PENDING'))
        self.assertNotIn('SECRET',json.dumps(result))

    def test_repo_id_task_target_and_request_scope_fail_closed(self):
        auth=self.authority()
        for change in ({'task_id':'d'*32},{'repository':'jo-reference-owner/other'},
                       {'parent_sha':'c'*40},{'operation':'shell'}, {'endpoint':'/user'},
                       {'artifact_sha256':'0'*64}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                auth.handle({**self.request(),**change})
        auth.identity=lambda: dict(id=124,full_name='jo-reference-owner/acceptance',private=True,archived=False)
        with self.assertRaises(ValueError): auth.handle(self.request())
        self.assertEqual(self.remote.writes,[])

    def test_default_denies_all_writes_even_with_durable_intent(self):
        auth=self.authority(); self.intent('BRANCH_INTENT')
        with self.assertRaises(ValueError): auth.handle(self.request('branch'))
        self.assertEqual(self.remote.writes,[])

    def test_write_needs_journal_intent_and_can_never_replay(self):
        auth=self.authority(True)
        with self.assertRaises(ValueError): auth.handle(self.request('branch'))
        self.intent('BRANCH_INTENT')
        auth.handle(self.request('branch'))
        with self.assertRaises(ValueError): auth.handle(self.request('branch'))
        self.assertEqual(self.remote.writes,['branch'])

    def test_restarted_authority_cannot_replay_preexisting_intent(self):
        self.intent('BRANCH_INTENT'); auth=self.authority(True)
        with self.assertRaises(ValueError): auth.handle(self.request('branch'))
        self.assertEqual(self.remote.writes,[])

    def test_timeout_claims_operation_before_remote_call(self):
        self.remote.lose='branch'; self.remote.apply=False
        auth=self.authority(True); self.intent('BRANCH_INTENT')
        with self.assertRaises(TimeoutError): auth.handle(self.request('branch'))
        self.remote.lose=''
        with self.assertRaises(ValueError): auth.handle(self.request('branch'))
        self.assertEqual(self.remote.writes,['branch'])

    def test_cancel_checked_inside_each_remote_mutation(self):
        auth=self.authority(True); self.intent('BRANCH_INTENT')
        with self.jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='cancelled'")
        with self.assertRaises(ValueError): auth.handle(self.request('branch'))
        self.assertEqual(self.remote.writes,[])

    def test_existing_owner_tick_uses_real_socket_and_one_sqlite_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp).chmod(0o700); path=Path(tmp)/'b.sock'
            auth=self.authority(True)
            with broker.Listener(path,auth) as listener:
                stopped=threading.Event()
                thread=threading.Thread(target=listener.serve,args=(stopped,)); thread.start()
                try:
                    client=broker.Client(path)
                    runtime=delivery.Runtime(self.runtime.repository,'main',self.runtime.parent_sha,
                        (acceptance_workflow.NAME,),client)
                    delivery.tick(self.jotasks.db,runtime,self.jotasks.now)
                    self.assertEqual(self.fixture.row()['last_outcome'],'waiting_ci')
                    self.remote.ci=True
                    delivery.tick(self.jotasks.db,runtime,self.jotasks.now)
                    self.assertEqual(self.fixture.row()['status'],'done')
                    self.assertEqual(self.remote.writes,['branch','file','pr'])
                finally:
                    stopped.set(); thread.join(3)
                self.assertFalse(thread.is_alive())

    def test_socket_rejects_other_uid_and_sanitizes_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp).chmod(0o700); path=Path(tmp)/'b.sock'
            auth=self.authority()
            with broker.Listener(path,auth) as listener:
                stop=threading.Event()
                thread=threading.Thread(target=listener.serve,args=(stop,)); thread.start()
                try:
                    auth.identity=lambda: (_ for _ in ()).throw(RuntimeError('SECRET'))
                    with self.assertRaisesRegex(RuntimeError,'BROKER_REQUEST_FAILED'):
                        broker.Client(path).inspect(self.runtime,self.artifact)
                    with patch.object(broker,'peer_uid',side_effect=lambda s:
                            os.getuid()+1 if s.getsockname()==str(path) else os.getuid()):
                        with self.assertRaises(RuntimeError):
                            broker.Client(path).inspect(self.runtime,self.artifact)
                finally: stop.set(); thread.join(3)

    def test_socket_timeout_recovery_uses_existing_intent_without_repeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp).chmod(0o700); path=Path(tmp)/'b.sock'
            auth=self.authority(True)
            with broker.Listener(path,auth) as listener:
                stop=threading.Event()
                thread=threading.Thread(target=listener.serve,args=(stop,)); thread.start()
                try:
                    runtime=delivery.Runtime(self.runtime.repository,'main',self.runtime.parent_sha,
                        (acceptance_workflow.NAME,),broker.Client(path))
                    self.remote.lose='branch'
                    delivery.tick(self.jotasks.db,runtime,self.jotasks.now)
                    self.assertEqual(self.fixture.row()['last_outcome'],'delivery_uncertain')
                    self.remote.lose=''
                    delivery.tick(self.jotasks.db,runtime,self.jotasks.now)
                    self.assertEqual(self.fixture.row()['last_outcome'],'waiting_ci')
                    self.assertEqual(self.remote.writes,['branch','file','pr'])
                finally: stop.set(); thread.join(3)

    def test_expired_policy_and_wrong_journal_target_never_write(self):
        auth=self.authority(True); self.intent('BRANCH_INTENT')
        with self.jotasks.db() as conn:
            conn.execute("UPDATE github_deliveries SET target='wrong'")
        with self.assertRaises(ValueError): auth.handle(self.request('branch'))
        auth.deadline=0
        with self.assertRaises(ValueError): auth.handle(self.request())
        self.assertEqual(self.remote.writes,[])

    def test_invalid_or_oversized_ipc_frame_fails_before_authority(self):
        for payload in (b'not json\n',b'x'*4097,b'{}\n{}\n'):
            left,right=socket.socketpair()
            with left,right:
                left.sendall(payload); left.shutdown(socket.SHUT_WR)
                with self.assertRaises(ValueError): broker._receive(right)

    def test_forged_completion_metadata_is_rejected(self):
        result=dict(base_sha='b'*40,head_sha='c'*40,file_verified=False,
                    pr=None,ci_passed=True,ci_state='PASSED')
        with self.assertRaises(ValueError): broker.metadata(result)

    def test_receipt_replacement_after_host_approval_is_rejected(self):
        auth=self.authority()
        changed={**self.artifact,'reason':'different_valid_receipt'}
        with self.jotasks.db() as conn:
            conn.execute('UPDATE codex_tasks SET receipt=?',(json.dumps(changed),))
        with self.assertRaises(ValueError):
            auth.handle(broker.request('inspect',self.runtime,changed))

    def test_owner_can_load_before_short_lived_socket_is_started(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp).chmod(0o700); path=Path(tmp)/'not-yet.sock'
            client=broker.Client(path)
            with self.assertRaises(RuntimeError): client.inspect(self.runtime,self.artifact)
            with broker.Listener(path,self.authority()) as listener:
                stop=threading.Event()
                thread=threading.Thread(target=listener.serve,args=(stop,)); thread.start()
                try:
                    self.assertEqual(client.inspect(self.runtime,self.artifact)['base_sha'],'b'*40)
                finally: stop.set(); thread.join(3)

    def test_real_launcher_stops_cleanly_and_removes_only_its_socket(self):
        import dataclasses
        import subprocess
        import sys
        import time
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp).chmod(0o700); path=Path(tmp)/'launcher.sock'
            config=dataclasses.asdict(self.policy)
            config['journal']=str(config['journal'])
            config.update(schema='jotasks-gh-broker-v1',socket=str(path))
            policy=Path(tmp)/'policy.json'; policy.write_text(json.dumps(config)); policy.chmod(0o600)
            process=subprocess.Popen([sys.executable,'-B',broker.__file__,'--policy',str(policy)],
                stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                deadline=time.monotonic()+5
                while not path.exists() and process.poll() is None and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertTrue(path.exists(),'launcher did not bind socket')
                process.terminate(); process.communicate(timeout=5)
                self.assertEqual(process.returncode,0)
                self.assertFalse(path.exists())
                self.assertTrue(policy.exists())
            finally:
                if process.poll() is None: process.kill(); process.communicate()

    def test_socket_path_never_unlinks_preexisting_file_or_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp).chmod(0o700); path=Path(tmp)/'b.sock'; path.write_text('keep')
            with self.assertRaises((ValueError,OSError)):
                with broker.Listener(path,self.authority()): pass
            self.assertEqual(path.read_text(),'keep')


if __name__=='__main__': unittest.main()
