"""Fixed original ideal models, not electrical or hardware qualification."""
import ctypes.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
AVAILABLE=bool(ctypes.util.find_library("ngspice"))

class ImportTest(unittest.TestCase):
    def test_import_neither_simulates_nor_writes(self):
        with tempfile.TemporaryDirectory() as d:
            env=dict(os.environ,PYTHONPATH=str(ROOT),PYTHONDONTWRITEBYTECODE="1")
            r=subprocess.run([sys.executable,"-c",
                 "import JoMeasure.spice.spice_pcb01, JoMeasure.spice.spice_partial"],cwd=d,env=env,capture_output=True,text=True,timeout=10)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(list(Path(d).iterdir()),[])

@unittest.skipUnless(AVAILABLE or os.environ.get("JO_MEASURE_REQUIRE_SPICE")=="1","ngspice shared library absent")
class SpiceTests(unittest.TestCase):
    def call(self,module,output,optimized=False):
        cmd=[sys.executable]+(["-O"] if optimized else [])+["-B","-m","JoMeasure.spice."+module,"--output",str(output)]
        return subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True,timeout=20)

    def test_pcb01_all_cases_and_formula(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/"pcb01.json"
            r=self.call("spice_pcb01",dest,True)
            self.assertEqual(r.returncode,0,r.stderr)
            obj=json.loads(dest.read_text())
            self.assertEqual(obj["load_cases"],75)
            self.assertEqual(obj["open_calibrations"],15)
            self.assertEqual(len(obj["results"]),75)
            combinations=set()
            for row in obj["results"]:
                rt,zr,zl,load=(row[k] for k in ("series_ohm","adc_r_ohm","adc_l_ohm","dut_ohm"))
                combinations.add((rt,zr,zl,load))
                expected=load*(1+27/(rt+910*zl/(910+zl)))
                self.assertAlmostEqual(row["z_measured_ohm"],expected,places=6)
                self.assertGreater(row["points"],30)
            self.assertEqual(len(combinations),75)

    def test_partial_four_models(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/"partial.json"
            r=self.call("spice_partial",dest,True)
            self.assertEqual(r.returncode,0,r.stderr)
            obj=json.loads(dest.read_text())
            self.assertEqual(set(obj),{"PCB02","PCB03","PCB04","PCB05"})
            self.assertEqual(len(obj["PCB02"]["cases"]),8)
            self.assertEqual(len(obj["PCB03"]["cases"]),2)
            for k in ("PCB02","PCB03"):
                for case in obj[k]["cases"]:
                    self.assertLess(abs(case["20Hz_relative_db"]),.1)
            self.assertTrue(1<obj["PCB04"]["both_filter_caps_below_1V_s"]<2)
            self.assertTrue(20<obj["PCB05"]["18V_step_to_threshold_ms"]<50)
            self.assertLess(obj["PCB05"]["10Hz_12Vpeak_residual_V_input_referred"],.8)

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/"report.json"
            dest.write_bytes(b"existing")
            for module in ("spice_pcb01","spice_partial"):
                r=self.call(module,dest)
                self.assertNotEqual(r.returncode,0)
                self.assertEqual(dest.read_bytes(),b"existing")

    def test_missing_vector_rejected(self):
        # C pointers must not be dereferenced if the vector was not returned.
        from JoMeasure.spice.shared import Spice, SpiceError
        s=Spice()
        s.run("resistor example",["V1 a 0 AC 1","R1 a 0 1000"],"ac dec 10 10 40000")
        with self.assertRaises(SpiceError):
            s.vector("missing_vector",complex_values=True)

if __name__=="__main__":
    unittest.main()
