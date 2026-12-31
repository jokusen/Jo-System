"""Root endpoint parser/remote scope tested offline, never registers a runner."""
import importlib.util
import json
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch
import runner_start as cap

OPS=Path(__file__).resolve().parents[1]/'ops/runner'
sys.path.insert(0,str(OPS))
import backend
spec=importlib.util.spec_from_file_location('runner_daemon',OPS/'daemon.py')
daemon=importlib.util.module_from_spec(spec);spec.loader.exec_module(daemon)

class EndpointTests(unittest.TestCase):
    def binding(self):
        return dict(schema='jotasks-runner-stage-v1',repository=cap.REPOSITORY,repository_id=cap.REPOSITORY_ID,
            parent_sha=cap.PARENT,workflow_sha256=cap.WORKFLOW_SHA256,runner_label=cap.LABEL,
            task_id='a'*32,artifact_sha256='b'*64,stage_intent='c'*64,phase='DELIVERY_READY')
    def receive(self,value):
        a,b=socket.socketpair();self.addCleanup(a.close);self.addCleanup(b.close)
        a.sendall(value);a.shutdown(socket.SHUT_WR)
        return daemon.receive(b)
    def test_only_fixed_operations_and_scope_cross_endpoint(self):
        binding=self.binding()
        self.assertEqual(self.receive(json.dumps({'operation':'start','binding':binding}).encode()+b'\n')['binding'],binding)
        for request in [dict(operation='shell',binding=binding),dict(operation='start',binding=binding,command='id'),
            dict(operation='start',binding=binding|{'runner_label':'other'})]:
            with self.assertRaises(ValueError):self.receive(json.dumps(request).encode()+b'\n')
    def test_native_endpoint_only_accepts_fixed_typed_turn(self):
        from ops.runner import native_runner
        # A workstation may have a different immutable runner release installed.
        # Exercise the parser against the matching source under review, not its
        # production dependency. No change to the installed daemon or endpoint.
        self.enterContext(patch.object(daemon,'native_runner',native_runner))
        import jocontrol_work_pilot as pilot
        b=native_runner.binding(1,0,"a"*32,pilot.issue_request_id(90001),"b"*64)
        self.assertEqual(self.receive(json.dumps({"operation":"native-turn","binding":b}).encode()+b"\n")["binding"],b)
        plan=native_runner.plan_binding(1,"a"*32,"b"*32,"c"*64)
        self.assertEqual(self.receive(json.dumps({"operation":"native-turn","binding":plan}).encode()+b"\n")["binding"],plan)
        with self.assertRaises(ValueError):self.receive(json.dumps({"operation":"native-turn","binding":plan|{"index":1}}).encode()+b"\n")
        for request in ({"operation":"native-turn","binding":b|{"argv":["sh"]}},
                        {"operation":"native-turn","binding":b|{"index":native_runner.profile.MAX_BATCH_TASKS}},
                        {"operation":"native-turn","binding":b|{"request_id":native_runner.RETIRED_REQUESTS[0]}},
                        {"operation":"native-turn","binding":b,"mount":"/"},
                        {"operation":"native-turn","binding":self.binding()},
                        {"operation":"shell","binding":b}):
            with self.subTest(request=request),self.assertRaises(ValueError):
                self.receive(json.dumps(request).encode()+b"\n")

    def test_frame_limit_and_no_pickle_or_trailing_requests(self):
        for data in [b'x'*4097,b'{}\n{}\n',b'\x80pickle',b'{}']:
            with self.assertRaises(ValueError):self.receive(data)
    def test_nonowner_is_rejected_before_journal_or_backend(self):
        a,b=socket.socketpair();self.addCleanup(a.close);self.addCleanup(b.close)
        with patch.object(daemon,'owner_pid',return_value=-1):
            with self.assertRaisesRegex(ValueError,'NOT_CURRENT_OWNER'):daemon.peer(b)
    def test_remote_workflow_hash_is_literal_reviewed_bytes(self):
        import hashlib,acceptance_workflow
        self.assertEqual(cap.WORKFLOW_SHA256,hashlib.sha256(acceptance_workflow.ISOLATED_CONTENT.encode()).hexdigest())


class ActivationTests(unittest.TestCase):
    def test_daemon_requires_verified_inherited_control_listener(self):
        self.assertTrue(callable(getattr(daemon,'inherited_listener',None)), 'missing activation listener admission')
        with patch.dict(daemon.os.environ,{},clear=True):
            with self.assertRaises(ValueError):daemon.inherited_listener()
    def test_client_requires_exact_active_socket_unit_and_service(self):
        import runner_owner
        check=getattr(runner_owner,'validate_socket_unit',None)
        self.assertTrue(callable(check),'missing fixed socket-unit verification')
        fields={'ActiveState':'active','Listen':'/run/jotasks-runner/control.sock (Stream)',
            'Triggers':'jotasks-runner.service','SocketUser':'1000','SocketMode':'0600'}
        self.assertTrue(check(fields))
        for key,value in [('Listen','/tmp/fake (Stream)'),('Triggers','other.service'),('SocketUser','0'),('ActiveState','inactive'),('SocketMode','0666')]:
            with self.subTest(key=key),self.assertRaises(ValueError):check(fields|{key:value})

    def test_inherited_listener_accepts_real_stream_and_closes_original_fd(self):
        # A child alone owns FD3; never overwrite a test-runner descriptor.
        import subprocess,tempfile,textwrap
        with tempfile.TemporaryDirectory() as temp:
            script=textwrap.dedent("""
                import os,socket,sys
                from pathlib import Path
                sys.path[:0]=[sys.argv[1],sys.argv[2]]
                import daemon
                path=sys.argv[3]
                listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
                listener.bind(path);listener.listen(1)
                os.dup2(listener.fileno(),3)
                if listener.fileno()==3:listener.detach()
                os.environ.update(LISTEN_PID=str(os.getpid()),LISTEN_FDS='1',LISTEN_FDNAMES='control')
                daemon.SOCKET=Path(path)
                with daemon.inherited_listener() as inherited:
                    try:os.fstat(3)
                    except OSError:pass
                    else:raise AssertionError('original fd not closed')
                    client=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);client.connect(path)
                    connection,_=inherited.accept()
                    client.sendall(b'bounded');assert connection.recv(7)==b'bounded'
                    connection.close();client.close()
                assert 'LISTEN_FDS' not in os.environ
            """)
            subprocess.run([sys.executable,'-I','-c',script,str(OPS),str(OPS.parents[1]),temp+'/control.sock'],check=True,timeout=10)
