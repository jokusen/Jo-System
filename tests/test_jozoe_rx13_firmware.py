"""Run the actual RX13 native C++ suite, with disposable hardware stubs."""
import pathlib
import subprocess
import shutil
import sys
import tempfile
import unittest

ROOT=pathlib.Path(__file__).resolve().parents[1]/"JoZoe-RDKS/firmware/rx13"
NATIVE=ROOT/"tools/tests"

class RX13NativeFirmwareTests(unittest.TestCase):
    def test_existing_native_suite(self):
        result=subprocess.run([sys.executable,"-B","-m","unittest","discover",
                               "-s",str(NATIVE),"-v"],text=True,capture_output=True,timeout=120)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertRegex(result.stderr,r"Ran [1-9]\d* tests")
        self.assertIn("test_reboots_crc_capacity_and_provisioning",result.stderr)
        self.assertIn("test_disabled_start_keeps_rx12_spi",result.stderr)

    def test_priority_replay_with_synthetic_sensor_ids(self):
        with tempfile.TemporaryDirectory() as d:
            exe=pathlib.Path(d)/"replay"
            headers=pathlib.Path(d)/"public_headers";headers.mkdir()
            shutil.copyfile(ROOT/"src/JoRDKSPriority.h",headers/"JoRDKSPriority.h")
            subprocess.run(["g++","-std=c++17","-Wall","-Wextra","-Werror",
                            "-I"+str(NATIVE/"native_stubs"),"-I"+str(headers),
                            str(NATIVE/"replay_rx12_priority.cpp"),"-o",str(exe)],
                           check=True,timeout=40)
            lines=[f"{t} Renault-0435R {sensor} 245.33 13 -65 c0"
                   for t in (0,1000,60000)
                   for sensor in ("010101","020202","030303","040404")]
            lines.append("60001 Renault-0435R 050505 245.33 13 -65 c0")
            result=subprocess.run([str(exe)],input="\n".join(lines)+"\n",text=True,
                                  capture_output=True,check=True,timeout=20)
            self.assertEqual(len([s for s in result.stdout.splitlines() if s.startswith("sample ")]),8)
            self.assertIn("accepted 2 2 2 2 limited 4 unknown 1 invalid 0",result.stdout)
