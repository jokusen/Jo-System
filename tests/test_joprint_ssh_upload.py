# SPDX-License-Identifier: EUPL-1.2
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from JoPrint import joprint_ssh_receiver as receiver
from JoPrint import joprint_ssh_upload as client
from JoPrint import joprint_upload as approval

DATA=b"; test file only\nM400\n"
NAME="synthetic_fixture.gcode"
DIGEST=hashlib.sha256(DATA).hexdigest()

def packet(data=DATA, **changes):
    h={"name":NAME,"size":len(data),"sha256":hashlib.sha256(data).hexdigest(),"schema":1}
    h.update(changes)
    return json.dumps(h).encode()+b"\n"+data

class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
    def accept(self, p):
        return receiver.receive(io.BytesIO(p),self.root)
    def test_complete_and_readback(self):
        r=self.accept(packet())
        self.assertEqual(r["sha256"],DIGEST)
        self.assertIs(r["print_started"],False)
        self.assertEqual((self.root/NAME).read_bytes(),DATA)
        self.assertEqual(list(self.root.iterdir()),[self.root/NAME])
        self.assertEqual((self.root/NAME).stat().st_mode&0o777,0o600)
    def test_duplicate_never_overwrites(self):
        self.accept(packet())
        with self.assertRaisesRegex(receiver.Refused,"file_exists"):
            self.accept(packet(b"; different\n"))
        self.assertEqual((self.root/NAME).read_bytes(),DATA)
        self.assertEqual(len(list(self.root.iterdir())),1)
    def test_atomic_concurrent(self):
        barrier=threading.Barrier(2)
        def run(data):
            barrier.wait(timeout=5)
            try:
                self.accept(packet(data))
                return data
            except receiver.Refused as e:
                return str(e)
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(run,[DATA,b"; concurrent\n"]))
        self.assertEqual(result.count("file_exists"),1)
        self.assertIn((self.root/NAME).read_bytes(),result)
        self.assertEqual(len(list(self.root.iterdir())),1)
    def test_existing_symlink_not_overwritten(self):
        original=self.root/"original";original.write_bytes(b"keep")
        (self.root/NAME).symlink_to(original)
        with self.assertRaisesRegex(receiver.Refused,"file_exists"):
            self.accept(packet())
        self.assertEqual(original.read_bytes(),b"keep")
    def test_invalid_names(self):
        for name in ["../x.gcode","/x.gcode","x..gcode","x.disabled.gcode","x_CANDIDATE.gcode","x.gcode\n","ä.gcode",".x.gcode"]:
            with self.subTest(name=name),self.assertRaises(receiver.Refused):
                self.accept(packet(name=name))
        self.assertEqual(list(self.root.iterdir()),[])
    def test_bad_size(self):
        for n in [0,-1,receiver.MAX_FILE+1,True,3,200]:
            with self.subTest(size=n),self.assertRaises(receiver.Refused):
                self.accept(packet(size=n))
        self.assertEqual(list(self.root.iterdir()),[])
    def test_bad_hash(self):
        with self.assertRaisesRegex(receiver.Refused,"integrity_failed"):
            self.accept(packet(sha256="0"*64))
    def test_blocked_content(self):
        with self.assertRaisesRegex(receiver.Refused,"integrity_failed"):
            self.accept(packet(b"; NOT PRINT RELEASED\nM400\n"))
    def test_malformed_header(self):
        for payload in [b"{}",b"a"*1025+b"\n",b'{"schema":1,"schema":1}\n',b"[]\n",packet()+b"x"]:
            with self.subTest(payload=payload[:20]),self.assertRaises(receiver.Refused):
                self.accept(payload)
        self.assertEqual(list(self.root.iterdir()),[])
    def test_unsafe_dir(self):
        other=self.root/"linked";other.symlink_to(self.root)
        with self.assertRaises(receiver.Refused):
            receiver.receive(io.BytesIO(packet()),other)
        self.root.chmod(0o777)
        with self.assertRaises(receiver.Refused):
            self.accept(packet())
    def test_forced_command_denies_shell(self):
        script=Path(receiver.__file__)
        env=dict(os.environ,SSH_ORIGINAL_COMMAND="sh")
        p=subprocess.run([sys.executable,"-I",str(script),str(self.root)],input=b"",capture_output=True,env=env)
        self.assertEqual(p.returncode,2)
        self.assertEqual(json.loads(p.stdout)["reason"],"command_denied")
        self.assertEqual(list(self.root.iterdir()),[])
    def test_subprocess_probe_and_upload(self):
        script=Path(receiver.__file__)
        for cmd,payload,expected in [("joprint-probe-v1",b"","ready"),("joprint-upload-v1",packet(),"stored")]:
            p=subprocess.run([sys.executable,"-I",str(script),str(self.root)],input=payload,capture_output=True,env=dict(os.environ,SSH_ORIGINAL_COMMAND=cmd))
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual(json.loads(p.stdout)["result"],expected)
        self.assertEqual((self.root/NAME).read_bytes(),DATA)

class ClientTests(unittest.TestCase):
    def setUp(self):
        self.approved=approval.ApprovedFile(NAME,DIGEST,DATA)
    def test_wire_and_receipt(self):
        def fake(cmd,payload):
            self.assertEqual(cmd,"joprint-upload-v1")
            h,data=receiver.read_request(io.BytesIO(payload))
            self.assertEqual(data,DATA)
            return {"result":"stored",**h,"print_started":False}
        self.assertEqual(client.send(self.approved,fake)["sha256"],DIGEST)
    def test_wrong_receipt(self):
        for changes in [{"print_started":True},{"sha256":"0"*64},{"result":"ready"},{"schema":True},{"extra":1}]:
            def fake(cmd,payload):
                h,_=receiver.read_request(io.BytesIO(payload))
                r={"result":"stored",**h,"print_started":False};r.update(changes);return r
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                client.send(self.approved,fake)
    def test_invalid_release_no_transport(self):
        bad=approval.ApprovedFile(NAME,"0"*64,DATA)
        def fake(*args):
            self.fail("network should not be reached")
        with self.assertRaises(approval.UploadError):
            client.send(bad,fake)
    def test_unknown_command_refused(self):
        with self.assertRaises(ValueError):
            client.ssh_args("sh", destination="fixture@printer.example.invalid", key=Path("unused"), known_hosts=Path("unused"))
    def test_untrusted_or_missing_pin(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);key=root/"key";key.write_text("test");key.chmod(0o600)
            with self.assertRaises(OSError):
                client.ssh_args("joprint-probe-v1", destination="fixture@printer.example.invalid",
                                key=key, known_hosts=root/"known")
    def test_explicit_origin_and_pinned_key_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            key=root/"key"; key.write_text("test"); key.chmod(0o600)
            known=root/"known"; known.write_text("fixture"); known.chmod(0o600)
            for dest in ("-oProxyCommand=x", "root@printer.example.invalid", "fixture@-host",
                         "fixture@printer.example.invalid;sh", "fixture@printer.example.invalid\n"):
                with self.subTest(dest=dest),self.assertRaises(ValueError):
                    client.ssh_args("joprint-probe-v1", destination=dest, key=key, known_hosts=known)
            args=client.ssh_args("joprint-probe-v1", destination="fixture@printer.example.invalid",
                                 key=key, known_hosts=known)
            self.assertIn("StrictHostKeyChecking=yes",args)
            self.assertIn("IdentityAgent=none",args)
            self.assertEqual(args[-2:],["fixture@printer.example.invalid","joprint-probe-v1"])
    def test_no_default_network_transport(self):
        with patch.object(client.subprocess,"Popen") as process:
            with self.assertRaises(ValueError):
                client.send(self.approved)
            process.assert_not_called()
    def test_receipt_output_limit(self):
        # A local dummy child, not SSH or any real device.
        with self.assertRaises(ValueError):
            client._bounded_exchange([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'x'*4096)"], b"")
    def test_bounded_exchange_roundtrip(self):
        reply=client._bounded_exchange([sys.executable, "-c",
            "import sys; sys.stdin.buffer.read(); print('{\"result\":\"dummy\"}')"], b"data")
        self.assertEqual(reply, {"result":"dummy"})
