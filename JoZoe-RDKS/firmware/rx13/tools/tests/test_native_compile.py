"""Compile and run the actual RX11 C++ Store with fake filesystem hardware."""
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from source_fixture import copy_headers

ROOT = pathlib.Path(__file__).resolve().parents[2]
STUB = pathlib.Path(__file__).resolve().parent / "native_stubs"
SOURCE = pathlib.Path(__file__).resolve().parent / "test_native_flightlog.cpp"

class NativeCxxFlightLogTest(unittest.TestCase):
    def test_reboots_crc_capacity_and_provisioning(self):
        compiler = shutil.which("g++")
        if not compiler:
            self.fail("Required g++ compiler missing")
        with tempfile.TemporaryDirectory(prefix="jozoe-cxx-test-") as temp:
            exe = pathlib.Path(temp) / "native_test"
            headers = copy_headers(pathlib.Path(temp) / "public_headers")
            command = [
                compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                "-I" + str(STUB), "-I" + str(headers),
                str(SOURCE), "-o", str(exe)
            ]
            built = subprocess.run(
                command, text=True, capture_output=True, timeout=40)
            self.assertEqual(built.returncode, 0, built.stderr)
            checked = subprocess.run(
                [str(exe), temp], text=True, capture_output=True, timeout=20)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertIn("PASS native SPIFFS", checked.stdout)
