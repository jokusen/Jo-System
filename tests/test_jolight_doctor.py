import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from JoLight import doctor


class DoctorTests(unittest.TestCase):
    def test_default_checks_are_real_and_hardware_free(self):
        report = doctor.run_check()
        self.assertTrue(report["offline_checks_passed"])
        self.assertFalse(report["hardware_verified"])
        self.assertFalse(report["execution_authorized"])
        self.assertEqual(report["checks"]["artnet_roundtrip"]["packet_bytes"], 530)
        self.assertEqual(report["checks"]["virtual_dark_frame"]["channels"], 512)
        self.assertEqual(report["checks"]["private_setup"]["status"], "not_requested")
        self.assertEqual(report["checks"]["reference_library"]["recipes"], 14)

    def test_packet_failure_does_not_stop_other_checks(self):
        with patch("JoLight.artdmx.build_packet", return_value=bytes(530)):
            report = doctor.run_check()
        self.assertFalse(report["offline_checks_passed"])
        self.assertEqual(report["checks"]["artnet_roundtrip"]["status"], "failed")
        self.assertEqual(report["checks"]["virtual_projection"]["status"], "passed")

    def test_presence_is_never_operational_proof(self):
        with patch("JoLight.doctor.find_spec", return_value=object()):
            result = doctor.run_check(strict=True)
        self.assertTrue(result["dependency_presence_passed"])
        self.assertTrue(all(x["status"] == "discoverable" for x in result["dependencies"].values()))
        self.assertTrue(all(x["runtime_verified"] is False for x in result["dependencies"].values()))
        self.assertFalse(result["hardware_verified"])

    def test_missing_dependencies_are_warning_default_strict_failure(self):
        with patch("JoLight.doctor.find_spec", return_value=None):
            loose = doctor.run_check()
            strict = doctor.run_check(strict=True)
        self.assertTrue(loose["success"])
        self.assertFalse(strict["success"])
        self.assertFalse(strict["dependency_presence_passed"])

    def test_probe_exception_is_unknown_not_discoverable(self):
        with patch("JoLight.doctor.find_spec", side_effect=ValueError("private path")):
            result = doctor.run_check(strict=True)
        self.assertFalse(result["success"])
        self.assertNotIn("private path", json.dumps(result))
        self.assertTrue(all(x["status"] == "unknown" for x in result["dependencies"].values()))

    def test_private_setup_reports_counts_only(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d)/"local.json"
            payload = {"patch":{"fixtures":[{"name":"secret fixture","profile":"spotone_11","address":1}]},
                       "room":{"fixtures":[],"zones":[]}}
            target.write_text(json.dumps(payload))
            result = doctor.run_check(setup=target)
            self.assertTrue(result["success"])
            self.assertEqual(result["checks"]["private_setup"]["enabled_fixtures"],1)
            self.assertNotIn("secret fixture",json.dumps(result))
            payload["patch"]["fixtures"].append({"name":"other","profile":"washq_14","address":2})
            target.write_text(json.dumps(payload))
            result = doctor.run_check(setup=target)
            self.assertFalse(result["success"])
            self.assertEqual(result["checks"]["private_setup"]["status"],"failed")

    def test_empty_patch_is_not_success(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d)/"local.json"
            target.write_text('{"patch":{"fixtures":[]},"room":{"fixtures":[],"zones":[]}}')
            self.assertFalse(doctor.run_check(setup=target)["success"])

    def test_reference_recipe_missing_preset_fails(self):
        from JoLight.recipes import RecipeLibrary, Recipe
        broken=RecipeLibrary({}, {}, [Recipe("example","Dinner",(),(),color="absent")])
        with patch("JoLight.recipes.RecipeLibrary.from_root", return_value=broken):
            result=doctor.run_check()
        self.assertEqual(result["checks"]["reference_library"]["status"],"failed")
