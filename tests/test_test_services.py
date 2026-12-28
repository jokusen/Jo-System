import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_jolight_test_profiles import raw_profile, setup
from JoLight.setup_model import SetupDocument
from JoLight.test_profiles import parse_test_profile
from JoLight.test_services import inspect_services


def snapshot():
    return {"build": {"version": "example", "commit_sha": "a" * 40, "dirty": False},
            "output_backend_name": "example-backend", "output_enabled": True,
            "camera_status": {"calcam": {"connected": True, "private_address": "never echo"}}}


def inspect(profile=None, state=None, raw=None):
    raw = setup() if raw is None else raw
    return inspect_services(parse_test_profile(raw_profile() if profile is None else profile),
                            SetupDocument(raw["patch"], raw["room"]),
                            snapshot() if state is None else state)


class ServiceReadinessTests(unittest.TestCase):
    def states(self, report):
        return {r["name"]: r["state"] for r in report["checks"]}

    def test_complete_copied_snapshot(self):
        raw = snapshot()
        before = copy.deepcopy(raw)
        report = inspect(state=raw)
        self.assertTrue(report["snapshot_checks_ok"])
        self.assertEqual(self.states(report)["camera:calcam"], "CAMERA_READY")
        self.assertFalse(report["physical_setup_verified"])
        self.assertFalse(report["execution_authorized"])
        self.assertNotIn("never echo", json.dumps(report))
        self.assertEqual(raw, before)

    def test_false_string_is_not_connected_or_armed(self):
        state = snapshot()
        state["output_enabled"] = "false"
        state["camera_status"]["calcam"]["connected"] = "false"
        report = inspect(state=state)
        self.assertFalse(report["snapshot_checks_ok"])
        self.assertEqual(self.states(report)["camera:calcam"], "CAMERA_STATUS_INVALID")
        self.assertEqual(self.states(report)["central_output"], "OUTPUT_STATUS_INVALID")

    def test_missing_is_distinct_from_disconnected(self):
        report = inspect(state={})
        self.assertEqual(self.states(report)["camera:calcam"], "CAMERA_STATUS_UNKNOWN")
        state = snapshot()
        state["camera_status"]["calcam"]["connected"] = False
        self.assertEqual(self.states(inspect(state=state))["camera:calcam"], "CAMERA_MISSING")

    def test_explicit_null_camera_status_is_invalid_not_absent(self):
        state = snapshot()
        state["camera_status"] = None
        self.assertEqual(self.states(inspect(state=state))["camera:calcam"], "CAMERA_STATUS_INVALID")

    def test_untrusted_build_identifiers_do_not_pass(self):
        for value in ["unknown", "bad", "a" * 39, True]:
            state = snapshot()
            state["build"]["commit_sha"] = value
            self.assertEqual(self.states(inspect(state=state))["build"], "BUILD_UNKNOWN")
        state = snapshot()
        state["build"]["dirty"] = True
        self.assertEqual(self.states(inspect(state=state))["build"], "BUILD_DIRTY")

    def test_empty_fixture_selection_fails_static_preflight(self):
        p = raw_profile()
        p["fixtures"]["exclude_profiles"] = ["superfly_5", "hz200_2"]
        report = inspect(profile=p)
        self.assertEqual(self.states(report)["profile"], "PROFILE_INVALID")
        self.assertFalse(report["snapshot_checks_ok"])

    def test_all_required_roles_reported_even_degraded(self):
        p = raw_profile()
        p["cameras"] = {"required_roles": ["calcam", "kicam_left"], "allow_degraded": True}
        report = inspect(profile=p)
        self.assertFalse(report["snapshot_checks_ok"])
        self.assertEqual(self.states(report)["camera:kicam_left"], "CAMERA_STATUS_UNKNOWN")

    def test_output_not_required_is_not_claimed_armed(self):
        p = raw_profile()
        p["output"]["require_central_output"] = False
        state = snapshot()
        state.pop("output_enabled")
        report = inspect(profile=p,state=state)
        self.assertEqual(self.states(report)["central_output"], "OUTPUT_NOT_REQUIRED")
        self.assertFalse(report["execution_authorized"])

    def test_cli_no_mutation(self):
        with tempfile.TemporaryDirectory() as d:
            paths = [Path(d)/name for name in ("profile.json", "setup.json", "status.json")]
            for p, raw in zip(paths, (raw_profile(), setup(), snapshot())):
                p.write_text(json.dumps(raw))
            before = [p.read_bytes() for p in paths]
            call = [sys.executable, "-B", "-m", "JoLight.test_services", *map(str, paths)]
            process = subprocess.run(call, capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(process.stdout)["snapshot_checks_ok"])
            self.assertEqual(before,[p.read_bytes() for p in paths])
            self.assertEqual(set(Path(d).iterdir()), set(paths))
            paths[-1].write_text('{"output_enabled":true,"output_enabled":false}')
            self.assertEqual(subprocess.run(call,capture_output=True).returncode,2)
