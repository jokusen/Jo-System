# SPDX-License-Identifier: EUPL-1.2
import ast
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import tempfile
import unittest

from JoEnergy import modbus_capture as capture
from JoEnergy import modbus_timing as timing


class Clock:
    def __init__(self):
        self.now=0
    def monotonic(self):
        return self.now
    def sleep(self, seconds):
        self.now+=seconds


class ReceiveSocket:
    """Only recv + local socket configuration; no transmission API exists."""
    def __init__(self, chunks, clock):
        self.chunks=iter(chunks)
        self.clock=clock
    def __enter__(self):
        return self
    def __exit__(self,*args):
        return False
    def setsockopt(self,*args):
        pass
    def settimeout(self,*args):
        pass
    def recv(self,limit):
        self.clock.now+=1
        result=next(self.chunks,b"")
        if len(result)>limit:
            raise AssertionError("recv limit")
        return result


@unittest.skipUnless(os.name=="posix","POSIX private capture directory")
class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()/"capture"

    def test_selects_private_literal_and_explicit_duration(self):
        for host,port,duration in (("example.org",15002,1),("8.8.8.8",15002,1),
                                   ("192.168.10.1",0,1),("192.168.10.1",15002,-1),
                                   ("192.168.10.1",15002,True)):
            with self.assertRaises(ValueError):
                capture.validate(host,port,duration)

    def test_receive_only_preserves_legacy_rows_and_distinct_sessions(self):
        q=bytes.fromhex("000100000006210300040002")
        reply=bytes.fromhex("00010000000721030400010002")
        clock=Clock()
        calls=[]
        sockets=iter([ReceiveSocket([q[:7],q[7:],b""],clock),ReceiveSocket([reply],clock)])
        def connect(address,timeout):
            calls.append(address)
            return next(sockets)
        self.assertEqual(capture.receive("127.0.0.1",15002,self.root,duration=7,
                    connect=connect,monotonic=clock.monotonic,sleep=clock.sleep),0)
        rows=[json.loads(line) for p in self.root.glob("rx_*.jsonl") for line in p.read_text().splitlines()]
        self.assertEqual([bytes.fromhex(r["hex"]) for r in rows],[q[:7],q[7:],reply])
        self.assertEqual(rows[0]["connection_id"],rows[1]["connection_id"])
        self.assertNotEqual(rows[1]["connection_id"],rows[2]["connection_id"])
        self.assertTrue(all(r["direction"]=="bus_to_jostage" and r["length"]==len(bytes.fromhex(r["hex"])) for r in rows))
        self.assertEqual(calls,[("127.0.0.1",15002)]*2)
        status=json.loads((self.root/"status.json").read_text())
        self.assertEqual(status["connection"],"stopped")
        self.assertEqual(status["bytes_received"],len(q)+len(reply))
        self.assertEqual(status["tcp_chunks"],3)
        report=timing.analyze_frames(timing.parse_messages(self.root,with_session=True))
        self.assertEqual(report["frames"],2)
        self.assertEqual(report["read_reply_count"],0)

    def test_actual_loopback_peer_receives_no_payload(self):
        import socket
        import threading
        import time

        try:
            server=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            server.bind(("127.0.0.1",0))
        except OSError as exc:
            self.skipTest("local loopback is unavailable: "+type(exc).__name__)
        self.addCleanup(server.close)
        server.listen(1)
        server.settimeout(4)
        q=bytes.fromhex("000100000006210300040002")
        r=bytes.fromhex("00010000000721030400010002")
        observed=[]
        def serve():
            try:
                peer,_=server.accept()
                with peer:
                    peer.settimeout(4)
                    peer.sendall(q[:7])
                    time.sleep(.02)
                    peer.sendall(q[7:]+r)
                    observed.append(peer.recv(4096))
            except OSError as exc:
                observed.append(exc)
        worker=threading.Thread(target=serve,daemon=True)
        worker.start()
        self.assertEqual(capture.receive("127.0.0.1",server.getsockname()[1],
                         self.root,duration=1),0)
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(observed,[b""])
        report=timing.analyze_frames(timing.parse_messages(self.root))
        self.assertEqual(report["frames"],2)
        self.assertEqual(report["read_reply_count"],1)

    def test_arriving_bytes_are_not_discarded_by_idle_refresh(self):
        clock=Clock()
        class Delayed(ReceiveSocket):
            def recv(self,limit):
                self.clock.now+=180
                return super().recv(limit)
        capture.receive("127.0.0.1",15002,self.root,duration=182,
                        connect=lambda *a,**k:Delayed([b"abc",b""],clock),
                        monotonic=clock.monotonic,sleep=clock.sleep)
        rows=[json.loads(line) for p in self.root.glob("rx_*.jsonl") for line in p.read_text().splitlines()]
        self.assertEqual([r["hex"] for r in rows],["616263"])

    def test_existing_world_readable_root_and_status_symlink_refused(self):
        self.root.mkdir(mode=0o755)
        with self.assertRaises((ValueError,OSError)):
            with capture.CaptureDirectory(self.root):
                pass
        self.root.chmod(0o700)
        victim=Path(self.temp.name)/"other"
        victim.write_bytes(b"untouched")
        (self.root/"status.json").symlink_to(victim)
        with capture.CaptureDirectory(self.root) as out:
            with self.assertRaises((ValueError,OSError)):
                out.status({"connection":"connecting"})
        self.assertEqual(victim.read_bytes(),b"untouched")

    def test_existing_raw_symlink_stops_without_reconnect(self):
        self.root.mkdir(mode=0o700)
        victim=Path(self.temp.name)/"other"
        victim.write_bytes(b"untouched")
        filename=datetime.now(timezone.utc).strftime("rx_%Y-%m-%d.jsonl")
        (self.root/filename).symlink_to(victim)
        clock=Clock()
        calls=[]
        def connect(address,timeout):
            calls.append(address)
            return ReceiveSocket([b"abc"],clock)
        with self.assertRaises((ValueError,OSError)):
            capture.receive("127.0.0.1",15002,self.root,duration=10,
                            connect=connect,monotonic=clock.monotonic,sleep=clock.sleep)
        self.assertEqual(calls,[("127.0.0.1",15002)])
        self.assertEqual(victim.read_bytes(),b"untouched")

    def test_interrupted_journal_tail_cannot_consume_next_received_event(self):
        self.root.mkdir(mode=0o700)
        filename=datetime.now(timezone.utc).strftime("rx_%Y-%m-%d.jsonl")
        path=self.root/filename
        path.write_bytes(b'{"timestamp":')
        path.chmod(0o600)
        request=bytes.fromhex("000100000006210300040002")
        with capture.CaptureDirectory(self.root) as out:
            out.append(request,"a"*32)
        self.assertTrue(path.read_bytes().startswith(b'{"timestamp":\n'))
        rows=list(timing.parse_messages(self.root))
        self.assertEqual([row[1] for row in rows],[request])

    def test_one_capture_lock_and_private_files(self):
        with capture.CaptureDirectory(self.root) as out:
            out.status({"connection":"connecting"})
            with self.assertRaises((ValueError,OSError)):
                with capture.CaptureDirectory(self.root):
                    pass
        self.assertEqual((self.root/"status.json").stat().st_mode & 0o777,0o600)

    def test_no_modbus_transmit_methods(self):
        tree=ast.parse(Path(capture.__file__).read_text())
        forbidden={"send","sendall","sendto","sendmsg","sendfile"}
        self.assertFalse(any(isinstance(n,ast.Attribute) and n.attr in forbidden for n in ast.walk(tree)))


if __name__=="__main__":
    unittest.main()
