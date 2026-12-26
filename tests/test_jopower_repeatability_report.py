import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoPower.repeatability_report import report_repeatability


def input_data():
    point = {"level_pct": 10, "values_w": [.8, .9, .85], "mean_w": .85,
             "span_w": .1, "confirmation_span_limit_w": .35,
             "confirmed_repeatability": True}
    summary = {"schema": "jopower-repeatability/v1",
               "runs": ["r1", "r2", "r3"],
               "fixtures": {"fixture-a": [point]}}
    metadata = {"fixture_profiles": {"fixture-a": "spotone_11"},
                "source": {"source_id": "example-meter", "domain": "JOLAB_POWER",
                           "backend": "shelly_switch", "device_id": "example-device",
                           "channel_id": "switch:0", "read_only": True}}
    return summary, metadata


def analyze(summary, metadata):
    raw = json.dumps(summary).encode()
    return report_repeatability(raw, metadata)


class RepeatabilityTests(unittest.TestCase):
    def test_existing_summary_shape_recomputed_not_physical_proof(self):
        s, m = input_data()
        raw = json.dumps(s).encode()
        r = report_repeatability(raw, m)
        self.assertEqual(r["summary_sha256"], "sha256:"+hashlib.sha256(raw).hexdigest())
        self.assertEqual(r["curve_scope"], "incremental_shared_meter")
        self.assertFalse(r["physical_confirmation_verified"])
        self.assertFalse(r["true_inrush_measured"])
        self.assertFalse(r["profile_identity_verified"])
        self.assertEqual(r["run_count"], 3)
        p = r["fixtures"]["fixture-a"]["points"][0]
        self.assertAlmostEqual(p["mean_w"], .85)
        self.assertAlmostEqual(p["span_w"], .1)
        self.assertTrue(p["repeatability_recomputed"])
        self.assertNotIn("physically_confirmed", p)

    def test_two_fixtures_same_profile_not_overwritten(self):
        s, m = input_data()
        s["fixtures"]["fixture-b"] = copy.deepcopy(s["fixtures"]["fixture-a"])
        m["fixture_profiles"]["fixture-b"] = "spotone_11"
        r = analyze(s, m)
        self.assertEqual(set(r["fixtures"]), {"fixture-a", "fixture-b"})
        self.assertNotEqual(r["fixtures"]["fixture-a"]["candidate_id"],
                            r["fixtures"]["fixture-b"]["candidate_id"])

    def test_confirmation_must_be_boolean_true(self):
        for flag in (False, "false", 1, None):
            s, m = input_data()
            s["fixtures"]["fixture-a"][0]["confirmed_repeatability"] = flag
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                analyze(s, m)

    def test_recomputes_stats_and_span_even_if_declared_confirmed(self):
        for changes in ({"values_w":[1,2,3], "mean_w":2, "span_w":2},
                        {"mean_w":90}, {"span_w":0}, {"confirmation_span_limit_w":99}):
            s, m = input_data()
            s["fixtures"]["fixture-a"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                analyze(s, m)

    def test_reject_duplicate_runs_levels_and_missing_samples(self):
        for case in ("runs", "levels", "samples", "bool", "negative_level"):
            s, m = input_data()
            point = s["fixtures"]["fixture-a"][0]
            if case == "runs": s["runs"] = ["r1", "r1", "r2"]
            if case == "levels": s["fixtures"]["fixture-a"].append(copy.deepcopy(point))
            if case == "samples": point["values_w"] = [.8, .9]
            if case == "bool": point["values_w"] = [True, .9, .85]
            if case == "negative_level": point["level_pct"] = -1
            with self.subTest(case=case), self.assertRaises(ValueError):
                analyze(s, m)

    def test_only_explicit_readonly_lab_source(self):
        for changes in ({"domain":"HOUSE_MAIN"}, {"read_only":False},
                        {"read_only":"true"}, {"domain":"HEMS"}):
            s, m = input_data()
            m["source"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                analyze(s, m)

    def test_zero_level_alone_is_not_curve(self):
        s, m = input_data()
        s["fixtures"]["fixture-a"][0]["level_pct"] = 0
        with self.assertRaises(ValueError):
            analyze(s, m)

    def test_cli_is_readonly_and_rejects_duplicate_keys(self):
        s, m = input_data()
        with tempfile.TemporaryDirectory() as root:
            a = Path(root) / "summary.json"
            b = Path(root) / "metadata.json"
            a.write_text(json.dumps(s)); b.write_text(json.dumps(m))
            before = (a.read_bytes(), b.read_bytes())
            cmd = [sys.executable, "-B", "-m", "JoPower.repeatability_report", str(a), str(b)]
            result = subprocess.run(cmd, capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout)["run_count"], 3)
            self.assertEqual(before, (a.read_bytes(), b.read_bytes()))
            self.assertEqual(set(Path(root).iterdir()), {a,b})
            a.write_text('{"schema":"jopower-repeatability/v1","runs":[],"runs":[]}')
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)

if __name__ == "__main__":
    unittest.main()
