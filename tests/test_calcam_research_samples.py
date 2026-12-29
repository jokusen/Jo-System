import unittest

import numpy as np
from unittest.mock import patch

from JoLight.passive_learning_research import CalCamResearchSampleProvider
from JoLight.fixture_knowledge import Capability
from JoLight.fixture_research_integration import ResearchStep
from JoLight.autonomous_learning_planner import PlannedProbe


class Stream:
    def __init__(self):
        self.frame_id = 7
        self.locked = 0
        self.auto = 0
        self.recovery = False
        self.recover_after_capture = False
        self.read_boundaries = []
        self.read_frame_ids = []

    def lock_measurement(self):
        self.locked += 1
        # Simulate a frame arriving while the lock request is in flight.  It
        # must be behind the provider's post-confirmation freshness boundary.
        self.frame_id += 1
    def enable_auto(self): self.auto += 1
    def device_status(self):
        return {"camera_ready": True, "fresh_lock_required": self.recovery,
                "aec": False, "agc": False, "awb": False, "awb_gain": False,
                "mode": "rgb", "width": 2, "height": 2,
                "exposure": 120, "gain": 3, "sensor": "OV3660"}
    def read_fresh(self, *, after_frame_id, timeout):
        self.read_boundaries.append(after_frame_id)
        self.frame_id = after_frame_id + 1
        self.read_frame_ids.append(self.frame_id)
        if self.recover_after_capture:
            self.recovery = True
        return True, np.array([[[1, 2, 3], [4, 5, 6]],
                               [[7, 8, 9], [10, 11, 12]]], dtype=np.uint8), self.frame_id


class Cameras:
    def __init__(self): self.calcam = Stream()
    def _calcam_identity(self): return "synthetic-device-1"


class CalCamResearchSampleTests(unittest.TestCase):
    def setUp(self):
        self.cameras = Cameras()
        self.samples = CalCamResearchSampleProvider(self.cameras, timeout=.1)
        step = ResearchStep("dimmer", 8, 128, Capability.DIMMER, "Dimmer", True, None)
        self.probe = PlannedProbe(step, 1, "unknown_capability")

    def test_truthful_lock_fresh_frame_and_bgr_to_rgb(self):
        reference = self.samples("reference", self.probe, "session")
        sample = self.samples("sample", self.probe, "session")
        self.assertEqual(self.cameras.calcam.locked, 1)
        self.assertEqual(self.cameras.calcam.read_boundaries[0], 8)
        self.assertGreater(self.cameras.calcam.read_frame_ids[0], 8)
        self.assertTrue(reference.metadata.measurement_locked)
        self.assertIsNone(reference.metadata.white_balance)
        self.assertEqual(reference.pixels[0, 0].tolist(), [3 / 255, 2 / 255, 1 / 255])
        self.assertEqual(reference.generation_id, sample.generation_id)
        self.assertEqual(reference.metadata.control_fingerprint,
                         sample.metadata.control_fingerprint)

    def test_numeric_firmware_flags_are_accepted(self):
        original = self.cameras.calcam.device_status
        def numeric_status():
            status = original()
            for key in ("camera_ready", "fresh_lock_required", "aec", "agc", "awb", "awb_gain"):
                status[key] = int(status[key])
            return status
        self.cameras.calcam.device_status = numeric_status
        self.assertIsNotNone(self.samples("reference", self.probe, "session"))

    def test_non_boolean_numeric_flag_is_rejected(self):
        original = self.cameras.calcam.device_status
        def invalid_status():
            status = original(); status["aec"] = 2
            return status
        self.cameras.calcam.device_status = invalid_status
        self.assertIsNone(self.samples("reference", self.probe, "session"))

    def test_corrupt_numeric_or_geometry_status_does_not_crash_session(self):
        original = self.cameras.calcam.device_status
        cases = (
            ("exposure", float("nan")), ("exposure", float("inf")),
            ("exposure", -1), ("exposure", "unknown"),
            ("exposure", 10 ** 10000),
            ("gain", float("nan")), ("gain", float("-inf")),
            ("gain", -1), ("gain", True), ("gain", "3"),
            ("width", 0), ("height", 1), ("width", True),
            ("width", 640.5), ("height", "480"),
            ("width", 5000), ("mode", ""), ("mode", None),
        )
        for index, (key, value) in enumerate(cases):
            with self.subTest(case=index, field=key, type=type(value).__name__):
                def malformed(key=key, value=value):
                    result = original()
                    result[key] = value
                    return result
                with patch.object(self.cameras.calcam, "device_status", side_effect=malformed):
                    self.assertIsNone(self.samples("reference", self.probe, "session"))
                    self.assertIsNone(self.samples._fingerprint)
                    self.assertIsNone(self.samples._generation)

        with patch.object(self.cameras.calcam, "device_status", return_value=None):
            self.assertIsNone(self.samples("reference", self.probe, "session"))

    def test_missing_camera_identity_does_not_create_reference(self):
        with patch.object(self.cameras, "_calcam_identity", return_value=""):
            self.assertIsNone(self.samples("reference", self.probe, "session"))
        self.assertIsNone(self.samples._generation)

    def test_bad_sample_status_revokes_prior_reference_generation(self):
        original = self.cameras.calcam.device_status
        reference = self.samples("reference", self.probe, "session")
        self.assertIsNotNone(reference)
        def corrupted():
            data = original()
            data["gain"] = float("nan")
            return data
        with patch.object(self.cameras.calcam, "device_status", side_effect=corrupted):
            self.assertIsNone(self.samples("sample", self.probe, "session"))
        self.assertIsNone(self.samples._fingerprint)
        self.assertIsNone(self.samples._generation)
        # Recovered camera readings alone must not re-use the old reference.
        self.assertIsNone(self.samples("sample", self.probe, "session"))
        self.assertIsNotNone(self.samples("reference", self.probe, "session"))

    def test_failed_second_reference_does_not_reuse_first_one(self):
        self.assertIsNotNone(self.samples("reference", self.probe, "session"))
        with patch.object(self.cameras.calcam, "read_fresh",
                          return_value=(False, None, 8)):
            self.assertIsNone(self.samples("reference", self.probe, "session"))
        self.assertIsNone(self.samples._fingerprint)
        self.assertIsNone(self.samples._generation)
        self.assertIsNone(self.samples("sample", self.probe, "session"))

    def test_reported_resolution_must_match_actual_frame_pixels(self):
        # A truthful status says 2x2: a 3x3 frame is not a valid reference.
        def wrong_size(*, after_frame_id, timeout):
            frame_id = after_frame_id + 1
            return True, np.zeros((3, 3, 3), dtype=np.uint8), frame_id
        with patch.object(self.cameras.calcam, "read_fresh", side_effect=wrong_size):
            self.assertIsNone(self.samples("reference", self.probe, "session"))
        self.assertIsNone(self.samples._fingerprint)
        self.assertIsNone(self.samples._generation)

    def test_corrupt_sample_frame_revokes_cached_reference(self):
        self.assertIsNotNone(self.samples("reference", self.probe, "session"))

        def wrong_dtype(*, after_frame_id, timeout):
            return True, np.zeros((2, 2, 3), dtype=np.float32), after_frame_id + 1
        with patch.object(self.cameras.calcam, "read_fresh", side_effect=wrong_dtype):
            self.assertIsNone(self.samples("sample", self.probe, "session"))
        self.assertIsNone(self.samples._fingerprint)
        self.assertIsNone(self.samples._generation)
        self.assertIsNone(self.samples("sample", self.probe, "session"))

    def test_stale_or_replayed_frame_ids_cannot_validate_reference(self):
        for replay_stage in ("transition", "selected"):
            with self.subTest(stage=replay_stage):
                calls = []
                def replay(*, after_frame_id, timeout):
                    calls.append(after_frame_id)
                    frame_id = after_frame_id + (0 if (replay_stage == "transition"
                                                   and len(calls) == 1)
                                                   or (replay_stage == "selected"
                                                       and len(calls) == 2) else 1)
                    return True, np.zeros((2, 2, 3), dtype=np.uint8), frame_id
                with patch.object(self.cameras.calcam, "read_fresh", side_effect=replay):
                    self.assertIsNone(self.samples("reference", self.probe, "session"))
                self.assertIsNone(self.samples._fingerprint)
                self.assertIsNone(self.samples._generation)

    def test_recovery_invalidates_lock_and_auto_is_restored(self):
        self.assertIsNotNone(self.samples("reference", self.probe, "session"))
        self.cameras.calcam.recovery = True
        self.assertIsNone(self.samples("sample", self.probe, "session"))
        self.samples.restore_auto()
        self.assertEqual(self.cameras.calcam.auto, 1)

    def test_post_capture_recovery_discards_reference_and_sample(self):
        self.cameras.calcam.recover_after_capture = True
        self.assertIsNone(self.samples("reference", self.probe, "session"))

        self.cameras = Cameras()
        self.samples = CalCamResearchSampleProvider(self.cameras, timeout=.1)
        self.assertIsNotNone(self.samples("reference", self.probe, "session"))
        self.cameras.calcam.recover_after_capture = True
        self.assertIsNone(self.samples("sample", self.probe, "session"))


    def test_reference_discards_first_fresh_frame_and_uses_second(self):
        calls = []
        def sequenced_read(*, after_frame_id, timeout):
            calls.append((after_frame_id, timeout))
            self.cameras.calcam.frame_id = after_frame_id + 1
            level = 10 if len(calls) == 1 else 20
            frame = np.full((2, 2, 3), level, dtype=np.uint8)
            return True, frame, self.cameras.calcam.frame_id
        self.cameras.calcam.read_fresh = sequenced_read

        reference = self.samples("reference", self.probe, "session")

        self.assertIsNotNone(reference)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0], calls[0][0] + 1)
        self.assertEqual(reference.pixels[0, 0].tolist(), [20 / 255] * 3)
        self.assertLessEqual(calls[1][1], calls[0][1])

    def test_sample_discards_first_fresh_frame_and_uses_second(self):
        self.assertIsNotNone(self.samples("reference", self.probe, "session"))
        calls = []
        def sequenced_read(*, after_frame_id, timeout):
            calls.append((after_frame_id, timeout))
            self.cameras.calcam.frame_id = after_frame_id + 1
            level = 30 if len(calls) == 1 else 40
            frame = np.full((2, 2, 3), level, dtype=np.uint8)
            return True, frame, self.cameras.calcam.frame_id
        self.cameras.calcam.read_fresh = sequenced_read

        sample = self.samples("sample", self.probe, "session")

        self.assertIsNotNone(sample)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0], calls[0][0] + 1)
        self.assertEqual(sample.pixels[0, 0].tolist(), [40 / 255] * 3)
        self.assertLessEqual(calls[1][1], calls[0][1])

    def test_transition_reads_share_one_timeout_budget(self):
        calls = []
        def sequenced_read(*, after_frame_id, timeout):
            calls.append((after_frame_id, timeout))
            self.cameras.calcam.frame_id = after_frame_id + 1
            frame = np.full((2, 2, 3), 20, dtype=np.uint8)
            return True, frame, self.cameras.calcam.frame_id

        self.cameras.calcam.read_fresh = sequenced_read
        with patch("JoLight.passive_learning_research.time.monotonic",
                   side_effect=(10.0, 10.0, 10.04)):
            reference = self.samples("reference", self.probe, "session")

        self.assertIsNotNone(reference)
        self.assertEqual(len(calls), 2)
        self.assertAlmostEqual(calls[0][1], 0.1, places=6)
        self.assertAlmostEqual(calls[1][1], 0.06, places=6)

    def test_transition_discard_requires_a_second_frame(self):
        calls = []
        def only_one_fresh(*, after_frame_id, timeout):
            calls.append((after_frame_id, timeout))
            if len(calls) == 1:
                self.cameras.calcam.frame_id = after_frame_id + 1
                frame = np.full((2, 2, 3), 10, dtype=np.uint8)
                return True, frame, self.cameras.calcam.frame_id
            return False, None, after_frame_id
        self.cameras.calcam.read_fresh = only_one_fresh

        self.assertIsNone(self.samples("reference", self.probe, "session"))
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
