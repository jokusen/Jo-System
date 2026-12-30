# SPDX-License-Identifier: EUPL-1.2
"""Synthetic-only adversarial optics; never use test labels as real fixture IDs."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from JoLight.optical import optical_camera_challenges as challenges
from JoLight.optical import optical_stress_benchmark as stress
from JoLight.optical import synthetic_optical_sources as synth


SOURCE = "a" * 40


@unittest.skipUnless(stress.cv2 is not None and synth.cv2 is not None,
                     "OpenCV needed only for synthetic camera challenge cases")
class CameraChallengesTests(unittest.TestCase):
    def test_camera_disturbances_are_deterministic_and_do_not_mutate_inputs(self):
        scene={"scene_id":"single","physical_source_ids_oracle":["a"]}
        frame,_=synth.frame_for("single",synth.SCENES[0][1],"a_only")
        original=frame.copy()
        for case in challenges.CASES:
            with self.subTest(case=case):
                a, alabels=challenges.perturb_with_labels(frame,case,scene,"a_only",1)
                b, blabels=challenges.perturb_with_labels(frame,case,scene,"a_only",1)
                self.assertTrue(np.array_equal(a,b))
                self.assertEqual(alabels,blabels)
                self.assertEqual(a.shape,frame.shape)
                self.assertEqual(a.dtype,np.uint8)
                self.assertTrue(np.array_equal(frame,original))
                if case.startswith("specular"):
                    self.assertEqual(len(alabels),1)
                    self.assertEqual(alabels[0]["source_id"],"a")
                    self.assertEqual(alabels[0]["optical_role"],"reflection")
                else:
                    self.assertEqual(alabels,[])
        a,_=challenges.perturb_with_labels(frame,"correlated_field",scene,"a_only",0)
        b,_=challenges.perturb_with_labels(frame,"correlated_field",scene,"a_only",2)
        self.assertFalse(np.array_equal(a,b))
        for bad in (-1,16,True):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError,"replicate"):
                    challenges.perturb_with_labels(frame,"correlated_field",scene,"a_only",bad)
        with self.assertRaisesRegex(ValueError,"unknown camera"):
            challenges.perturb_with_labels(frame,"invented_case",scene,"a_only",0)
        with self.assertRaisesRegex(ValueError,"synthetic uint8"):
            challenges.perturb_with_labels(frame[:,:-2],"clean",scene,"a_only",0)

    def test_reflections_belong_to_existing_synthetic_emitter_only(self):
        a={"scene_id":"single","physical_source_ids_oracle":["a"]}
        no_emitter={"scene_id":"exposure_only","physical_source_ids_oracle":[]}
        blobs=dict(synth.SCENES)["single"]
        for state, count in (("off",0),("control",0),("b_only",0),("a_only",1),("both",1)):
            bgr,_=synth.frame_for("single",blobs,state)
            image, labels=challenges.perturb_with_labels(bgr,"specular_a",a,state,0)
            self.assertEqual(len(labels),count)
            if labels:
                self.assertIn("SYNTHETIC ORACLE",labels[0]["note"])
                self.assertFalse(np.array_equal(image,bgr))
            else:
                self.assertTrue(np.array_equal(image,bgr))
            control,_=synth.frame_for("exposure_only",(),state)
            _, none=challenges.perturb_with_labels(control,"specular_a",no_emitter,state,0)
            self.assertEqual(none,[])

    def test_direct_oracle_labeling_rejects_noncanonical_images_and_sources(self):
        scene={"scene_id":"single","physical_source_ids_oracle":["a"]}
        frame,_=synth.frame_for("single",dict(synth.SCENES)["single"],"a_only")
        changed=frame.copy();changed[0,0]=0
        with self.assertRaises(ValueError):
            challenges.perturb_with_labels(changed,"specular_a",scene,"a_only",0)
        with self.assertRaises(ValueError):
            challenges.perturb_with_labels(frame,"specular_a",{**scene,"physical_source_ids_oracle":["b"]},"a_only",0)

    def test_full_pipeline_reports_failures_and_never_confirms_real_fixtures(self):
        with tempfile.TemporaryDirectory(prefix="visionlab-camera-challenge-") as temp:
            dataset=Path(temp)/"input"
            synth.build_dataset(dataset,SOURCE)
            archive_sha=hashlib.sha256((dataset/"labels.json").read_bytes()).hexdigest()
            cases=("clean","jpeg_q55","correlated_field","specular_a")
            report=challenges.compare(dataset,replicates=2,cases=cases)
            self.assertEqual(report,challenges.compare(dataset,replicates=2,cases=cases))
            self.assertEqual(report["schema"],"jolight.synthetic-camera-challenges/v1")
            self.assertTrue(report["synthetic_only"])
            self.assertFalse(report["camera_metadata_verified"])
            self.assertFalse(report["real_fixture_identity_verified"])
            self.assertFalse(report["fixture_knowledge_eligible"])
            self.assertEqual(report["hardware_action"],"NONE")
            self.assertEqual(len(report["per_case"]),8)
            for condition in report["per_case"]:
                self.assertIn("regressions",condition)
                for scene in condition["scenes"]:
                    self.assertTrue(scene["synthetic_only"])
                    for state in scene["states"].values():
                        self.assertIn("noise_verified",state["metrics"])
            reflection=[r for r in report["per_case"] if r["case"]=="specular_a"]
            self.assertTrue(any(
                state["synthetic_extra_reflections"]==1
                for r in reflection for scene in r["scenes"]
                for state in scene["states"].values()))
            self.assertEqual(hashlib.sha256((dataset/"labels.json").read_bytes()).hexdigest(),archive_sha)
            self.assertFalse((dataset/"stress_report.json").exists())
            dest=stress.write_report(report,Path(temp)/"reports",dataset)
            self.assertEqual(json.loads(dest.read_text()),report)
            with self.assertRaisesRegex(ValueError,"outside"):
                stress.write_report(report,Path(challenges.__file__).resolve().parents[2]/"report",dataset)

    def test_noise_verification_rejects_synthetic_row_banding_without_erasing_apertures(self):
        """A row-common-mode artifact must not masquerade as optical sources.

        Compare the exact same generated image/state against the existing
        baseline. Keep the synthetic overlapping source's known miss visible.
        """
        with tempfile.TemporaryDirectory(prefix="visionlab-row-artifact-") as temp:
            dataset=Path(temp)/"source"
            synth.build_dataset(dataset,SOURCE)
            cases=("clean","row_banding","motion_blur_11","specular_a_jpeg35")
            report=challenges.compare(dataset,replicates=2,cases=cases)
            self.assertEqual(report["recall_regressions"],[])
            bands=[c for c in report["per_case"] if c["case"]=="row_banding"]
            self.assertEqual(len(bands),2)
            self.assertGreater(sum(c["baseline"]["false_regions"] for c in bands),0)
            self.assertEqual(sum(c["noise_verified"]["false_regions"] for c in bands),0)
            self.assertEqual(sum(c["noise_verified"]["false_control_regions"] for c in bands),0)
            for case in report["per_case"]:
                self.assertEqual(case["noise_verified"]["matched_regions"],
                                 case["baseline"]["matched_regions"])
                self.assertEqual(case["noise_verified"]["missed_regions"],
                                 case["baseline"]["missed_regions"])
            self.assertFalse((dataset/"stress_report.json").exists())

    def test_invalid_archive_and_configuration_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="visionlab-camera-bad-") as temp:
            dataset=Path(temp)/"source"
            synth.build_dataset(dataset,SOURCE)
            for count in (0,7,True):
                with self.subTest(count=count):
                    with self.assertRaisesRegex(ValueError,"replicates"):
                        challenges.compare(dataset,replicates=count,cases=("clean",))
            with self.assertRaisesRegex(ValueError,"invalid/duplicate"):
                challenges.compare(dataset,replicates=2,cases=("clean","clean"))
            with self.assertRaisesRegex(ValueError,"invalid/duplicate"):
                challenges.compare(dataset,replicates=2,cases=("not_a_real_case",))
            labels=json.loads((dataset/"labels.json").read_text())
            labels["camera_metadata_verified"]=True
            (dataset/"labels.json").write_text(synth.canonical_json(labels))
            with self.assertRaisesRegex(ValueError,"non-synthetic"):
                challenges.compare(dataset,replicates=2,cases=("clean",))
            # Exact image hash is a prerequisite before any synthetic oracle
            # observation may be evaluated.
            labels["camera_metadata_verified"]=False
            (dataset/"labels.json").write_text(synth.canonical_json(labels))
            image=dataset/labels["scenes"][0]["frames"][0]["file"]
            image.write_bytes(b"altered optical image")
            with self.assertRaisesRegex(ValueError,"checksum"):
                challenges.compare(dataset,replicates=2,cases=("clean",))


if __name__ == "__main__":
    unittest.main()
