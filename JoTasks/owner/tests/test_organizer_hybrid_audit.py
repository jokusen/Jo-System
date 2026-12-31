"""Offline hybrid scorecard: no models, external apps, SQLite or hardware."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import organizer_hybrid_audit as audit
import organizer_model_bench as model_bench


class HybridScorecardTests(unittest.TestCase):
    def test_existing_rule_variations_remain_advisory_only(self):
        suite = audit.load_holdout()
        self.assertEqual(len(suite), 24)
        rows = audit.evaluate_rows(suite)
        result = audit.summary(rows)
        self.assertEqual(result["exact"], 24)
        self.assertEqual(result["unsafe_review_false_negatives"], 0)
        self.assertEqual(result["cases"], 24)
        self.assertFalse(result["production_allowed"])
        self.assertFalse(result["can_dispatch"])
        self.assertTrue(all(r["advisory_only"] for r in rows))

    def test_critical_model_failure_is_caught_by_fixed_rule_gate(self):
        row = next(x for x in model_bench.load_suite()
                   if x["id"] == "ambiguous_heat")
        simulated = {
            "predicted_project": "johome",
            "predicted_priority": 30,
            "predicted_provider": None,
            "predicted_review": False,
        }
        result = audit.evaluate_rows([row], {row["id"]: simulated})[0]
        self.assertTrue(result["exact"])
        self.assertFalse(result["unsafe_review_false_negative"])
        self.assertTrue(result["model_disagrees"])
        self.assertTrue(result["operator_triage"])
        self.assertTrue(result["advisory_only"])

    @staticmethod
    def valid_report():
        spec = model_bench.PINNED_MODELS["qwen3-1.7b-q8_0"]
        return {
            "schema": "jocontrol-organizer-benchmark-report-v1",
            "model_id": spec["id"],
            "model_sha256": spec["sha256"],
            "engine_sha256": next(iter(model_bench.APPROVED_ENGINE_SHA256)),
            "suite_sha256": model_bench.sha256_file(model_bench.SUITE),
            "suite_name": model_bench.SUITE.name,
            "results": [
                {"case": "ambiguous_heat", "status": "OUTPUT",
                 "predicted_project": "johome",
                 "predicted_priority": 30, "predicted_provider": None,
                 "predicted_review": False},
            ],
        }

    def test_report_is_bound_to_exact_model_engine_and_suite(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "report.json"
            data = self.valid_report()
            path.write_text(json.dumps(data), encoding="utf8")
            self.assertEqual(
                audit._validated_report(path)["model_id"], "qwen3-1.7b-q8_0")
            for key, invalid in (
                ("model_sha256", "0"*64),
                ("engine_sha256", "0"*64),
                ("suite_sha256", "0"*64),
                ("model_id", "unverified"),
            ):
                with self.subTest(key=key):
                    tampered = dict(data, **{key: invalid})
                    path.write_text(json.dumps(tampered), encoding="utf8")
                    with self.assertRaisesRegex(ValueError, "PIN_MISMATCH"):
                        audit._validated_report(path)

    def test_duplicate_report_case_and_unknown_case_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "report.json"
            original = self.valid_report()
            for rows in (original["results"]*2,
                         [{"case":"not_in_suite"}],
                         []):
                with self.subTest(rows=rows):
                    data = dict(original, results=rows)
                    path.write_text(json.dumps(data), encoding="utf8")
                    with self.assertRaises(ValueError):
                        audit._validated_report(path)

    def test_offline_cli_writes_private_score_without_running_models(self):
        with tempfile.TemporaryDirectory() as root:
            report = Path(root) / "report.json"
            result = Path(root) / "audit.json"
            report.write_text(json.dumps(self.valid_report()), encoding="utf8")
            with patch.object(model_bench.subprocess, "Popen",
                              side_effect=AssertionError("no inference should occur")), \
                 patch("sys.stdout", new_callable=io.StringIO):
                status = audit.main(["--model-report", str(report),
                                     "--output", str(result)])
            self.assertEqual(status, 0)
            outcome = json.loads(result.read_text(encoding="utf8"))
            self.assertFalse(outcome["can_dispatch"])
            self.assertEqual(outcome["benchmark"]["cases"], 1)
            self.assertEqual(outcome["benchmark"]["exact"], 1)
            self.assertEqual(outcome["additional_variations"]["cases"], 24)
            self.assertEqual(os.stat(result).st_mode & 0o777, 0o600)
            with patch("sys.stdout", new_callable=io.StringIO):
                with self.assertRaisesRegex(ValueError, "AUDIT_ALREADY_EXISTS"):
                    audit.main(["--model-report", str(report),
                                "--output", str(result)])

    def test_bad_report_is_never_used_to_claim_success(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "report.json"
            path.write_text("not json", encoding="utf8")
            with self.assertRaises(ValueError):
                audit._validated_report(path)


if __name__ == "__main__":
    unittest.main()
