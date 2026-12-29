import pathlib
import subprocess
import tempfile
import unittest
from source_fixture import copy_headers

ROOT=pathlib.Path(__file__).resolve().parents[2]

class UnconfiguredSensors(unittest.TestCase):
    def test_no_local_ids_does_not_accept_priority_samples(self):
        with tempfile.TemporaryDirectory() as d:
            cpp=pathlib.Path(d)/"check.cpp"
            exe=pathlib.Path(d)/"check"
            headers=copy_headers(pathlib.Path(d)/"public_headers")
            cpp.write_text("""#include "JoRDKSPriority.h"
#include <cassert>
int main() {
  using namespace JoRDKSPriority;
  assert(!configured());
  assert(known("Renault-0435R","010101")==-1);
  assert(known("Renault-0435R","000000")==-1);
  Sample sample{};
  assert(!makeSample(0,240.f,12.f,-75.f,"c0",sample));
}
""")
            subprocess.run(["g++","-std=c++17","-Wall","-Wextra","-Werror",
                            "-I"+str(headers),str(cpp),"-o",str(exe)],check=True,timeout=40)
            subprocess.run([str(exe)],check=True,timeout=20)
