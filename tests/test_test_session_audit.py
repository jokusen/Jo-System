import copy
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest

from test_jolight_test_profiles import raw_profile
from JoLight.test_profiles import parse_test_profile
from JoLight.test_session_audit import inspect_session, inspect_folder


def session():
    return {"schema": "jolight.test-session/v1", "session_id": "test-example",
            "profile_id": "example", "profile_version": 1,
            "state": "complete", "result": "pass", "authorized": False,
            "history": ["idle", "precheck", "wait_for_session_auth", "wait_for_devices",
                        "camera_check", "dmx_check", "patch_verify", "fixture_sanity",
                        "fixture_tests", "group_tests", "autonomous_learning", "safe_dark",
                        "report", "complete"],
            "started_at": "2026-01-01T00:00:00Z", "ended_at": "2026-01-01T00:01:00Z",
            "patch_snapshot": [{"fixture_id": "example-device", "name": "private name",
                                "enabled": True}], "errors": [],
            "output": {"backend": "null", "universe": 1},
            "scope_audit": {"allow_real_output": False}}


def files():
    return {"fixtures": {"fixtures": [{"fixture_id": "example-device", "status": "pass"}]},
            "groups": {"status": "simulated"}, "learning": {"status": "not_run"},
            "errors": {"errors": []}}


def profile():
    return parse_test_profile(raw_profile())


class SessionAuditTests(unittest.TestCase):
    def test_completed_simulation_not_physical_evidence(self):
        raw, reports = session(), files()
        before = copy.deepcopy((raw, reports))
        result = inspect_session(profile(), raw, reports)
        self.assertEqual(result["observed_level"], "pass")
        self.assertTrue(result["recorded_results_consistent"])
        self.assertEqual(result["output_kind"], "reported_simulation")
        self.assertFalse(result["physical_test_verified"])
        self.assertFalse(result["execution_authorized"])
        self.assertNotIn("private name", json.dumps(result))
        self.assertEqual((raw, reports), before)

    def test_incomplete_fixture_coverage_not_pass(self):
        reports = files()
        reports["fixtures"]["fixtures"] = []
        result = inspect_session(profile(), session(), reports)
        self.assertEqual(result["missing_fixture_count"], 1)
        self.assertFalse(result["recorded_results_consistent"])
        self.assertIsNone(result["observed_level"])

    def test_duplicate_or_foreign_fixture_rejected(self):
        for rows in [[{"fixture_id":"example-device","status":"pass"}]*2,
                     [{"fixture_id":"foreign","status":"pass"}]]:
            reports = files()
            reports["fixtures"]["fixtures"] = rows
            result = inspect_session(profile(), session(), reports)
            self.assertFalse(result["recorded_results_consistent"])

    def test_failed_required_group_or_learning_changes_aggregate(self):
        for kind in ("groups","learning"):
            data = raw_profile()
            data["tests"]["autonomous_learning"] = True
            reports = files()
            reports["learning"] = {"status":"simulated"}
            reports[kind] = {"status":"failed"}
            result = inspect_session(parse_test_profile(data), session(), reports)
            self.assertEqual(result["observed_level"], "fail")
            self.assertIn("RESULT_DISAGREES", result["issues"])

    def test_required_not_run_and_fixture_skip_are_not_pass(self):
        reports = files()
        reports["groups"] = {"status":"not_run"}
        reports["fixtures"]["fixtures"][0]["status"] = "skipped"
        result = inspect_session(profile(), session(), reports)
        self.assertFalse(result["recorded_results_consistent"])
        self.assertNotEqual(result["observed_level"], "pass")

    def test_terminal_history_and_authorization_contradictions(self):
        raw = session()
        raw["history"].remove("safe_dark")
        raw["authorized"] = True
        result = inspect_session(profile(), raw, files())
        self.assertIn("TERMINAL_AUTHORIZATION_RECORDED", result["issues"])
        self.assertIn("COMPLETE_HISTORY_INCOMPLETE", result["issues"])
        self.assertFalse(result["recorded_results_consistent"])

    def test_complete_repeated_stage_and_wrong_universe_are_not_consistent(self):
        raw = session()
        raw["history"].insert(4, "fixture_tests")
        raw["output"]["universe"] = 2
        report = inspect_session(profile(), raw, files())
        self.assertIn("COMPLETE_HISTORY_INCOMPLETE", report["issues"])
        self.assertIn("OUTPUT_UNIVERSE_MISMATCH", report["issues"])

    def test_interrupted_and_safety_abort_stay_distinct(self):
        raw = session()
        raw.update(state="failed_safe", result="safety_abort", history=["idle","precheck","failed_safe"])
        result = inspect_session(profile(), raw, {})
        self.assertEqual(result["reported_result"], "safety_abort")
        self.assertIsNone(result["observed_level"])
        self.assertFalse(result["recorded_results_consistent"])

    def test_profile_identity_and_errors_must_match(self):
        raw = session()
        raw["profile_id"] = "other"
        raw["errors"] = ["private error"]
        result = inspect_session(profile(), raw, files())
        self.assertIn("PROFILE_IDENTITY_MISMATCH", result["issues"])
        self.assertIn("ERROR_REPORT_DISAGREES", result["issues"])
        self.assertNotIn("private error", json.dumps(result))

    def test_cli_reads_only_fixed_files_and_preserves_input(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            p = root/"profile.json"
            p.write_text(json.dumps(raw_profile()))
            (root/"session.json").write_text(json.dumps(session()))
            for k, v in files().items():
                (root/(k+".json")).write_text(json.dumps(v))
            before = {x.name:x.read_bytes() for x in root.iterdir()}
            cmd = [sys.executable,"-B","-m","JoLight.test_session_audit",str(p),str(root)]
            result = subprocess.run(cmd, check=True, capture_output=True,text=True)
            self.assertTrue(json.loads(result.stdout)["recorded_results_consistent"])
            self.assertEqual(before,{x.name:x.read_bytes() for x in root.iterdir()})
            (root/"fixtures.json").unlink()
            self.assertFalse(inspect_folder(profile(),root)["recorded_results_consistent"])
