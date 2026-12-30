# SPDX-License-Identifier: EUPL-1.2
"""Deterministic oracle-labelled optical region benchmark; no real cameras."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from JoLight.optical import synthetic_optical_sources as synth


SHA = "a" * 40


@unittest.skipUnless(synth.cv2 is not None, "OpenCV required for offline PNG benchmark")
class SyntheticOpticalBenchmarkTests(unittest.TestCase):
    def test_deterministic_datasets_have_no_real_fixture_provenance(self):
        with tempfile.TemporaryDirectory(prefix="optical-fixture-a-") as a, \
             tempfile.TemporaryDirectory(prefix="optical-fixture-b-") as b:
            one = Path(a) / "dataset"
            two = Path(b) / "dataset"
            first = synth.build_dataset(one, SHA)
            second = synth.build_dataset(two, SHA)
            self.assertEqual(first, second)
            self.assertTrue(first["synthetic"])
            self.assertFalse(first["fixture_knowledge_eligible"])
            self.assertFalse(first["camera_metadata_verified"])
            self.assertEqual(len(first["scenes"]), 8)
            for scene in first["scenes"]:
                self.assertEqual(len(scene["frames"]), 5)
                for frame in scene["frames"]:
                    img_one = one / frame["file"]
                    img_two = two / frame["file"]
                    self.assertEqual(img_one.read_bytes(), img_two.read_bytes())
                    self.assertEqual(
                        hashlib.sha256(img_one.read_bytes()).hexdigest(),
                        frame["sha256"])
                    for region in frame["optical_region_labels"]:
                        self.assertIn(region["source_id"], scene["physical_source_ids_oracle"])
                        self.assertIn(region["optical_role"], {"direct", "reflection"})
                        self.assertEqual(region["note"],
                                         "synthetic oracle label, not a real fixture identity")
            self.assertEqual((one / "labels.json").read_bytes(),
                             (two / "labels.json").read_bytes())
            with self.assertRaises(FileExistsError):
                synth.build_dataset(one, SHA)

    def test_labeled_probes_disprove_counting_regions_as_sources(self):
        with tempfile.TemporaryDirectory(prefix="optical-source-count-") as temp:
            data = Path(temp) / "data"
            synth.build_dataset(data, SHA)
            report = synth.benchmark_dataset(data)
            cases = {row["scene"]: row for row in report["scenes"]}
            self.assertEqual(report["source_commit"], SHA)
            self.assertTrue(report["synthetic_only"])
            self.assertFalse(report["fixture_knowledge_eligible"])
            self.assertFalse(report["physical_fixture_attribution_verified"])
            self.assertEqual(report["totals"], {
                "true_positive_regions": 21,
                "false_positive_regions": 0,
                "missed_regions": 1,
                "false_positives_in_control": 0,
                "naive_simultaneous_count_mismatches": 3,
                "independent_probe_count_mismatches": 0,
                "ambiguous_simultaneous_regions": 1,
            })
            reflected = cases["single_reflection"]
            self.assertEqual((reflected["oracle_source_count"],
                              reflected["naive_simultaneous_regions"],
                              reflected["synthetic_independent_probe_responses"]), (1, 2, 1))
            overlap = cases["overlap_two"]
            self.assertEqual((overlap["oracle_source_count"],
                              overlap["naive_simultaneous_regions"],
                              overlap["synthetic_independent_probe_responses"]), (2, 1, 2))
            self.assertEqual(cases["two_plus_reflection"]["naive_simultaneous_regions"], 3)
            self.assertEqual(cases["small_aperture"]["states"]["a_only"]["missed"], 0)
            self.assertEqual(cases["small_aperture"]["states"]["both"]["matched"], 1)
            self.assertEqual(cases["single_reflection"]["candidate_region_associations"][0]["candidate_relation"],
                             "responds_to_probe_a")
            self.assertEqual([row["candidate_relation"] for row in
                              cases["single_reflection"]["candidate_region_associations"]],
                             ["responds_to_probe_a", "responds_to_probe_a"])
            self.assertEqual(sorted(row["candidate_relation"] for row in
                                    cases["two_sources"]["candidate_region_associations"]),
                             ["responds_to_probe_a", "responds_to_probe_b"])
            self.assertEqual([row["candidate_relation"] for row in
                              cases["overlap_two"]["candidate_region_associations"]],
                             ["ambiguous_overlap"])
            self.assertEqual(cases["overlap_two"]["states"]["both"]["missed"], 1)
            for scene in cases.values():
                for association in scene["candidate_region_associations"]:
                    self.assertFalse(association["real_fixture_identity_verified"])
            self.assertEqual(cases["exposure_only"]["states"]["control"]["regions_found"], 0)
            self.assertEqual(cases["hot_pixel_only"]["states"]["control"]["regions_found"], 0)

    def test_checksum_and_path_tampering_are_rejected(self):
        with tempfile.TemporaryDirectory(prefix="optical-tampering-") as temp:
            root = Path(temp) / "data"
            synth.build_dataset(root, SHA)
            labels = json.loads((root / "labels.json").read_text())
            image = root / labels["scenes"][0]["frames"][0]["file"]
            image.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "tampered"):
                synth.benchmark_dataset(root)
            synth_data = json.loads((root / "labels.json").read_text())
            synth_data["scenes"][0]["frames"][0]["file"] = "../elsewhere.png"
            (root / "labels.json").write_text(synth.canonical_json(synth_data))
            with self.assertRaisesRegex(ValueError, "escapes"):
                synth.benchmark_dataset(root)

    def test_invalid_source_commit_and_source_tree_output_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="optical-invalid-") as temp:
            with self.assertRaises(ValueError):
                synth.build_dataset(Path(temp) / "badsha", "not-a-commit")
        repo_root = Path(synth.__file__).resolve().parents[2]
        with self.assertRaisesRegex(ValueError, "outside"):
            synth.build_dataset(repo_root / "generated-optical-dataset", SHA)


if __name__ == "__main__":
    unittest.main()
