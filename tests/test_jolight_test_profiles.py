import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from JoLight.setup_model import SetupDocument
from JoLight.test_profiles import parse_test_profile, preview

def raw_profile():
    return {
        "schema": "jolight.test-profile/v1", "profile_id": "example", "version": 1,
        "fixtures": {"include": "all", "exclude_profiles": ["hz200_2"]},
        "cameras": {"required_roles": ["calcam"], "allow_degraded": False},
        "output": {"backend": "configured", "universe": 1, "require_central_output": True},
        "safety": {"safe_dimmer_percent": 5, "initial_pan_tilt_offset_deg": 0},
        "power": {"backend": "none"},
        "tests": {"movement": False, "autonomous_learning": False},
    }

def setup():
    return {"patch": {"fixtures": [
        {"name": "Demo A", "profile": "superfly_5", "address": 1},
        {"name": "Demo B", "profile": "spotone_11", "address": 6, "enabled": False},
        {"name": "Demo C", "profile": "hz200_2", "address": 20},
    ]}, "room": {"fixtures": [], "zones": []}}

class ProfileTests(unittest.TestCase):
    def test_selects_enabled_and_excludes_explicit_profiles(self):
        raw = setup()
        p = parse_test_profile(raw_profile())
        result = preview(p, SetupDocument(raw["patch"], raw["room"]))
        self.assertEqual(result["requested_fixture_names"], ["Demo A"])
        self.assertEqual(result["excluded"], [
            {"name": "Demo B", "reason": "disabled"},
            {"name": "Demo C", "reason": "excluded_profile"}])
        self.assertNotIn("movement", result["requested_tests"])
        self.assertEqual(result["required_camera_roles"], ["calcam"])
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["physical_setup_verified"])

    def test_strict_booleans_and_numbers(self):
        for section, key, value in [
            ("tests", "movement", "false"), ("cameras", "allow_degraded", 0),
            ("output", "universe", True), ("safety", "safe_dimmer_percent", 5.9),
            ("safety", "initial_pan_tilt_offset_deg", float("nan")),
            ("fixtures", "exclude_profiles", "hz200_2"),
            ("cameras", "required_roles", ["calcam", "calcam"]),
            ("tests", "typo", True),
        ]:
            with self.subTest(section=section,key=key), self.assertRaises(ValueError):
                data = raw_profile()
                data[section][key] = value
                parse_test_profile(data)
        for version in [True, 1.0, 2]:
            with self.assertRaises(ValueError):
                parse_test_profile(dict(raw_profile(), version=version))

    def test_no_power_or_other_universe(self):
        for section, key, value in [
            ("power", "backend", "shelly"),
            ("output", "backend", "artnet"),
            ("output", "universe", 2),
            ("safety", "safe_dimmer_percent", 11),
        ]:
            data = raw_profile()
            data[section][key] = value
            with self.assertRaises(ValueError):
                parse_test_profile(data)

    def test_empty_selection_and_hazer_not_automatically_approved(self):
        raw = setup()
        data = raw_profile()
        data["fixtures"]["exclude_profiles"] = ["superfly_5", "hz200_2"]
        result = preview(parse_test_profile(data), SetupDocument(raw["patch"], raw["room"]))
        self.assertIn("PATCH_SELECTION_EMPTY", result["issues"])
        data["fixtures"]["exclude_profiles"] = []
        result = preview(parse_test_profile(data), SetupDocument(raw["patch"], raw["room"]))
        self.assertIn("HAZER_REQUIRES_MANUAL_REVIEW", result["issues"])
        self.assertFalse(result["execution_authorized"])

    def test_setup_validation_rejects_even_excluded_channel_conflict(self):
        raw = setup()
        raw["patch"]["fixtures"][2]["address"] = 5
        with self.assertRaises(ValueError):
            preview(parse_test_profile(raw_profile()), SetupDocument(raw["patch"], raw["room"]))

    def test_unknown_exclusion_is_not_silently_ignored(self):
        data = raw_profile()
        data["fixtures"]["exclude_profiles"] = ["not-a-bundled-profile"]
        raw = setup()
        with self.assertRaises(ValueError):
            preview(parse_test_profile(data), SetupDocument(raw["patch"], raw["room"]))

    def test_cli_no_disk_changes_and_duplicate_json_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)/"profile.json"
            snapshot = Path(tmp)/"setup.json"
            profile.write_text(json.dumps(raw_profile()))
            snapshot.write_text(json.dumps(setup()))
            before = [p.read_bytes() for p in (profile, snapshot)]
            cmd = [sys.executable, "-B", "-m", "JoLight.test_profiles", str(profile), str(snapshot)]
            r = subprocess.run(cmd, check=True, capture_output=True, text=True)
            self.assertEqual(json.loads(r.stdout)["requested_fixture_names"], ["Demo A"])
            self.assertEqual(before, [p.read_bytes() for p in (profile, snapshot)])
            self.assertEqual(set(Path(tmp).iterdir()), {profile,snapshot})
            profile.write_text('{"schema":"jolight.test-profile/v1","schema":"other"}')
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode,2)

if __name__ == "__main__":
    unittest.main()
