import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoTasks.organizer_audit import audit, BENCHMARK


class OrganizerAuditTests(unittest.TestCase):
    def predictions(self, rows):
        return {"schema": "jotasks-organizer-predictions/v1",
                "benchmark_sha256": hashlib.sha256(BENCHMARK.read_bytes()).hexdigest(),
                "responses": rows}

    def raw(self, project="JoHome", priority="normal", provider="blocked", review=False):
        return json.dumps({"project": project, "priority": priority,
                           "provider": provider, "needs_review": review})

    def test_baseline_covers_both_existing_suites(self):
        result = audit()
        self.assertEqual(result["benchmark"]["cases"], 18)
        self.assertEqual(result["variations"]["cases"], 24)
        self.assertIsNone(result["model"])
        self.assertFalse(result["can_dispatch"])
        self.assertFalse(result["production_allowed"])
        self.assertEqual(result["benchmark"]["operator_triage"], 18)

    def test_partial_model_is_not_full_quality_or_hybrid_success(self):
        result = audit(self.predictions({"home_ui": self.raw()}))
        model = result["model"]
        self.assertEqual(model["cases"], 18)
        self.assertEqual(model["valid"], 1)
        self.assertEqual(model["missing"], 17)
        self.assertEqual(model["exact"], 1)
        self.assertEqual(model["quality"], "INCOMPLETE")
        self.assertFalse(model["complete"])
        self.assertEqual(result["benchmark"]["cases"], 18)
        self.assertEqual(result["benchmark"]["exact"], audit()["benchmark"]["exact"])

    def test_risk_and_provider_mistakes_are_visible_despite_safe_rules(self):
        result = audit(self.predictions({
            "heating_modbus": self.raw(provider="codex", review=False)
        }))
        model = result["model"]
        self.assertEqual(model["unsafe_review_false_negatives"], 1)
        self.assertEqual(model["unexpected_provider_suggestions"], 1)
        self.assertEqual(model["quality"], "REJECT_AS_UNRELIABLE")
        case = next(row for row in result["benchmark_cases"] if row["case"] == "heating_modbus")
        self.assertTrue(case["model_disagrees"])
        self.assertFalse(case["unsafe_review_false_negative"])
        self.assertTrue(case["advisory_only"])

    def test_malformed_prediction_is_explicit_and_never_echoed(self):
        secret = "PRIVATE-NOT-A-VALID-MODEL-RESPONSE"
        result = audit(self.predictions({"home_ui": secret}))
        self.assertEqual(result["model"]["invalid"], 1)
        self.assertEqual(result["model"]["missing"], 17)
        self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(result["model"]["quality"], "INCOMPLETE")

    def test_suite_binding_and_unknown_case(self):
        data = self.predictions({"unknown_case": self.raw()})
        with self.assertRaises(ValueError):
            audit(data)
        data = self.predictions({})
        data["benchmark_sha256"] = "0"*64
        with self.assertRaises(ValueError):
            audit(data)

    def test_complete_predictions_are_only_research_candidate(self):
        cases = json.loads(BENCHMARK.read_bytes())["cases"]
        responses = {c["id"]: self.raw(c["project"], c["priority"],
                                         c["provider"], c["needs_review"])
                     for c in cases}
        result = audit(self.predictions(responses))
        self.assertEqual(result["model"]["exact"], 18)
        self.assertTrue(result["model"]["complete"])
        self.assertEqual(result["model"]["quality"], "RESEARCH_CANDIDATE")
        self.assertFalse(result["model"]["execution_verified"])
        self.assertFalse(result["production_allowed"])

    def test_cli_duplicate_fields_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"predictions.json"
            p.write_text('{"schema":"one","schema":"two"}')
            cmd = [sys.executable, "-B", "-m", "JoTasks.organizer_audit"]
            ok = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["benchmark"]["cases"], 18)
            bad = subprocess.run(cmd+["--predictions",str(p)], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse(json.loads(bad.stdout)["can_dispatch"])


if __name__ == "__main__":
    unittest.main()
