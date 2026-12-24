import unittest

from JoLight.vision_fusion import VisionOutcome, fuse_fixture_observations


def observation(role, brightness=None, *, quality=1.0, state="valid"):
    features = {} if brightness is None else {"brightness": brightness}
    return {"camera_role": role, "camera_device_id": role, "result_state": state,
            "frame_valid": state == "valid", "quality": quality, "features": features}


class VisionFusionTests(unittest.TestCase):
    def test_each_camera_configuration_can_support_response(self):
        for roles in (("calcam", "left", "right"), ("left", "right"), ("left",), ("calcam",)):
            with self.subTest(roles=roles):
                decision = fuse_fixture_observations(
                    [observation(role, 0.0) for role in roles],
                    [observation(role, 0.5) for role in roles])
                self.assertEqual(decision.outcome, VisionOutcome.SUPPORTED)
                self.assertGreaterEqual(decision.confidence, 0.8)

    def test_strong_camera_is_not_outvoted_by_weak_or_error_cameras(self):
        decision = fuse_fixture_observations(
            [observation("left", 0), observation("calcam", 0, quality=.1),
             observation("right", state="camera_error")],
            [observation("left", 1), observation("calcam", -.1, quality=.1),
             observation("right", state="camera_error")])
        self.assertEqual(decision.outcome, VisionOutcome.SUPPORTED)
        self.assertIn("left", decision.contributor_roles)

    def test_strong_conflict_and_missing_data_are_unresolved(self):
        conflict = fuse_fixture_observations(
            [observation("left", 0), observation("right", 1)],
            [observation("left", 1), observation("right", 0)])
        self.assertEqual(conflict.outcome, VisionOutcome.UNRESOLVED)
        missing = fuse_fixture_observations([], [])
        self.assertEqual(missing.outcome, VisionOutcome.UNRESOLVED)
        invalid = fuse_fixture_observations([observation("left")], [observation("left", "bad")])
        self.assertEqual(invalid.outcome, VisionOutcome.UNRESOLVED)
        self.assertTrue(invalid.errors)

    def test_real_single_camera_requires_genuinely_strong_frame_quality(self):
        def real(brightness, **features):
            return {"camera_role": "kicam_left", "camera_device_id": "ki-1",
                    "result_state": "valid", "frame_valid": True,
                    "health_state": "healthy", "recovered": False,
                    "attempts": 1, "timeout_count": 0,
                    "features": {"brightness": brightness, **features}}

        weak_cases = (
            {"sharpness": 4.0, "signal_to_noise": 8.0,
             "local_contrast": .2, "overexposed_fraction": 0.0},
            {"sharpness": 120.0, "signal_to_noise": 1.0,
             "local_contrast": .2, "overexposed_fraction": 0.0},
            {"sharpness": 120.0, "signal_to_noise": 8.0,
             "local_contrast": .2, "overexposed_fraction": .8},
        )
        for features in weak_cases:
            with self.subTest(features=features):
                result = fuse_fixture_observations(
                    [real(0.0, **features)], [real(0.5, **features)])
                self.assertEqual(result.outcome, VisionOutcome.UNRESOLVED)
                self.assertLess(result.confidence, .8)

        strong = {"sharpness": 120.0, "signal_to_noise": 10.0,
                  "local_contrast": .25, "overexposed_fraction": .01}
        result = fuse_fixture_observations(
            [real(0.0, **strong)], [real(0.5, **strong)])
        self.assertEqual(result.outcome, VisionOutcome.SUPPORTED)
        self.assertGreaterEqual(result.confidence, .8)

    def test_strong_decrease_is_contradicted(self):
        result = fuse_fixture_observations([observation("a", .8)], [observation("a", .3)])
        self.assertEqual(result.outcome, VisionOutcome.CONTRADICTED)
        self.assertAlmostEqual(result.evidence[0].brightness_change, -.5)
        self.assertEqual(result.contributor_ids, ("a",))

    def test_unmatched_and_nonfinite_observations_remain_unresolved(self):
        result = fuse_fixture_observations(
            [observation("a", .2), observation("b", float("nan"))],
            [observation("b", .5), observation("c", .8)])
        self.assertEqual(result.outcome, VisionOutcome.UNRESOLVED)
        self.assertEqual(len(result.evidence), 3)
        self.assertTrue(all(item.errors for item in result.evidence))

    def test_traceable_pair_identifiers(self):
        before = observation("a", .1)
        before.update(measurement_id="m-before", frame_id="f-before")
        after = observation("a", .6)
        after.update(measurement_id="m-after", frame_id="f-after")
        row = fuse_fixture_observations([before], [after]).evidence[0]
        self.assertEqual((row.before_measurement_id, row.after_measurement_id),
                         ("m-before", "m-after"))
        self.assertEqual((row.before_frame_id, row.after_frame_id), ("f-before", "f-after"))



    def test_explicit_bad_quality_is_not_missing_quality(self):
        for value in (float("nan"), float("inf"), "corrupt", None, 10**400):
            for nested in (False, True):
                with self.subTest(value=value, nested=nested):
                    before = {"camera_id": "a", "features": {"brightness": .1}}
                    after = {"camera_id": "a", "features": {"brightness": .6}}
                    if nested:
                        after["features"]["quality"] = value
                    else:
                        after["quality"] = value
                        after["features"]["quality"] = 1.0
                    result = fuse_fixture_observations([before], [after])
                    self.assertEqual(result.outcome, VisionOutcome.UNRESOLVED)
                    self.assertEqual(result.evidence[0].quality, 0)
                    self.assertEqual(result.contributor_ids, ())
                    self.assertIn("a:invalid supplied quality", result.errors)
        before = {"camera_id": "a", "features": {"brightness": .1}}
        after = {"camera_id": "a", "features": {"brightness": .6}}
        result = fuse_fixture_observations([before], [after])
        self.assertEqual(result.outcome, VisionOutcome.SUPPORTED)
        self.assertEqual(result.confidence, 1.)

    def test_raw_sharpness_has_one_monotonic_scale(self):
        def frame(brightness, sharpness):
            return {"camera_id": "a", "health_state": "healthy",
                    "features": {"brightness": brightness, "sharpness": sharpness,
                                 "signal_to_noise": 8., "local_contrast": .2,
                                 "overexposed_fraction": 0.}}
        qualities = []
        for sharpness in (0., .99, 1., 1.01, 4., 120.):
            decision = fuse_fixture_observations([frame(.1, sharpness)],
                                                 [frame(.6, sharpness)])
            qualities.append(decision.evidence[0].quality)
            expected = VisionOutcome.SUPPORTED if sharpness == 120. else VisionOutcome.UNRESOLVED
            self.assertEqual(decision.outcome, expected)
        self.assertEqual(qualities, sorted(qualities))
        self.assertAlmostEqual(qualities[2], .7525)

if __name__ == "__main__":
    unittest.main()
