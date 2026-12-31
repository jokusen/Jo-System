import json
import os
import socket
import threading
import tempfile
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import control
import jotasks


class LocalQueueTests(unittest.TestCase):
    def setUp(self):
        self.payload={"action":"queue","kind":"system","title":"Status",
                      "priority":50,"repeat_seconds":0,"request_id":"a"*32}
        self.add=Mock(return_value=42)

    def test_submit_only_allowed_function(self):
        self.assertEqual(control.enqueue(self.payload,self.add),42)
        self.add.assert_called_once_with("system","Status",50,0,
                     origin="jocontrol",source_ref="jocontrol:"+"a"*32)

    def test_disallowed_actions(self):
        for kind in ("recovery","fixture","output","custom","git",
                     "gpu","jolight_cpu_smoke",None):
            with self.subTest(kind=kind),self.assertRaises(ValueError):
                control.enqueue({**self.payload,"kind":kind},self.add)
        with self.assertRaises(ValueError):
            control.enqueue({**self.payload,"extra":"untrusted"},self.add)
        self.add.assert_not_called()

    def test_strict_numeric_and_repetition_validation(self):
        for key,value in (("priority",True),("priority",90),("repeat_seconds",3600),
                          ("repeat_seconds",True),("request_id","bad"),
                          ("title","x"*81),("title","new"+chr(10)+"line")):
            with self.subTest(key=key),self.assertRaises(ValueError):
                control.enqueue({**self.payload,key:value},self.add)
        self.add.assert_not_called()

    def test_static_read_only_diagnostics(self):
        for kind in ("system", "services", "disks"):
            with self.subTest(kind=kind):
                self.assertEqual(control.enqueue({**self.payload,"kind":kind},self.add),42)

    def test_immutable_workflows_allowed_only_once(self):
        import jocontrol_workflow
        self.assertEqual(control.WORKFLOW_KINDS,
                         frozenset(jocontrol_workflow.WORKFLOW_KINDS))
        for kind in sorted(control.WORKFLOW_KINDS):
            with self.subTest(kind=kind):
                request = {**self.payload, "kind": kind}
                self.assertEqual(control.enqueue(request, self.add), 42)
                self.add.assert_called_with(kind, "Status", 50, 0,
                      origin="jocontrol", source_ref="jocontrol:" + "a"*32)
                self.add.reset_mock()
                with self.assertRaises(ValueError):
                    control.enqueue({**request, "repeat_seconds": 86400}, self.add)
                self.add.assert_not_called()
        for forbidden in ("git", "gpu", "jolight_cpu_smoke", "recovery",
                          "software_change", "execute", "delete"):
            with self.subTest(forbidden=forbidden), self.assertRaises(ValueError):
                control.enqueue({**self.payload, "kind": forbidden}, self.add)
        self.add.assert_not_called()

    def test_frontend_uses_forwarder_not_db(self):
        with patch.object(control, "forward", return_value=42) as forward, \
             patch.object(jotasks, "add_job", side_effect=AssertionError("DB writer in sidecar")):
            self.assertEqual(control.enqueue(self.payload), 42)
        forward.assert_called_once_with("system","Status",50,0,
                      origin="jocontrol", source_ref="jocontrol:"+"a"*32)

    def test_worker_unavailable_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(control, "WORKER_SOCKET", Path(directory)/"missing.sock"):
                with self.assertRaises(RuntimeError):
                    control.enqueue(self.payload)

    def test_sidecar_refuses_explicit_db_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            (base/"jobs.sqlite3").write_bytes(b"test data")
            with patch.multiple(control, DB=base/"jobs.sqlite3", SOCKET=base/"control.sock"):
                with self.assertRaises(ValueError):
                    control.open_server(submit=jotasks.add_job)

    def test_proxy_to_single_worker_and_idempotency(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            with patch.multiple(jotasks, DATA=base, DB=base/"jobs.sqlite3",
                                CFG=base/"cfg", CONF=base/"cfg/config.json",
                                BOOT=base/"cfg/pairing-code.txt"), \
                 patch.multiple(control, DATA=base, DB=base/"jobs.sqlite3",
                                SOCKET=base/"control.sock",
                                WORKER_SOCKET=base/"worker-control.sock"):
                jotasks.init()
                worker=control.open_server(worker=True,submit=jotasks.route_control_job)
                worker_thread=threading.Thread(target=worker.serve_forever, daemon=True)
                worker_thread.start()
                sidecar=control.open_server()
                proxy_thread=threading.Thread(target=sidecar.serve_forever, daemon=True)
                proxy_thread.start()
                try:
                    def request(payload):
                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                            connection.settimeout(3)
                            connection.connect(str(control.SOCKET))
                            connection.sendall(json.dumps(payload).encode()+b"\n")
                            with connection.makefile("rb") as stream:
                                return json.loads(stream.readline(1025))
                    one=request(self.payload)
                    two=request(self.payload)
                    self.assertTrue(one["ok"])
                    self.assertEqual(one,two)
                    self.assertFalse(request({**self.payload,"title":"Conflicting title"})["ok"])
                    with jotasks.db() as conn:
                        jobs=conn.execute("SELECT id,kind,status,source_ref FROM jobs").fetchall()
                    self.assertEqual(len(jobs),1)
                    self.assertEqual(jobs[0]["id"],one["id"])
                    self.assertEqual(jobs[0]["kind"],"system")
                    self.assertEqual(jobs[0]["status"],"queued")
                    self.assertEqual(jobs[0]["source_ref"],"jocontrol:"+"a"*32)
                    self.assertFalse(request({**self.payload,"kind":"git"})["ok"])
                finally:
                    sidecar.shutdown()
                    control.close_server(sidecar)
                    worker.shutdown()
                    control.close_server(worker)
                    sidecar_thread = proxy_thread
                    sidecar_thread.join(timeout=2)
                    worker_thread.join(timeout=2)

    def test_worker_and_sidecar_reject_duplicate_live_sockets(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            (base/"jobs.sqlite3").write_bytes(b"test")
            with patch.multiple(control, DB=base/"jobs.sqlite3",
                                SOCKET=base/"control.sock", WORKER_SOCKET=base/"worker.sock"):
                server=control.open_server(worker=True,submit=self.add)
                try:
                    with self.assertRaisesRegex(RuntimeError,"bereits belegt"):
                        control.open_server(worker=True,submit=self.add)
                finally:
                    control.close_server(server)


if __name__=="__main__":
    unittest.main()
