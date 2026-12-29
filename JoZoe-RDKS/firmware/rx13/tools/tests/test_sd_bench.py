import pathlib, subprocess, tempfile, unittest
from source_fixture import copy_headers
ROOT=pathlib.Path(__file__).resolve().parents[2]
class SdBenchTest(unittest.TestCase):
    def test_native_sd_bench(self):
        with tempfile.TemporaryDirectory() as d:
            exe=pathlib.Path(d)/"test"
            headers=copy_headers(pathlib.Path(d)/"public_headers")
            subprocess.run(["g++","-std=c++17","-Wall","-Wextra","-Werror",
                "-I"+str(ROOT/"tools/tests/native_stubs"),"-I"+str(headers),
                str(ROOT/"tools/tests/test_native_sd_bench.cpp"),"-o",str(exe)],check=True,timeout=40)
            r=subprocess.run([str(exe),d],check=True,capture_output=True,text=True,timeout=20)
            self.assertIn("PASS native SD bench",r.stdout)
