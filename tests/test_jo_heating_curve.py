
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree

from JoHome import heating_curve as curve


class HeatingCurveTests(unittest.TestCase):
    def reference(self):
        return {"status": "historical_menu_record_unverified", "recorded_on": "2000-01-01",
                "points": [{"outdoor_c": -10, "flow_target_c": 50},
                           {"outdoor_c": 10, "flow_target_c": 30}]}

    def test_interpolation_only_within_documented_endpoints(self):
        r = curve.compare(self.reference(), 2, [-11, -10, 0, 10, 11])
        self.assertEqual([(p["historical_c"], p["preview_c"]) for p in r["points"]],
                         [(None, None), (50, 52), (40, 42), (30, 32), (None, None)])
        self.assertFalse(r["control_authorized"])
        self.assertFalse(r["live_curve_verified"])

    def test_invalid_reference(self):
        for bad in (None, True, float("nan"), 10**1000, "50", -1000):
            r = self.reference()
            r["points"][0]["flow_target_c"] = bad
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(ValueError):
                curve.compare(r, 0, [0])
        r = self.reference()
        r["points"][1]["outdoor_c"] = -10
        with self.assertRaises(ValueError):
            curve.compare(r, 0, [0])

    def test_invalid_shift_or_sample(self):
        for bad in (True, float("inf"), 99, "1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                curve.compare(self.reference(), bad, [0])
        with self.assertRaises(ValueError):
            curve.compare(self.reference(), 0, [float("nan")])

    def test_plot_only_documented_interval(self):
        report = curve.compare(self.reference(), -2, [-12, 0, 20])
        svg = ElementTree.fromstring(curve.plot(report))
        paths = svg.findall("{http://www.w3.org/2000/svg}path")
        self.assertEqual(len(paths), 2)
        self.assertEqual(paths[0].get("d").split()[0], paths[1].get("d").split()[0])
        self.assertEqual(paths[1].get("stroke-dasharray"), "7 5")
        self.assertNotIn("nan", curve.plot(report).lower())

    def test_cli_and_invalid_json(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "curve.json"
            p.write_text(json.dumps(self.reference()))
            run = subprocess.run([sys.executable, "-B", "-m", "JoHome.heating_curve",
                                  str(p), "--shift-k", "2"], text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("Historisch", run.stdout)
            self.assertIn("Keine Steuerung", run.stdout)
            self.assertNotIn("<script", run.stdout.lower())
            p.write_text('{"status":"x","status":"y"}')
            run = subprocess.run([sys.executable, "-B", "-m", "JoHome.heating_curve",
                                  str(p)], text=True, capture_output=True)
            self.assertEqual(run.returncode, 2)
            self.assertEqual(run.stdout, "")


if __name__ == "__main__":
    unittest.main()
