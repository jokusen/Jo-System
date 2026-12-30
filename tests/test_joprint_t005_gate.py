#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""Regression tests for the conservative, static T005 command subset."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

VALID = """M73 P0 R1
;JOPRINT_START_BEGIN
G21
G90
M83
M104 S235
M140 S80
G28
M190 S80
M109 S235
M204 S60 R60
G1 Z5 F360
G1 X5 Y1 F2400
G1 Z.3 F360
G92 E0
G1 X45 E12.5 F300
;JOPRINT_START_END
G90
M83
M106 S0
;LAYER_CHANGE
; printing object screw.stl id:0 copy 0
G1 E-6 F2400
G1 Z.64 F360
G1 X100 Y100 F10800
G1 Z.24 F360
G1 E6 F3000
;TYPE:Outer wall
M204 S1250
G1 X110 E.3 F1200
G1 Y110 E.3
;LAYER_CHANGE
M140 S75
M204 S60
G1 Z.44 F360
;TYPE:Inner wall
G1 X100 E.3 F1200
; stop printing object screw.stl id:0 copy 0
G1 E-5.2 F2400
G1 X100 Y109 E-.8 F1200
;TYPE:Custom
;JOPRINT_END_BEGIN
M104 S0
M140 S0
M107
G90
M83
M204 S60
G1 Z9.44 F360
G1 X5 Y200 F2400
M400
M84
;JOPRINT_END_END
M73 P100 R0
"""

class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "JoPrint" / "check_t005_gcode.py"
        cls.gate_path = path
        cls.gate = None
        if path.exists():
            spec = importlib.util.spec_from_file_location("check_t005_gcode", path)
            cls.gate = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.gate)

    def check(self, text):
        self.assertIsNotNone(self.gate, "T005 static gate has not been implemented")
        return self.gate.check_text(text)

    def reject(self, text, reason):
        result = self.check(text)
        self.assertFalse(result["passed"], reason)
        self.assertTrue(result["errors"], reason)

    def test_valid_program_and_metrics(self):
        result = self.check(VALID)
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["layer_count"], 2)
        self.assertAlmostEqual(result["max_retraction_debt_mm"], 6)
        self.assertAlmostEqual(result["final_state"]["retraction_debt_mm"], 6)
        self.assertEqual(result["final_state"]["position_mm"], {"X": 5, "Y": 200, "Z": 9.44})
        self.assertLessEqual(result["peak_volumetric_rate_mm3_s"], 5.05)

    def test_reject_unsafe_mutations(self):
        mutations = {
            "nozzle hot": ("M104 S235", "M104 S236"),
            "bed hot": ("M140 S80", "M140 S81"),
            "blocking R hot": ("M109 S235", "M109 R260"),
            "ambiguous S R": ("M109 S235", "M109 S0 R235"),
            "missing blocking nozzle wait": ("M109 S235", "M104 S235"),
            "missing blocking bed wait": ("M190 S80", "M140 S80"),
            "cold prime": ("G1 X45 E12.5 F300", "M104 S0\nG1 X45 E12.5 F300"),
            "absolute E": ("M83\nM106 S0", "M82\nM106 S0"),
            "relative XYZ": ("M83\nM106 S0", "M83\nG91\nM106 S0"),
            "G90 resets E": ("M83\nM106 S0", "M83\nG90\nM106 S0"),
            "inch units": ("G21", "G20"),
            "unknown home": ("G28", ";G28"),
            "partial home": ("G28", "G28 X"),
            "home after print": ("M204 S1250", "G28\nM204 S1250"),
            "unknown retract acceleration": ("M204 S60 R60", "M204 S60"),
            "high retract acceleration": ("M204 S60 R60", "M204 S60 R1251"),
            "empty deposited layer": ("G1 X100 E.3 F1200", "G1 X100 F1200"),
            "unknown acceleration": ("M204 S60", ";acceleration omitted"),
            "unknown feed": ("G1 Z5 F360", "G1 Z5"),
            "overspeed XY": ("G1 X100 Y100 F10800", "G1 X100 Y100 F10801"),
            "overspeed Z": ("G1 Z.64 F360", "G1 Z.64 F361"),
            "overspeed E": ("G1 E6 F3000", "G1 E6 F3001"),
            "mixed overspeed Z": ("G1 X100 Y100 F10800", "G1 X100 Y100 Z205 F10800"),
            "bad acceleration": ("M204 S1250", "M204 S1251"),
            "arc": ("M204 S1250", "G2 X110 Y110 I1 J1"),
            "machine acceleration": ("M204 S1250", "M201 X100"),
            "machine speed": ("M204 S1250", "M203 X180"),
            "jerk": ("M204 S1250", "M205 X5"),
            "speed override": ("M204 S1250", "M220 S200"),
            "flow override": ("M204 S1250", "M221 S200"),
            "unknown parameter": ("M204 S1250", "M204 S1250 Q1"),
            "duplicate parameter": ("M204 S1250", "M204 S1250 S5"),
            "scientific notation": ("M204 S1250", "M204 S1e3"),
            "nan": ("M204 S1250", "M204 Snan"),
            "inf": ("M204 S1250", "M204 Sinf"),
            "bare token": ("M204 S1250", "M204 S1250 OOPS"),
            "checksum": ("M204 S1250", "M204 S1250*55"),
            "line number": ("M204 S1250", "N8 M204 S1250"),
            "coordinate reset": ("G92 E0", "G92 X0 E0"),
            "large prime": ("G1 X45 E12.5 F300", "G1 X45 E19.01 F300"),
            "fat prime": ("G1 X45 E12.5 F300", "G1 X45 E15 F300"),
            "volumetric overflow prime": ("G1 X45 E12.5 F300", "G1 X45 E12.5 F480"),
            "volumetric overflow object": ("G1 X110 E.3 F1200", "G1 X110 E3 F1200"),
            "large object E": ("G1 X110 E.3 F1200", "G1 X110 E6.01 F120"),
            "E only positive deposition": ("G1 X110 E.3 F1200", "G1 E.3 F1200"),
            "double retraction": ("G1 E-6 F2400", "G1 E-6 F2400\nG1 E-6 F2400"),
            "wipe debt": ("G1 X100 Y109 E-.8 F1200", "G1 X100 Y109 E-.802 F1200"),
            "inexact recovery": ("G1 E6 F3000", "G1 E5.9 F3000"),
            "deposition while retracted": ("G1 E6 F3000", "G1 X110 E6 F120"),
            "unknown role": (";TYPE:Outer wall", ";TYPE:Magic wall"),
            "custom role deposition": (";TYPE:Outer wall", ";TYPE:Custom"),
            "missing role": (";TYPE:Outer wall", ";role omitted"),
            "missing layer": (";LAYER_CHANGE", ";layer omitted"),
            "missing object": ("; printing object screw.stl id:0 copy 0", ";object omitted"),
            "no nozzle shutdown": ("M104 S0", ";shutdown omitted"),
            "no bed shutdown": ("M140 S0", ";shutdown omitted"),
            "no fan shutdown": ("M107", "M106 S100"),
            "no motor disable": ("M84", ";motor disable omitted"),
            "motion after motor disable": ("M84", "M84\nG1 X6 F100"),
            "end extrude": ("M400\nM84", "G1 E6 F2400\nM400\nM84"),
            "low clearance": ("G1 Z9.44 F360", "G1 Z5 F360"),
            "mixed park raises too late": ("G1 Z9.44 F360\nG1 X5 Y200 F2400", "G1 X5 Y200 Z9.44 F360"),
            "boundary park": ("G1 X5 Y200 F2400", "G1 X0 Y200 F2400"),
            "out of bounds": ("G1 X5 Y200 F2400", "G1 X211 Y200 F2400"),
            "negative Z": ("G1 Z9.44 F360", "G1 Z-1 F360"),
            "missing startup marker": (";JOPRINT_START_BEGIN", ";marker missing"),
            "missing ending marker": (";JOPRINT_END_END", ";marker missing"),
            "wrong marker order": (";JOPRINT_START_END", ";JOPRINT_END_END"),
            "duplicate marker": (";JOPRINT_START_END", ";JOPRINT_START_END\n;JOPRINT_START_END"),
            "final clearance lost": ("G1 X5 Y200 F2400", "G1 X5 Y200 F2400\nG1 Z1 F360"),
            "control newline": ("M83\nM106 S0", "G90\vM83\nM106 S0"),
            "unicode space": ("M204 S1250", "M204\u00a0S1250"),
            "command outside envelope": ("M73 P100 R0", "G1 X6 F100"),
        }
        for reason, (old, new) in mutations.items():
            with self.subTest(reason=reason):
                self.reject(VALID.replace(old, new), reason)

    def test_subnormal_feed_rejects_without_crash(self):
        feed = "." + "0" * 322 + "1"
        report = self.check(VALID.replace("G1 Z5 F360", f"G1 Z5 F{feed}"))
        self.assertFalse(report["passed"])
        json.dumps(report, allow_nan=False)

    def test_tiny_retraction_debt_cannot_be_ignored(self):
        text = VALID.replace("G1 E-6 F2400", "G1 E-.00005 F2400").replace("G1 E6 F3000", ";recovery omitted")
        self.reject(text, "deposition may not ignore a small outstanding retraction")

    def test_invalid_finite_numbers_remain_json_serializable(self):
        huge = "9" * 308
        text = VALID.replace("G1 E-6 F2400", f"G1 E-{huge} F2400\nG1 E-{huge} F2400")
        report = self.check(text)
        self.assertFalse(report["passed"])
        json.dumps(report, allow_nan=False)

    def test_mixed_axis_acceleration_limit(self):
        text = VALID.replace("G1 X110 E.3 F1200", "M204 S1250\nG1 X110 Z1.24 E.3 F600")
        report = self.check(text)
        self.assertFalse(report["passed"])
        self.assertTrue(any("Z component acceleration" in error for error in report["errors"]), report["errors"])

    def test_safe_R_temperatures(self):
        result = self.check(VALID.replace("M109 S235", "M109 R235").replace("M190 S80", "M190 R80"))
        self.assertTrue(result["passed"], result["errors"])

    def test_skirt_and_scarf_paths(self):
        skirt = VALID.replace("; printing object screw.stl id:0 copy 0\n", "").replace(";TYPE:Outer wall", ";TYPE:Skirt").replace(";TYPE:Inner wall", ";TYPE:Brim").replace("; stop printing object screw.stl id:0 copy 0\n", "")
        self.assertTrue(self.check(skirt)["passed"], self.check(skirt)["errors"])
        scarf = VALID.replace("G1 X110 E.3 F1200", "G1 X110 Z.25 E.3 F1200")
        self.assertTrue(self.check(scarf)["passed"], self.check(scarf)["errors"])

    def test_G90_followed_by_M83_is_valid(self):
        text = VALID.replace("M83\nM106 S0", "M83\nG90\nM83\nM106 S0")
        self.assertTrue(self.check(text)["passed"], self.check(text)["errors"])

    def test_embedded_control_in_comment_is_rejected(self):
        self.reject(VALID.replace("G1 X110 E.3 F1200", "G1 X110 E.3 F1200 ; harmless\rM104 S260"),
                    "ambiguous embedded CR may be an executable line boundary")

    def test_cli_report_cannot_overwrite_existing_input(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "fixture.gcode.disabled"
            source.write_text(VALID)
            run = subprocess.run([sys.executable, str(self.gate_path), str(source),
                                  "--output", str(source)], capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(source.read_text(), VALID)

    def test_cli_json_report_and_failure_status(self):
        self.assertIsNotNone(self.gate)
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "fixture.gcode.disabled"
            report = Path(td) / "report.json"
            source.write_text(VALID)
            good = subprocess.run([sys.executable, str(self.gate_path), str(source), "--output", str(report)], capture_output=True, text=True)
            self.assertEqual(good.returncode, 0, good.stderr + good.stdout)
            self.assertTrue(json.loads(good.stdout)["passed"])
            self.assertEqual(json.loads(report.read_text()), json.loads(good.stdout))
            source.write_text(VALID.replace("M109 S235", "M109 R260"))
            bad = subprocess.run([sys.executable, str(self.gate_path), str(source)], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 1)
            self.assertFalse(json.loads(bad.stdout)["passed"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
