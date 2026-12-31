"""Fixed native transport contract; tests never contact provider or read credentials."""
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
import antigravity_native as native

class NativeTests(unittest.TestCase):
    def test_exact_connect_allowlist(self):
        for host in native.HOSTS:
            self.assertEqual(native.authority(f"CONNECT {host}:443 HTTP/1.1".encode()),host)
        for value in (b"GET / HTTP/1.1",b"CONNECT 127.0.0.1:443 HTTP/1.1",
                      b"CONNECT example.com:443 HTTP/1.1",
                      b"CONNECT oauth2.googleapis.com:80 HTTP/1.1",
                      b"CONNECT oauth2.googleapis.com.example.org:443 HTTP/1.1",
                      b"CONNECT OAUTH2.GOOGLEAPIS.COM:443 HTTP/1.1"):
            with self.assertRaises(ValueError):native.authority(value)

    def test_reject_any_private_resolution(self):
        public=(socket.AF_INET,socket.SOCK_STREAM,6,"",("8.8.8.8",443))
        private=(socket.AF_INET,socket.SOCK_STREAM,6,"",("192.0.2.10",443))
        with patch.object(native.socket,"getaddrinfo",return_value=[public,private]):
            with self.assertRaisesRegex(ValueError,"NONPUBLIC_DESTINATION"):
                native.destination("oauth2.googleapis.com")
        with patch.object(native.socket,"getaddrinfo",return_value=[public]):
            self.assertEqual(native.destination("oauth2.googleapis.com"),public)
        with patch.object(native.socket,"getaddrinfo") as resolve:
            with self.assertRaises(ValueError):native.destination("example.com")
            resolve.assert_not_called()

    def test_exact_private_home_no_host_mount_and_no_model_command(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);binary=root/"agy";state=root/"state";relay=root/"relay"
            binary.write_bytes(b"synthetic executable");binary.chmod(0o700)
            state.mkdir(mode=0o700);relay.mkdir(mode=0o700)
            self.assertEqual(native.verify_binary(binary,native.hashlib.sha256(binary.read_bytes()).hexdigest()),binary)
            with self.assertRaisesRegex(ValueError,"BINARY_CHANGED"):
                native.verify_binary(binary,"0"*64)
            self.assertEqual(native.private_directory(state),state)
            command=native.command(binary,state,relay,"status",["login","--status"])
            for flag in ("--unshare-all","--disable-userns","--cap-drop","--clearenv","--remount-ro"):
                self.assertIn(flag,command)
            self.assertNotIn("--share-net",command)
            self.assertNotIn(str(Path.home()),command[:command.index(native.DRIVER)])
            self.assertEqual(command[-2:],["login","--status"])
            for op,args in (("generate",["-p","x"]),("status",["-p","x"]),("probe",["login"])):
                with self.assertRaises(ValueError):native.command(binary,state,relay,op,args)
            state.chmod(0o755)
            with self.assertRaises(ValueError):native.private_directory(state)

    def test_local_login_refuses_nonterminal(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);binary=root/"agy";binary.write_bytes(b"x");binary.chmod(0o700)
            pin=native.hashlib.sha256(b"x").hexdigest()
            with patch.object(native.sys.stdin,"isatty",return_value=False), \
                 patch.object(native.subprocess,"run") as launch:
                with self.assertRaisesRegex(ValueError,"LOCAL_TERMINAL_REQUIRED"):
                    native.invoke(binary,pin,root,"login")
                launch.assert_not_called()

if __name__=="__main__":unittest.main()
