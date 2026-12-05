import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoControl.trends import summarize
from JoData.manifest_compare import compare
from JoEnergy.energy_quality import evaluate
from JoTasks.telemetry import event


class OfflineModules(unittest.TestCase):
    def test_energy_distinguishes_valid_zero_and_missing(self):
        fresh = {"available": True, "online": True, "fresh": True}
        zero = {**fresh, "power_w": 0.0, "phases": {x: {"power_w": 0.0} for x in "abc"}}
        good = evaluate({"house": zero, "ev": fresh, "lab": fresh})
        self.assertTrue(good["ok"])
        self.assertFalse(good["controls_affected"])
        self.assertEqual(evaluate({})["warning_count"], 3)
        self.assertEqual(evaluate({"house": zero, "ev": {**fresh, "fresh": False}, "lab": fresh})["issues"][0]["code"], "stale")

    def test_energy_detects_mismatch(self):
        fresh = {"available": True, "online": True, "fresh": True}
        house = {**fresh, "power_w": 200.0, "phases": {x: {"power_w": 0.0} for x in "abc"}}
        self.assertEqual(evaluate({"house": house, "ev": fresh, "lab": fresh})["issues"][0]["code"], "phase_mismatch")

    def test_trend_requires_comparable_runs(self):
        base = {"provenance": "measured", "git_revision": "a" * 40, "suite_signature": "example",
                "status": "done", "passed": 10, "failed": 0, "errors": 0, "skipped": 0, "id": "previous"}
        changed = {**base, "passed": 9, "failed": 1, "id": "current"}
        self.assertEqual(summarize([changed, base])["state"], "regression")
        self.assertEqual(summarize([{**changed, "suite_signature": "different"}, base])["state"], "incomparable")

    def test_task_telemetry_rejects_text_and_invalid_numbers(self):
        self.assertEqual(event("demo", "local", "done", {"passed": 3})["metrics"], {"passed": 3})
        for payload in ({"log": "example"}, {"cpu_percent": float("inf")}, {"passed": True}):
            with self.assertRaises(ValueError):
                event("demo", "local", "done", payload)

    def test_manifest_categories(self):
        a, b = [hashlib.sha256(x).hexdigest() for x in (b"example A", b"example B")]
        self.assertEqual(compare({"a": a, "b": a, "c": a}, {"a": a, "b": b, "d": b}), {
            "matching": ["a"], "mismatched": ["b"], "missing": ["c"], "extra": ["d"],
        })
        with self.assertRaises(ValueError):
            compare({"a": "not-a-digest"}, {})

    def test_jo_print_only_uses_temporary_input(self):
        checker = Path(__file__).resolve().parents[1] / "JoPrint" / "check_offline_gcode.py"
        with tempfile.TemporaryDirectory() as root:
            run = Path(root)
            output = run / "output"
            output.mkdir()
            (output / "result.json").write_text(json.dumps({"return_code": 0, "warnings": [], "strict_mode": True}))
            (run / "effective-settings.json").write_text(json.dumps({"seam_slope_type": "none"}))
            sample = output / "synthetic.gcode.disabled"
            sample.write_text("G21\nG90\nM83\nG1 X1 Y1 E0.01 F600\n")
            cmd = [sys.executable, str(checker), str(run)]
            self.assertEqual(subprocess.run(cmd, capture_output=True, check=False).returncode, 0)
            self.assertTrue(json.loads((run / "verification.json").read_text())["passed"])
            sample.write_text(sample.read_text() + "INVALID_TEST_COMMAND\n")
            self.assertNotEqual(subprocess.run(cmd, capture_output=True, check=False).returncode, 0)
            self.assertFalse(json.loads((run / "verification.json").read_text())["passed"])


if __name__ == "__main__":
    unittest.main()
