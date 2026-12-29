"""Integrity checks, not a substitute for the separately executed upstream EOS test."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

ENERGY = Path(__file__).resolve().parents[1] / "JoEnergy"

class JoEnergySourceArchives(unittest.TestCase):
    def test_exact_eos_test_and_launcher(self):
        p = ENERGY / "eos_wintertest"
        m = json.loads((p / "SOURCE_MANIFEST.json").read_text())
        self.assertEqual(m["upstream_commit"],"81a34c3bb412625f64dadb24d32a9016d3422b3a")
        for record in m["published"]:
            with self.subTest(path=record["path"]):
                actual=sha256((p / record["path"]).read_bytes()).hexdigest()
                self.assertEqual(actual,record["published_sha256"])
                if record["path"].endswith(".py"):
                    self.assertEqual(actual,record["original_sha256"])

    def test_actual_eos_stress_result_is_kept_distinct_from_nominal(self):
        report=(ENERGY / "eos_wintertest/verification_2026-12-29.txt").read_text()
        self.assertIn("NOMINAL min_c=20.0000",report)
        self.assertIn("STRESS min_c=13.9950",report)
        self.assertIn("10 passed",report)

    def test_normalizer_source_provenance(self):
        m=json.loads((ENERGY / "HIFLOW_SOURCE_MANIFEST.json").read_text())
        self.assertEqual(sha256((ENERGY / "hiflow_normalizer.py").read_bytes()).hexdigest(),m["published_sha256"])
