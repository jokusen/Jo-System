# SPDX-License-Identifier: EUPL-1.2
"""Read-only synthetic noise/exposure/gradient benchmark security and replay."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from JoLight.optical import optical_stress_benchmark as stress
from JoLight.optical import synthetic_optical_sources as synth


SHA = "a" * 40


@unittest.skipUnless(stress.cv2 is not None and synth.cv2 is not None,
                     "OpenCV needed only for optical stress diagnostics")
class OpticalStressBenchmarkTests(unittest.TestCase):
    def test_no_noise_is_identity_and_disturbances_are_deterministic(self):
        source, _ = synth.frame_for("single", synth.SCENES[0][1], "both")
        copy = source.copy()
        self.assertTrue(np.array_equal(
            source, stress.perturb(source, "clean", "single", "both")))
        self.assertTrue(np.array_equal(source, copy))
        for case in stress.CASES:
            with self.subTest(case=case):
                a = stress.perturb(source, case, "single", "both")
                b = stress.perturb(source, case, "single", "both")
                self.assertTrue(np.array_equal(a, b))
                self.assertEqual(a.shape, source.shape)
                self.assertEqual(a.dtype, np.uint8)
                self.assertTrue(np.array_equal(source, copy))
        with self.assertRaises(ValueError):
            stress.perturb(source, "unknown_noise", "single", "both")
        with self.assertRaises(ValueError):
            stress.perturb(source[:, :-1], "clean", "single", "both")

    def test_clean_anchor_and_noise_failures_are_explicit_not_confirmed(self):
        with tempfile.TemporaryDirectory(prefix="jolight-stress-anchor-") as temp:
            data = Path(temp) / "synthetic"
            synth.build_dataset(data, SHA)
            before = (data / "labels.json").read_bytes()
            cases = ("clean", "sensor_noise_8", "gradient_12")
            result = stress.evaluate_dataset(data, cases)
            self.assertEqual(result, stress.evaluate_dataset(data, cases))
            self.assertTrue(result["synthetic_only"])
            self.assertFalse(result["physical_fixture_identity_verified"])
            self.assertFalse(result["fixture_knowledge_eligible"])
            self.assertFalse(result["camera_metadata_verified"])
            self.assertEqual(result["hardware_action"], "NONE")
            self.assertEqual(result["scene_count"], 8)
            rows = {r["case"]: r for r in result["stress_cases"]}
            clean = rows["clean"]["totals"]
            self.assertEqual(clean["matched_regions"], 21)
            self.assertEqual(clean["missed_regions"], 1)
            self.assertEqual(clean["false_regions"], 0)
            self.assertEqual(clean["naive_source_count_mismatches"], 3)
            self.assertGreater(rows["sensor_noise_8"]["totals"]["false_regions"], 0)
            self.assertGreater(rows["sensor_noise_8"]["totals"]["control_false_regions"], 0)
            self.assertIn("false_optical_regions",
                          rows["sensor_noise_8"]["diagnostic_risk_flags"])
            self.assertIn("false_regions_in_no_source_control",
                          rows["sensor_noise_8"]["diagnostic_risk_flags"])
            self.assertIn("false_optical_regions",
                          rows["gradient_12"]["diagnostic_risk_flags"])
            overlap = next(row for row in rows["clean"]["scenes"]
                           if row["scene"] == "overlap_two")
            self.assertEqual(overlap["candidate_probe_relations"],
                             ["ambiguous_overlap"])
            for c in result["stress_cases"]:
                for scene in c["scenes"]:
                    self.assertFalse(scene["physical_identity_verified"])
            self.assertEqual((data / "labels.json").read_bytes(), before)
            # No result is written to or beside the private input dataset.
            self.assertFalse((data / "stress_report.json").exists())
            out = Path(temp) / "separate"
            dest = stress.write_report(result, out, data)
            self.assertEqual(json.loads(dest.read_text()), result)
            with self.assertRaises(ValueError):
                stress.write_report(result, out, data)
            with self.assertRaises(ValueError):
                stress.write_report(result, data / "hidden-output", data)

    def test_independent_noise_replicates_are_deterministic_and_compare_both_modes(self):
        source,_=synth.frame_for("single",synth.SCENES[0][1],"both")
        original=stress.perturb(source,"sensor_noise_8","single","both",replicate=0)
        first=stress.perturb(source,"sensor_noise_8","single","both",replicate=1)
        second=stress.perturb(source,"sensor_noise_8","single","both",replicate=2)
        self.assertTrue(np.array_equal(first,stress.perturb(
            source,"sensor_noise_8","single","both",replicate=1)))
        self.assertFalse(np.array_equal(original,first))
        self.assertFalse(np.array_equal(first,second))
        with self.assertRaisesRegex(ValueError,"replicate"):
            stress.perturb(source,"sensor_noise_8","single","both",replicate=True)
        with self.assertRaisesRegex(ValueError,"replicate"):
            stress.perturb(source,"sensor_noise_8","single","both",replicate=16)
        with tempfile.TemporaryDirectory(prefix="jolight-multiseed-") as temp:
            data=Path(temp)/"source"
            synth.build_dataset(data,SHA)
            cases=("clean","sensor_noise_8","gradient_12")
            report=stress.evaluate_replicates(data,count=2,cases=cases)
            self.assertEqual(report,stress.evaluate_replicates(data,count=2,cases=cases))
            self.assertTrue(report["synthetic_only"])
            self.assertFalse(report["fixture_knowledge_eligible"])
            self.assertFalse(report["physical_fixture_identity_verified"])
            self.assertEqual(report["hardware_action"],"NONE")
            self.assertTrue(report["no_per_case_recall_regression"])
            self.assertEqual(report["replicates"],2)
            self.assertEqual(len(report["paired"]),2)
            self.assertLess(report["aggregates"]["noise_verified"]["false_regions"],
                            report["aggregates"]["baseline"]["false_regions"])
            for replicate in report["paired"]:
                for condition in replicate["cases"]:
                    self.assertEqual(condition["regressions"]["new_misses"],0)
                    self.assertEqual(condition["regressions"]["new_false_regions"],0)
            self.assertFalse((data/"stress_report.json").exists())
            with self.assertRaisesRegex(ValueError,"replicate count"):
                stress.evaluate_replicates(data,count=1,cases=cases)
            with self.assertRaisesRegex(ValueError,"replicate"):
                stress.evaluate_dataset(data,cases,replicate=True)

    def test_invalid_labels_and_tampered_images_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="jolight-stress-bad-") as temp:
            data = Path(temp) / "source"
            synth.build_dataset(data, SHA)
            labels_file = data / "labels.json"
            original = labels_file.read_text()
            labels = json.loads(original)
            labels["fixture_knowledge_eligible"] = True
            labels_file.write_text(synth.canonical_json(labels))
            with self.assertRaisesRegex(ValueError, "non-synthetic"):
                stress.evaluate_dataset(data, ("clean",))
            labels_file.write_text(original)
            picture = data / labels["scenes"][0]["frames"][0]["file"]
            picture.write_bytes(b"not a jpeg or png anymore")
            with self.assertRaisesRegex(ValueError, "checksum"):
                stress.evaluate_dataset(data, ("clean",))

    def test_invalid_case_and_source_tree_output_rejected(self):
        with tempfile.TemporaryDirectory(prefix="jolight-stress-args-") as temp:
            data = Path(temp) / "source"
            synth.build_dataset(data, SHA)
            with self.assertRaisesRegex(ValueError, "stress cases"):
                stress.evaluate_dataset(data, ("clean", "clean"))
            with self.assertRaisesRegex(ValueError, "stress cases"):
                stress.evaluate_dataset(data, ("unknown",))
            report = {"synthetic_only": True}
            repo = Path(stress.__file__).resolve().parents[2]
            with self.assertRaisesRegex(ValueError, "outside"):
                stress.write_report(report, repo / "generated-stress", data)
            self.assertFalse((repo / "generated-stress").exists())


if __name__ == "__main__":
    unittest.main()
