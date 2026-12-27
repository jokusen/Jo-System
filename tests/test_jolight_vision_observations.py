import json
import unittest
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from JoLight.vision_observations import (
    ALGORITHM_ID, CameraMetadata, FrameSample, ObservationError, ObservationKind,
    ObservationStatus, _component_coordinates, aggregate, analyze_sequence, compare_frame, prepare_reference,
)


META = CameraMetadata(10.0, 2.0, (1.0, 1.0, 1.0), "rgb64")


def sample(pixels, name="frame", metadata=META, camera="cam-1", generation="gen-1"):
    return FrameSample(pixels, name, "2026-01-02T03:04:05Z", camera, generation, metadata)


def square(x=20, y=20, size=16, color=(1.0, 1.0, 1.0), background=0.0):
    frame = np.full((64, 64, 3), background, dtype=float)
    frame[y:y+size, x:x+size] = color
    return frame


def by_kind(result, kind):
    return next(item for item in result if item.kind == kind)


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.dark = np.zeros((64, 64, 3), dtype=float)
        self.reference = prepare_reference(sample(self.dark, "dark"), "ref-1")

    def test_measurement_lock_requires_literal_boolean(self):
        for invalid in ("false", "true", 1, 0, None):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ObservationError):
                    CameraMetadata(10.0, 2.0, None, "rgb64",
                                   measurement_locked=invalid,
                                   control_fingerprint="fixture")
        self.assertFalse(CameraMetadata(10.0, 2.0, None, "rgb64",
                                        measurement_locked=False,
                                        control_fingerprint="fixture").complete)

    def test_reference_requires_complete_metadata(self):
        incomplete = CameraMetadata(None, 2.0, (1, 1, 1), "rgb64")
        with self.assertRaisesRegex(ObservationError, "requires"):
            prepare_reference(sample(self.dark, metadata=incomplete), "bad")

    def test_reference_pixels_are_immutable(self):
        with self.assertRaises(ValueError):
            self.reference.pixels[0, 0, 0] = 1
        original_digest = self.reference.digest
        with self.assertRaises(ValueError):
            self.reference.pixels.setflags(write=True)
        self.assertEqual(self.reference.digest, original_digest)
        self.assertTrue(all(item.reference_id == "ref-1"
                            for item in compare_frame(self.reference, sample(self.dark))))

    def test_stale_camera_generation_geometry_and_missing_metadata_fail_closed(self):
        cases = [
            (sample(self.dark, camera="other"), "camera_identity_changed"),
            (sample(self.dark, generation="gen-2"), "reference_generation_changed"),
            (sample(np.zeros((32, 32, 3))), "incompatible_frame_mode"),
            (sample(self.dark, metadata=CameraMetadata(10, None, (1, 1, 1), "rgb64")),
             "required_camera_metadata_missing"),
        ]
        for current, reason in cases:
            with self.subTest(reason=reason):
                observations = compare_frame(self.reference, current)
                self.assertTrue(all(o.status == ObservationStatus.INVALID_REFERENCE for o in observations))
                self.assertTrue(all(reason in o.reason_codes for o in observations))

    def test_on_off_brightness_roi_and_deterministic_serialization(self):
        off = compare_frame(self.reference, sample(self.dark, "off"))
        self.assertEqual(by_kind(off, ObservationKind.EMITTER).value, "off")
        self.assertEqual(by_kind(off, ObservationKind.EMITTER).status, ObservationStatus.NO_RESPONSE)

        on = compare_frame(self.reference, sample(square(color=(.7, .7, .7)), "on"))
        emitter = by_kind(on, ObservationKind.EMITTER)
        bright = by_kind(on, ObservationKind.BRIGHTNESS)
        roi = by_kind(on, ObservationKind.ACTIVE_ROI)
        self.assertEqual((emitter.value, emitter.status), ("on", ObservationStatus.OBSERVED))
        self.assertGreater(bright.value["delta"], 0)
        self.assertAlmostEqual(bright.value["relative"], .7, places=4)
        self.assertEqual(roi.value["bbox"], (20, 20, 36, 36))
        self.assertEqual(json.loads(emitter.to_json())["algorithm_id"], ALGORITHM_ID)
        self.assertEqual(emitter.to_json(), emitter.to_json())
        self.assertLessEqual(emitter.confidence, 10_000)

    def test_small_bright_roi_is_on_and_switch_off_is_a_response(self):
        small = square(4, 4, size=4)
        on = compare_frame(self.reference, sample(small, "small-on"))
        self.assertEqual((by_kind(on, ObservationKind.EMITTER).value,
                          by_kind(on, ObservationKind.EMITTER).status),
                         ("on", ObservationStatus.OBSERVED))
        lit_reference = prepare_reference(sample(small, "lit"), "lit-ref")
        off = compare_frame(lit_reference, sample(self.dark, "switched-off"))
        self.assertEqual(by_kind(off, ObservationKind.EMITTER).value, "off")
        self.assertEqual(by_kind(off, ObservationKind.BRIGHTNESS).status, ObservationStatus.OBSERVED)
        self.assertLess(by_kind(off, ObservationKind.BRIGHTNESS).value["delta"], 0)

    def test_moved_dim_emitter_state_uses_current_pixels(self):
        old = square(4, 20, color=(1, 1, 1))
        reference = prepare_reference(sample(old), "moved-ref")
        current = square(40, 20, color=(.06, .06, .06))
        result = compare_frame(reference, sample(current))
        self.assertEqual(by_kind(result, ObservationKind.EMITTER).value, "on")
        self.assertEqual(by_kind(result, ObservationKind.MOVEMENT).status, ObservationStatus.OBSERVED)

    def test_relative_brightness_orders_levels(self):
        low = by_kind(compare_frame(self.reference, sample(square(color=(.25,)*3))), ObservationKind.BRIGHTNESS)
        high = by_kind(compare_frame(self.reference, sample(square(color=(.8,)*3))), ObservationKind.BRIGHTNESS)
        self.assertLess(low.value["relative"], high.value["relative"])
        self.assertLess(low.value["delta"], high.value["delta"])

    def test_color_and_color_change(self):
        red = by_kind(compare_frame(self.reference, sample(square(color=(1, 0, 0)))), ObservationKind.COLOR)
        self.assertEqual(red.status, ObservationStatus.OBSERVED)
        self.assertEqual(red.value["rgb"], (1.0, 0.0, 0.0))
        self.assertGreater(red.value["distance"], .5)

        # Equal-luminance chroma changes must not disappear into the luma mask.
        old = square(color=(1.0, 0.0, 0.0))
        new = square(color=(0.0, .297, 0.0))
        lit_reference = prepare_reference(sample(old, "red-ref"), "color-ref")
        changed = by_kind(compare_frame(lit_reference, sample(new, "green")), ObservationKind.COLOR)
        self.assertEqual(changed.status, ObservationStatus.OBSERVED)
        self.assertEqual(changed.value["rgb"], (0.0, .297, 0.0))

    def test_opposing_spatial_color_swaps_do_not_cancel(self):
        old = square(color=(1, 0, 0))
        old[20:36, 28:36] = (0, 1, 0)
        new = square(color=(0, 1, 0))
        new[20:36, 28:36] = (1, 0, 0)
        reference = prepare_reference(sample(old), "swap-ref")
        color = by_kind(compare_frame(reference, sample(new)), ObservationKind.COLOR)
        self.assertEqual(color.status, ObservationStatus.OBSERVED)
        self.assertGreater(color.value["distance"], 1)

    def test_background_reference_is_rejected_from_active_roi(self):
        background = np.full((64, 64, 3), .2)
        reference = prepare_reference(sample(background, "room"), "room-ref")
        current = background.copy()
        current[10:20, 30:40] = .8
        roi = by_kind(compare_frame(reference, sample(current)), ObservationKind.ACTIVE_ROI)
        self.assertEqual(roi.status, ObservationStatus.OBSERVED)
        self.assertEqual(roi.value["bbox"], (30, 10, 40, 20))

    def test_tiny_region_remains_unclear(self):
        image = self.dark.copy()
        image[5, 5] = 1
        result = by_kind(compare_frame(self.reference, sample(image)), ObservationKind.BRIGHTNESS)
        self.assertEqual(result.status, ObservationStatus.UNCLEAR)
        self.assertIn("tiny_active_region", result.reason_codes)

    def test_metadata_brightness_drift_is_not_fixture_response(self):
        drifted = CameraMetadata(12.0, 2.0, (1, 1, 1), "rgb64")
        global_shift = np.full((64, 64, 3), .2)
        result = compare_frame(self.reference, sample(global_shift, metadata=drifted))
        self.assertEqual(by_kind(result, ObservationKind.BRIGHTNESS).status, ObservationStatus.UNCLEAR)
        self.assertIn("exposure_drift", by_kind(result, ObservationKind.BRIGHTNESS).reason_codes)

        for drifted_meta in (CameraMetadata(12, 2, (1, 1, 1), "rgb64"),
                             CameraMetadata(10, 3, (1, 1, 1), "rgb64")):
            color = by_kind(compare_frame(self.reference, sample(square(color=(1, .4, .1)),
                                                                  metadata=drifted_meta)),
                            ObservationKind.COLOR)
            self.assertEqual(color.status, ObservationStatus.UNCLEAR)

    def test_wb_drift_makes_brightness_emitter_and_roi_unclear(self):
        old = square(color=(.2, 0, 0))
        reference = prepare_reference(sample(old), "wb-ref")
        drifted = CameraMetadata(10, 2, (2, 1, 1), "rgb64")
        results = compare_frame(reference, sample(square(color=(.4, 0, 0)), metadata=drifted))
        for kind in (ObservationKind.BRIGHTNESS, ObservationKind.EMITTER, ObservationKind.ACTIVE_ROI):
            with self.subTest(kind=kind):
                result = by_kind(results, kind)
                self.assertEqual(result.status, ObservationStatus.UNCLEAR)
                self.assertIn("white_balance_drift", result.reason_codes)

    def test_wb_drift_is_not_fixture_color_change(self):
        drifted = CameraMetadata(10, 2, (1.2, 1, .8), "rgb64")
        result = by_kind(compare_frame(self.reference, sample(square(color=(1, .4, .1)), metadata=drifted)),
                         ObservationKind.COLOR)
        self.assertEqual(result.status, ObservationStatus.UNCLEAR)
        self.assertIn("white_balance_drift", result.reason_codes)

    def test_global_image_only_shift_is_conservatively_rejected(self):
        results = compare_frame(self.reference, sample(np.full((64, 64, 3), .15)))
        for kind in (ObservationKind.BRIGHTNESS, ObservationKind.COLOR, ObservationKind.EFFECT):
            result = by_kind(results, kind)
            self.assertEqual(result.status, ObservationStatus.UNCLEAR)
            self.assertIn("global_image_shift", result.reason_codes)

    def test_multiplicative_textured_shift_is_camera_drift(self):
        gradient = np.linspace(.2, .9, 64 * 64).reshape(64, 64)
        textured = np.repeat(gradient[:, :, None], 3, axis=2)
        reference = prepare_reference(sample(textured), "scaled-ref")
        results = compare_frame(reference, sample(textured * .8))
        for kind in (ObservationKind.COLOR, ObservationKind.EFFECT, ObservationKind.MOVEMENT):
            result = by_kind(results, kind)
            self.assertEqual(result.status, ObservationStatus.UNCLEAR)
            self.assertIn("global_image_shift", result.reason_codes)

    def test_large_balanced_response_is_not_estimated_as_noise(self):
        old = np.zeros((64, 64, 3)); old[:, :32] = 1
        current = 1 - old
        reference = prepare_reference(sample(old), "balanced-ref")
        result = compare_frame(reference, sample(current))
        self.assertEqual(by_kind(result, ObservationKind.BRIGHTNESS).status, ObservationStatus.OBSERVED)
        self.assertGreater(by_kind(result, ObservationKind.BRIGHTNESS).metrics["signal_to_noise"], 3)

    def test_observation_payload_is_deeply_snapshotted(self):
        value = {"outer": [1, {"inner": 2}]}
        metrics = {"items": [{"score": 3}]}
        from JoLight.vision_observations import Observation
        observation = Observation(ObservationKind.EFFECT, ObservationStatus.OBSERVED, 5000,
                                  value, metrics, (), ("a",), "cam", "ref", "gen", "now", {})
        serialized = observation.to_json()
        value["outer"][1]["inner"] = 99
        metrics["items"][0]["score"] = 99
        with self.assertRaises(TypeError):
            observation.metrics["new"] = 1
        with self.assertRaises(TypeError):
            observation.value["outer"][1]["inner"] = 4
        self.assertEqual(observation.to_json(), serialized)
        self.assertIs(aggregate([observation], ObservationKind.EFFECT), observation)

    def test_integer_normalization_is_dtype_based(self):
        dark_u8 = np.ones((8, 8, 3), dtype=np.uint8)
        ref = prepare_reference(sample(dark_u8), "u8")
        current = np.full((8, 8, 3), 2, dtype=np.uint8)
        result = by_kind(compare_frame(ref, sample(current)), ObservationKind.BRIGHTNESS)
        self.assertEqual(result.status, ObservationStatus.NO_RESPONSE)
        self.assertGreater(result.value["delta"], 0)
        u16 = np.full((8, 8, 3), 32768, dtype=np.uint16)
        normalized = prepare_reference(sample(u16), "u16")
        self.assertAlmostEqual(float(normalized.pixels[0, 0, 0]), 32768 / 65535)
        with self.assertRaisesRegex(ObservationError, "dtype"):
            sample(np.zeros((8, 8, 3), dtype=np.int16))

    def test_local_change_survives_unchanged_camera_metadata(self):
        result = by_kind(compare_frame(self.reference, sample(square(color=(.6,)*3))), ObservationKind.BRIGHTNESS)
        self.assertEqual(result.status, ObservationStatus.OBSERVED)


    def test_fragmented_balanced_noise_is_not_fixture_response(self):
        background = np.full((64, 64, 3), .2, dtype=float)
        current = background.copy()
        points = [(y, x) for y in range(4, 61, 6) for x in range(4, 61, 6)][:80]
        for index, (y, x) in enumerate(points):
            current[y, x] += .12 if index % 2 == 0 else -.12
        reference = prepare_reference(sample(background, "noise-base"), "noise-ref")
        results = compare_frame(reference, sample(current, "noise-current"))
        for kind in (ObservationKind.EMITTER, ObservationKind.BRIGHTNESS,
                     ObservationKind.COLOR, ObservationKind.ACTIVE_ROI,
                     ObservationKind.ROTATION):
            with self.subTest(kind=kind):
                result = by_kind(results, kind)
                self.assertEqual(result.status, ObservationStatus.NO_RESPONSE)
                self.assertIn("fragmented_balanced_noise", result.reason_codes)
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)
        self.assertLess(brightness.metrics["largest_component_ratio"], .1)
        self.assertLess(brightness.metrics["polarity_ratio"], .2)

    def test_fragmented_same_direction_light_points_remain_observed(self):
        current = self.dark.copy()
        points = [(y, x) for y in range(6, 59, 10) for x in range(6, 59, 10)][:18]
        for y, x in points:
            current[y:y+2, x:x+2] = (.35, .30, .20)
        results = compare_frame(self.reference, sample(current, "multi-point-light"))
        for kind in (ObservationKind.EMITTER, ObservationKind.BRIGHTNESS,
                     ObservationKind.COLOR, ObservationKind.ACTIVE_ROI):
            with self.subTest(kind=kind):
                result = by_kind(results, kind)
                self.assertEqual(result.status, ObservationStatus.OBSERVED)
                self.assertNotIn("fragmented_balanced_noise", result.reason_codes)


    def test_strong_fragmented_color_swap_is_not_noise(self):
        old = np.full((64, 64, 3), .2, dtype=float)
        new = old.copy()
        points = [(y, x) for y in range(6, 59, 10) for x in range(6, 59, 10)][:18]
        red, blue = np.array((.8, .08, .08)), np.array((.08, .08, .8))
        for index, (y, x) in enumerate(points):
            old[y:y+2, x:x+2] = red if index % 2 == 0 else blue
            new[y:y+2, x:x+2] = blue if index % 2 == 0 else red
        reference = prepare_reference(sample(old, "fragmented-color-old"), "fragmented-color-ref")
        results = compare_frame(reference, sample(new, "fragmented-color-new"))
        color = by_kind(results, ObservationKind.COLOR)
        emitter = by_kind(results, ObservationKind.EMITTER)
        roi = by_kind(results, ObservationKind.ACTIVE_ROI)
        self.assertEqual(color.status, ObservationStatus.OBSERVED)
        self.assertGreater(color.value["distance"], .5)
        self.assertEqual(emitter.status, ObservationStatus.OBSERVED)
        self.assertEqual(roi.status, ObservationStatus.OBSERVED)
        self.assertFalse(color.metrics["fragmented_balanced_noise"])

    def test_fragmented_coherent_rotation_survives_noise_filter(self):
        old = np.zeros((64, 64, 3), dtype=float)
        new = np.zeros_like(old)
        centers = [(y, x) for y in range(8, 57, 12) for x in range(8, 57, 12)][:15]
        for y, x in centers:
            old[y, x-1:x+2] = 1.0
            new[y-1:y+2, x] = 1.0
        reference = prepare_reference(sample(old, "fragmented-rotation-old"), "fragmented-rotation-ref")
        rotation = by_kind(compare_frame(reference, sample(new, "fragmented-rotation-new")),
                           ObservationKind.ROTATION)
        self.assertEqual(rotation.status, ObservationStatus.OBSERVED)
        self.assertGreaterEqual(rotation.value["angle_delta_deg"], 80)

    def test_subthreshold_background_drift_cannot_cancel_changed_pixel_polarity(self):
        old = np.full((64, 64, 3), .1, dtype=float)
        new = np.full((64, 64, 3), .0946, dtype=float)
        points = [(y, x) for y in range(6, 59, 10) for x in range(6, 59, 10)][:18]
        for y, x in points:
            new[y:y+2, x:x+2] = .4
        reference = prepare_reference(sample(old, "drift-old"), "drift-ref")
        results = compare_frame(reference, sample(new, "drift-new"))
        for kind in (ObservationKind.EMITTER, ObservationKind.BRIGHTNESS, ObservationKind.ACTIVE_ROI):
            with self.subTest(kind=kind):
                result = by_kind(results, kind)
                self.assertEqual(result.status, ObservationStatus.OBSERVED)
                self.assertNotIn("fragmented_balanced_noise", result.reason_codes)
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)
        self.assertGreater(brightness.metrics["polarity_ratio"], .9)

    def test_sparse_chroma_hot_pixels_do_not_unlock_balanced_noise(self):
        background = np.full((64, 64, 3), .2, dtype=float)
        current = background.copy()
        points = [(y, x) for y in range(4, 61, 6) for x in range(4, 61, 6)][:80]
        for index, (y, x) in enumerate(points):
            current[y, x] += .12 if index % 2 == 0 else -.12
        for y, x in points[:5]:
            current[y, x] = (.65, .05, .20)
        reference = prepare_reference(sample(background, "noise-chroma-base"), "noise-chroma-ref")
        results = compare_frame(reference, sample(current, "noise-chroma-current"))
        for kind in (ObservationKind.EMITTER, ObservationKind.BRIGHTNESS,
                     ObservationKind.COLOR, ObservationKind.ACTIVE_ROI):
            with self.subTest(kind=kind):
                result = by_kind(results, kind)
                self.assertEqual(result.status, ObservationStatus.NO_RESPONSE)
                self.assertIn("fragmented_balanced_noise", result.reason_codes)
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)
        self.assertLess(brightness.metrics["strong_chroma_active_ratio"], .10)

    def test_mixed_orientation_fragment_rotation_remains_observed(self):
        old = np.zeros((64, 64, 3), dtype=float)
        new = np.zeros_like(old)
        centers = [(y, x) for y in range(8, 57, 12) for x in range(8, 57, 12)][:15]
        for index, (y, x) in enumerate(centers):
            if index < 11:
                old[y, x-1:x+2] = 1.0
                new[y-1:y+2, x] = 1.0
            else:
                old[y-1:y+2, x] = 1.0
                new[y, x-1:x+2] = 1.0
        reference = prepare_reference(sample(old, "mixed-rotation-old"), "mixed-rotation-ref")
        rotation = by_kind(compare_frame(reference, sample(new, "mixed-rotation-new")),
                           ObservationKind.ROTATION)
        self.assertEqual(rotation.status, ObservationStatus.OBSERVED)
        self.assertGreaterEqual(rotation.value["angle_delta_deg"], 80)

    def test_dark_fragment_crosses_do_not_become_rotation(self):
        old = np.full((64, 64, 3), .2, dtype=float)
        new = old.copy()
        centers = [(8 + index * 5, 10 + (index % 3) * 14) for index in range(11)]
        for y, x in centers:
            new[y-1:y+2, x] += .06
            new[y, x-1:x+2] -= .06
        reference = prepare_reference(sample(old, "dark-fragment-old"), "dark-fragment-ref")
        results = compare_frame(reference, sample(new, "dark-fragment-new"))
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertTrue(brightness.metrics["fragmented_balanced_noise"])
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])
        self.assertIn("fragmented_balanced_noise", rotation.reason_codes)

    def test_component_coordinate_grouping_is_vga_bounded(self):
        rng = np.random.default_rng(42)
        mask = rng.random((480, 640)) < .01
        started = time.perf_counter()
        components = _component_coordinates(mask)
        elapsed = time.perf_counter() - started
        self.assertGreater(len(components), 2000)
        self.assertLess(elapsed, .75, f"component grouping took {elapsed:.3f}s")

    def test_sparse_chroma_bridge_cannot_merge_balanced_noise(self):
        background = np.full((64, 64, 3), .2, dtype=float)
        current = background.copy()
        first = [(8, x) for x in (8, 10, 12, 14, 16, 18)]
        rest = [(y, x) for y in range(22, 61, 5) for x in range(4, 61, 5)][:74]
        points = first + rest
        for index, (y, x) in enumerate(points):
            current[y, x] += .12 if index % 2 == 0 else -.12
        # Equal-luma chroma pixels connect the first six noise points in the
        # RGB mask but must not change the fragmentation of signed-luma noise.
        for x in (9, 11, 13, 15, 17):
            current[8, x] += (.10, -.02972, 0)
        reference = prepare_reference(sample(background, "bridge-old"), "bridge-ref")
        results = compare_frame(reference, sample(current, "bridge-new"))
        for kind in (ObservationKind.EMITTER, ObservationKind.BRIGHTNESS,
                     ObservationKind.COLOR, ObservationKind.ACTIVE_ROI):
            with self.subTest(kind=kind):
                result = by_kind(results, kind)
                self.assertEqual(result.status, ObservationStatus.NO_RESPONSE)
                self.assertIn("fragmented_balanced_noise", result.reason_codes)
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)
        self.assertLess(brightness.metrics["strong_chroma_active_ratio"], .10)

    def test_displaced_fragments_rotating_about_common_center_are_observed(self):
        old = np.zeros((64, 64, 3), dtype=float)
        new = np.zeros_like(old)
        offsets = [
            (-4, -12), (19, 5), (8, 20), (-19, 1), (16, -5), (-12, 18), (-16, -8),
            (4, 12), (-19, -5), (-8, -20), (19, -1), (-16, 5), (12, -18), (16, 8),
        ]
        for index, (dy, dx) in enumerate(offsets):
            y, x = 32 + dy, 32 + dx
            new_y, new_x = 32 + dx, 32 - dy
            horizontal = index % 3 != 0
            if horizontal:
                old[y, x-1:x+2] = 1.0
                new[new_y-1:new_y+2, new_x] = 1.0
            else:
                old[y-1:y+2, x] = 1.0
                new[new_y, new_x-1:new_x+2] = 1.0
        reference = prepare_reference(sample(old, "orbit-rotation-old"), "orbit-rotation-ref")
        results = compare_frame(reference, sample(new, "orbit-rotation-new"))
        movement = by_kind(results, ObservationKind.MOVEMENT)
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertEqual(movement.status, ObservationStatus.NO_RESPONSE)
        self.assertEqual(rotation.status, ObservationStatus.OBSERVED)
        self.assertTrue(rotation.value["rotated"])
        self.assertGreaterEqual(rotation.value["angle_delta_deg"], 80)

    def test_module_import_does_not_require_opencv(self):
        root = str(Path(__file__).resolve().parents[1])
        code = ("import builtins, sys\n"
                "original = builtins.__import__\n"
                "def blocked(name, *args, **kwargs):\n"
                "    if name == 'cv2': raise ImportError('cv2 intentionally unavailable')\n"
                "    return original(name, *args, **kwargs)\n"
                "builtins.__import__ = blocked\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import numpy as np\n"
                "import JoLight.vision_observations as vo\n"
                "mask = np.zeros((4, 4), dtype=bool)\n"
                "mask[1, 1:3] = True\n"
                "assert vo._largest_component_size(mask) == 2\n"
                "print('IMPORT_OK')\n")
        result = subprocess.run([sys.executable, "-c", code, root], cwd=root,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("IMPORT_OK", result.stdout)


class MotionAndEffectTests(unittest.TestCase):
    def test_motion_direction_centroid_and_no_motion(self):
        base = square(10, 20)
        reference = prepare_reference(sample(base, "base"), "lit-ref")
        directions = {
            "right": square(30, 20), "left": square(0, 20),
            "up": square(10, 0), "down": square(10, 40),
        }
        for direction, frame in directions.items():
            with self.subTest(direction=direction):
                motion = by_kind(compare_frame(reference, sample(frame)), ObservationKind.MOVEMENT)
                self.assertEqual(motion.status, ObservationStatus.OBSERVED)
                self.assertEqual(motion.value["direction"], direction)
                self.assertGreater(motion.metrics["distance"], .02)
        stable = by_kind(compare_frame(reference, sample(base)), ObservationKind.MOVEMENT)
        self.assertEqual(stable.status, ObservationStatus.NO_RESPONSE)

    def test_saturated_blue_motion_is_detected(self):
        reference = prepare_reference(sample(square(5, 20, color=(0, 0, 1))), "blue-ref")
        motion = by_kind(compare_frame(reference, sample(square(35, 20, color=(0, 0, 1)))),
                         ObservationKind.MOVEMENT)
        self.assertEqual(motion.status, ObservationStatus.OBSERVED)
        self.assertEqual(motion.value["direction"], "right")

    def test_missing_centroid_and_camera_drift_make_motion_unclear(self):
        base = square(5, 20)
        reference = prepare_reference(sample(base), "motion-ref")
        missing = by_kind(compare_frame(reference, sample(np.zeros_like(base))), ObservationKind.MOVEMENT)
        self.assertEqual(missing.status, ObservationStatus.UNCLEAR)
        self.assertIn("centroid_endpoint_missing", missing.reason_codes)

        scene = np.zeros((64, 64, 3)); scene[10:25] = .10; scene[40:55] = .03
        reference = prepare_reference(sample(scene), "drift-motion")
        drift_meta = CameraMetadata(20, 2, (1, 1, 1), "rgb64")
        motion = by_kind(compare_frame(reference, sample(scene * 2, metadata=drift_meta)),
                         ObservationKind.MOVEMENT)
        self.assertEqual(motion.status, ObservationStatus.UNCLEAR)
        self.assertIn("exposure_drift", motion.reason_codes)

    def test_generic_effect_positive_and_negative(self):
        dark_ref = prepare_reference(sample(np.zeros((64, 64, 3)), "dark"), "ref")
        changed = by_kind(compare_frame(dark_ref, sample(square())), ObservationKind.EFFECT)
        stable = by_kind(compare_frame(dark_ref, sample(np.zeros((64, 64, 3)))), ObservationKind.EFFECT)
        self.assertEqual(changed.status, ObservationStatus.OBSERVED)
        self.assertEqual(stable.status, ObservationStatus.NO_RESPONSE)

    def test_texture_positive_and_negative(self):
        base = square(color=(.5,)*3)
        textured = base.copy()
        textured[20:36:2, 20:36] = 1
        reference = prepare_reference(sample(base), "texture-ref")
        positive = by_kind(compare_frame(reference, sample(textured)), ObservationKind.TEXTURE)
        negative = by_kind(compare_frame(reference, sample(base)), ObservationKind.TEXTURE)
        self.assertEqual(positive.status, ObservationStatus.OBSERVED)
        self.assertEqual(negative.status, ObservationStatus.NO_RESPONSE)

    def test_rotation_positive_and_negative(self):
        horizontal = np.zeros((64, 64, 3))
        horizontal[29:35, 12:52] = 1
        vertical = np.zeros((64, 64, 3))
        vertical[12:52, 29:35] = 1
        reference = prepare_reference(sample(horizontal), "rotation-ref")
        rotated = by_kind(compare_frame(reference, sample(vertical)), ObservationKind.ROTATION)
        stable = by_kind(compare_frame(reference, sample(horizontal)), ObservationKind.ROTATION)
        self.assertEqual(rotated.status, ObservationStatus.OBSERVED)
        self.assertGreaterEqual(rotated.value["angle_delta_deg"], 80)
        self.assertEqual(stable.status, ObservationStatus.NO_RESPONSE)

    def test_relative_sequence_speed_ordering(self):
        dark = np.zeros((64, 64, 3))
        reference = prepare_reference(sample(dark), "ref")
        slow = [sample(square(8+i*3, 20), f"s{i}") for i in range(4)]
        fast = [sample(square(8+i*10, 20), f"f{i}") for i in range(4)]
        slow_result = by_kind(analyze_sequence(reference, slow, "slow"), ObservationKind.MOVEMENT)
        fast_result = by_kind(analyze_sequence(reference, fast, "fast"), ObservationKind.MOVEMENT)
        self.assertLess(slow_result.value["relative_speed"], fast_result.value["relative_speed"])
        self.assertEqual(fast_result.status, ObservationStatus.OBSERVED)

    def test_sequence_one_time_bright_change_cannot_hide_repeated_modulation(self):
        reference = prepare_reference(sample(np.zeros((64, 64, 3))), "ref")
        frames = []
        for i, level in enumerate((0, .8, 0, .8, 0)):
            frame = square(color=(level,)*3)
            frame[2:4, 2:4] = 1 if i >= 2 else 0
            frames.append(sample(frame, f"mixed-{i}"))
        result = by_kind(analyze_sequence(reference, frames, "mixed"), ObservationKind.FLICKER)
        self.assertEqual(result.status, ObservationStatus.OBSERVED)
        self.assertEqual(result.metrics["transitions"], 4)
        self.assertAlmostEqual(result.metrics["amplitude"], .8)
        self.assertEqual(result.metrics["unambiguous_transitions"], 3)
        self.assertEqual(result.metrics["variation_pixel"], (20, 20))

    def test_sequence_midpoint_samples_preserve_crossings(self):
        reference = prepare_reference(sample(np.zeros((64, 64, 3))), "ref")
        levels = (0, .5, 1, .5, 0, .5, 1, .5, 0)
        frames = [sample(square(color=(level,)*3), f"level-{i}") for i, level in enumerate(levels)]
        result = by_kind(analyze_sequence(reference, frames, "fade"), ObservationKind.FLICKER)
        self.assertEqual(result.status, ObservationStatus.OBSERVED)
        self.assertEqual(result.metrics["transitions"], 4)

    def test_sequence_moving_emitter_is_not_confirmed_flicker(self):
        reference = prepare_reference(sample(np.zeros((64, 64, 3))), "ref")
        frames = [sample(square(x, 20), f"move-{i}") for i, x in enumerate((8, 32, 8))]
        results = analyze_sequence(reference, frames, "moving")
        self.assertEqual(by_kind(results, ObservationKind.MOVEMENT).status, ObservationStatus.OBSERVED)
        flicker = by_kind(results, ObservationKind.FLICKER)
        self.assertEqual(flicker.status, ObservationStatus.UNCLEAR)
        self.assertIn("spatial_displacement_may_explain_modulation", flicker.reason_codes)
        self.assertLess(flicker.confidence, 3000)
        self.assertEqual(flicker.metrics["unambiguous_transitions"], 0)
        self.assertIsNone(flicker.value["detected"])

    def test_stored_sequence_flicker_and_stable_negative(self):
        dark = np.zeros((64, 64, 3))
        reference = prepare_reference(sample(dark), "ref")
        flicker = [sample(square(color=((1 if i % 2 else .1),)*3), f"f{i}") for i in range(5)]
        stable = [sample(square(color=(.6,)*3), f"s{i}") for i in range(5)]
        yes = by_kind(analyze_sequence(reference, flicker, "stored-flicker"), ObservationKind.FLICKER)
        no = by_kind(analyze_sequence(reference, stable, "stored-stable"), ObservationKind.FLICKER)
        self.assertEqual(yes.status, ObservationStatus.OBSERVED)
        self.assertEqual(no.status, ObservationStatus.NO_RESPONSE)
        self.assertEqual(yes.metrics["sequence_id"], "stored-flicker")
        json.loads(yes.to_json())

    def test_small_roi_flicker_and_sequence_drift_are_conservative(self):
        dark = np.zeros((64, 64, 3))
        reference = prepare_reference(sample(dark), "ref")
        flicker = [sample(square(5, 5, size=2, color=((1 if i % 2 else 0),)*3), f"tiny{i}")
                   for i in range(5)]
        result = by_kind(analyze_sequence(reference, flicker, "tiny"), ObservationKind.FLICKER)
        self.assertEqual(result.status, ObservationStatus.OBSERVED)
        drifting = [sample(square(5, 5, size=2, color=((1 if i % 2 else 0),)*3), f"d{i}",
                           metadata=CameraMetadata(10 + i % 2, 2, (1, 1, 1), "rgb64"))
                    for i in range(5)]
        results = analyze_sequence(reference, drifting, "drifting")
        self.assertTrue(all(item.status == ObservationStatus.UNCLEAR for item in results))
        self.assertTrue(all("exposure_drift" in item.reason_codes for item in results))

    def test_tiny_flicker_survives_brighter_stable_region(self):
        base = square(20, 20, size=12, color=(.9, .9, .9))
        reference = prepare_reference(sample(np.zeros_like(base)), "hot-ref")
        frames = []
        for index in range(5):
            frame = base.copy()
            frame[2:4, 2:4] = .8 if index % 2 else 0
            frames.append(sample(frame, f"hot-{index}"))
        flicker = by_kind(analyze_sequence(reference, frames, "tiny-with-hot"), ObservationKind.FLICKER)
        self.assertEqual(flicker.status, ObservationStatus.OBSERVED)

    def test_sequence_metadata_is_auditable_after_json(self):
        dark = np.zeros((64, 64, 3))
        reference = prepare_reference(sample(dark), "audit-ref")
        exposures = (10, 12, 10)
        frames = [sample(square(), f"audit-{i}", metadata=CameraMetadata(value, 2, (1, 1, 1), "rgb64"))
                  for i, value in enumerate(exposures)]
        result = by_kind(analyze_sequence(reference, frames, "audit"), ObservationKind.FLICKER)
        payload = json.loads(result.to_json())
        self.assertEqual([entry["source_id"] for entry in payload["metrics"]["frame_metadata"]],
                         ["audit-0", "audit-1", "audit-2"])
        self.assertEqual([entry["metadata"]["exposure"] for entry in payload["metrics"]["frame_metadata"]],
                         [10.0, 12.0, 10.0])

    def test_sequence_global_shift_and_intermittent_centroids_are_unclear(self):
        dark = np.zeros((64, 64, 3))
        reference = prepare_reference(sample(dark), "ref")
        global_frames = [sample(np.full((64, 64, 3), value), f"g{i}")
                         for i, value in enumerate((.1, .3, .1))]
        self.assertTrue(all(item.status == ObservationStatus.UNCLEAR
                            for item in analyze_sequence(reference, global_frames, "global")))
        intermittent = [sample(square(5, 20), "left"), sample(dark, "missing"),
                        sample(square(40, 20), "right")]
        movement = by_kind(analyze_sequence(reference, intermittent, "intermittent"),
                           ObservationKind.MOVEMENT)
        self.assertEqual(movement.status, ObservationStatus.UNCLEAR)
        self.assertIn("centroid_missing_or_intermittent", movement.reason_codes)
        self.assertEqual(movement.metrics["missing_centroid_count"], 1)

    def test_sequence_invalid_reference_and_aggregation_fail_closed(self):
        reference = prepare_reference(sample(np.zeros((64, 64, 3))), "ref")
        bad = [sample(square(), f"x{i}", generation="new") for i in range(3)]
        invalid = analyze_sequence(reference, bad, "bad")
        self.assertTrue(all(item.status == ObservationStatus.INVALID_REFERENCE for item in invalid))
        observed = compare_frame(reference, sample(square()))
        selected = aggregate([*observed, *invalid], ObservationKind.MOVEMENT)
        self.assertEqual(selected.status, ObservationStatus.INVALID_REFERENCE)


class NoiseHardeningFollowupTests(unittest.TestCase):
    def test_unchanged_visible_square_cannot_validate_signed_noise_rotation(self):
        old = np.full((64, 64, 3), .2, dtype=float)
        old[26:34, 26:34] = .9
        new = old.copy()
        centers = [(8 + row * 9, 8 + col * 13) for row in range(6) for col in range(4)][:11]
        for y, x in centers:
            new[y-1:y+2, x] += .06
            new[y, x-1:x+2] -= .06
        reference = prepare_reference(sample(old, "static-endpoint-old"), "static-endpoint-ref")
        results = compare_frame(reference, sample(new, "static-endpoint-noise"))
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertTrue(brightness.metrics["fragmented_balanced_noise"])
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])
        self.assertIn("fragmented_balanced_noise", rotation.reason_codes)

    def test_off_center_common_rotation_center_is_inferred(self):
        height, width = 480, 640
        old = np.zeros((height, width, 3), dtype=float)
        new = np.zeros_like(old)
        cx, cy = 320, 240
        residuals = [(-120,-80),(120,80),(-90,60),(90,-60),(-60,-120),(60,120),
                     (-30,90),(30,-90),(-100,20),(100,-20),(-50,50),(50,-50),(-20,-40),(20,40)]
        for index, (rx, ry) in enumerate(residuals):
            dx, dy = 20 + rx, ry
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            horizontal = index < 10
            if horizontal:
                old[y, x-1:x+2] = 1.0
                new[ny-1:ny+2, nx] = 1.0
            else:
                old[y-1:y+2, x] = 1.0
                new[ny, nx-1:nx+2] = 1.0
        reference = prepare_reference(sample(old, "off-center-old"), "off-center-ref")
        results = compare_frame(reference, sample(new, "off-center-new"))
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)
        movement = by_kind(results, ObservationKind.MOVEMENT)
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertTrue(brightness.metrics["fragmented_balanced_noise"])
        self.assertLess(movement.metrics["distance"], .08)
        self.assertEqual(rotation.status, ObservationStatus.OBSERVED)
        self.assertTrue(rotation.value["rotated"])
        self.assertGreaterEqual(rotation.metrics["transform_rotation_pairs"], 8)

    def test_common_rotation_matching_is_vga_bounded(self):
        import JoLight.vision_observations as vo
        height, width = 480, 640
        old = np.zeros((height, width), dtype=bool)
        new = np.zeros_like(old)
        cx, cy = 320, 240
        for row in range(20):
            y = 88 + row * 16
            for col in range(50):
                x = 124 + col * 8
                old[y, x:x+2] = True
                for px in (x, x+1):
                    nx, ny = cx - (y-cy), cy + (px-cx)
                    new[ny, nx] = True
        started = time.perf_counter()
        observed, angle, matches, eligible, error = vo._common_center_rotation_evidence(old, new, 90.0)
        elapsed = time.perf_counter() - started
        self.assertTrue(observed)
        self.assertEqual(angle, 90.0)
        self.assertGreaterEqual(matches, 900)
        self.assertEqual(eligible, 1000)
        self.assertLess(error, 2.0)
        self.assertLess(elapsed, 1.0, f"1000-fragment matching took {elapsed:.3f}s")

    def test_fragmented_noise_cannot_create_movement_or_texture(self):
        old = np.full((64, 64, 3), .4, dtype=float)
        old[25:33, 25:33] = .9
        moved_noise = old.copy()
        positives = [(y, x) for y in range(5, 61, 8) for x in range(44, 61, 4)][:40]
        negatives = [(y, x) for y in range(5, 61, 8) for x in range(4, 21, 4)][:40]
        for y, x in positives:
            moved_noise[y, x] += .25
        for y, x in negatives:
            moved_noise[y, x] -= .25
        reference = prepare_reference(sample(old, "movement-noise-old"), "movement-noise-ref")
        results = compare_frame(reference, sample(moved_noise, "movement-noise-new"))
        movement = by_kind(results, ObservationKind.MOVEMENT)
        self.assertTrue(by_kind(results, ObservationKind.BRIGHTNESS).metrics["fragmented_balanced_noise"])
        self.assertEqual(movement.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(movement.value["moved"])
        self.assertIn("fragmented_balanced_noise", movement.reason_codes)

        texture_old = np.full((64, 64, 3), .4, dtype=float)
        texture_new = texture_old.copy()
        points = [(y, x) for y in range(4, 61, 6) for x in range(4, 61, 6)][:98]
        for index, (y, x) in enumerate(points):
            texture_new[y, x] += .25 if index % 2 == 0 else -.25
        reference = prepare_reference(sample(texture_old, "texture-noise-old"), "texture-noise-ref")
        results = compare_frame(reference, sample(texture_new, "texture-noise-new"))
        texture = by_kind(results, ObservationKind.TEXTURE)
        self.assertTrue(by_kind(results, ObservationKind.BRIGHTNESS).metrics["fragmented_balanced_noise"])
        self.assertEqual(texture.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(texture.value["changed"])
        self.assertIn("fragmented_balanced_noise", texture.reason_codes)

    def test_fragmented_real_movement_remains_observed(self):
        old = np.zeros((64, 64, 3), dtype=float)
        new = np.zeros_like(old)
        points = [(12, 10), (20, 12), (28, 10), (36, 12), (44, 10), (52, 12)]
        for y, x in points:
            old[y:y+2, x:x+2] = .8
            new[y:y+2, x+22:x+24] = .8
        reference = prepare_reference(sample(old, "fragment-move-old"), "fragment-move-ref")
        results = compare_frame(reference, sample(new, "fragment-move-new"))
        movement = by_kind(results, ObservationKind.MOVEMENT)
        self.assertTrue(by_kind(results, ObservationKind.BRIGHTNESS).metrics["fragmented_balanced_noise"])
        self.assertTrue(movement.metrics["changed_endpoint_support"])
        self.assertEqual(movement.status, ObservationStatus.OBSERVED)
        self.assertTrue(movement.value["moved"])

    def test_fragmented_real_texture_change_remains_observed(self):
        old = np.zeros((64, 64, 3), dtype=float)
        new = np.zeros_like(old)
        centers = [(8,8),(8,24),(8,40),(8,56),(28,8),(28,24),
                   (28,40),(28,56),(48,8),(48,24),(48,40),(48,56)]
        for y, x in centers:
            old[y:y+2, x:x+2] = 1.0
            for yy, xx in ((y-2,x),(y+3,x),(y,x-2),(y,x+3)):
                new[yy, xx] = 1.0
        reference = prepare_reference(sample(old, "fragment-texture-old"), "fragment-texture-ref")
        results = compare_frame(reference, sample(new, "fragment-texture-new"))
        texture = by_kind(results, ObservationKind.TEXTURE)
        self.assertTrue(by_kind(results, ObservationKind.BRIGHTNESS).metrics["fragmented_balanced_noise"])
        self.assertTrue(texture.metrics["changed_endpoint_support"])
        self.assertEqual(texture.status, ObservationStatus.OBSERVED)
        self.assertTrue(texture.value["changed"])


    def test_static_lit_region_cannot_validate_internal_signed_noise_rotation(self):
        old = np.full((64, 64, 3), .2, dtype=float)
        old[16:48, 16:48] = .8
        new = old.copy()
        centers = [(20 + row * 6, 20 + col * 8) for row in range(5) for col in range(4)][:11]
        for y, x in centers:
            new[y-1:y+2, x] += .06
            new[y, x-1:x+2] -= .06
        reference = prepare_reference(sample(old, "static-projection-old"), "static-projection-ref")
        results = compare_frame(reference, sample(new, "static-projection-noise"))
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertTrue(brightness.metrics["fragmented_balanced_noise"])
        self.assertFalse(rotation.metrics["changed_endpoint_support"])
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])
        self.assertIn("fragmented_balanced_noise", rotation.reason_codes)

    def test_equal_orientation_mix_searches_common_rotation_transform(self):
        old = np.zeros((128, 128, 3), dtype=float)
        new = np.zeros_like(old)
        cx, cy = 64, 64
        offsets = [(-38,-22),(-30,18),(-20,-36),(-12,30),(-4,-24),(8,38),(18,-30),
                   (28,22),(36,-14),(-34,6),(-16,40),(6,-40),(24,34),(40,4)]
        for index, (dx, dy) in enumerate(offsets):
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            horizontal = index < 7
            if horizontal:
                old[y, x-1:x+2] = 1.0
                new[ny-1:ny+2, nx] = 1.0
            else:
                old[y-1:y+2, x] = 1.0
                new[ny, nx-1:nx+2] = 1.0
        reference = prepare_reference(sample(old, "balanced-orientation-old"), "balanced-orientation-ref")
        results = compare_frame(reference, sample(new, "balanced-orientation-new"))
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertTrue(by_kind(results, ObservationKind.BRIGHTNESS).metrics["fragmented_balanced_noise"])
        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertEqual(rotation.status, ObservationStatus.OBSERVED)
        self.assertTrue(rotation.value["rotated"])
        self.assertGreaterEqual(rotation.value["angle_delta_deg"], 80)
        self.assertGreaterEqual(rotation.metrics["transform_rotation_pairs"], 8)


    def test_static_visible_component_is_excluded_from_rotation_center_fit(self):
        height, width = 480, 640
        old = np.zeros((height, width, 3), dtype=float)
        new = np.zeros_like(old)
        cx, cy = 320, 240
        residuals = [(-120,-80),(120,80),(-90,60),(90,-60),(-60,-120),(60,120),
                     (-30,90),(30,-90),(-100,20),(100,-20),(-50,50),(50,-50),(-20,-40),(20,40)]
        for index, (rx, ry) in enumerate(residuals):
            dx, dy = 20 + rx, ry
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            horizontal = index < 10
            if horizontal:
                old[y, x-1:x+2] = 1.0
                new[ny-1:ny+2, nx] = 1.0
            else:
                old[y-1:y+2, x] = 1.0
                new[ny, nx-1:nx+2] = 1.0
        # Unchanged bright object unrelated to the rotating projection.
        old[50:53, 560:563] = 1.0
        new[50:53, 560:563] = 1.0
        reference = prepare_reference(sample(old, "static-outlier-old"), "static-outlier-ref")
        results = compare_frame(reference, sample(new, "static-outlier-new"))
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertTrue(by_kind(results, ObservationKind.BRIGHTNESS).metrics["fragmented_balanced_noise"])
        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertEqual(rotation.status, ObservationStatus.OBSERVED)
        self.assertTrue(rotation.value["rotated"])
        self.assertGreaterEqual(rotation.metrics["transform_rotation_pairs"], 12)


    def test_coherent_transform_rotation_survives_expected_centroid_motion(self):
        height, width = 480, 640
        old = np.zeros((height, width, 3), dtype=float)
        new = np.zeros_like(old)
        cx, cy = 320, 240
        residuals = [(-120,-80),(120,80),(-90,60),(90,-60),(-60,-120),(60,120),
                     (-30,90),(30,-90),(-100,20),(100,-20),(-50,50),(50,-50),(-20,-40),(20,40)]
        for index, (rx, ry) in enumerate(residuals):
            dx, dy = 40 + rx, ry
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            horizontal = index < 10
            if horizontal:
                old[y, x-1:x+2] = 1.0
                new[ny-1:ny+2, nx] = 1.0
            else:
                old[y-1:y+2, x] = 1.0
                new[ny, nx-1:nx+2] = 1.0
        reference = prepare_reference(sample(old, "centroid-motion-old"), "centroid-motion-ref")
        results = compare_frame(reference, sample(new, "centroid-motion-new"))
        movement = by_kind(results, ObservationKind.MOVEMENT)
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertGreater(movement.metrics["distance"], .08)
        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertGreaterEqual(rotation.metrics["transform_rotation_pairs"], 12)
        self.assertEqual(rotation.status, ObservationStatus.OBSERVED)
        self.assertTrue(rotation.value["rotated"])
        self.assertGreaterEqual(rotation.value["angle_delta_deg"], 80)


    def test_pure_large_translation_is_not_rotation(self):
        old = np.zeros((480, 640, 3), dtype=float)
        new = np.zeros_like(old)
        cx, cy = 260, 240
        offsets = [(-28,-24),(-24,12),(-15,-5),(-8,27),(5,-20),(21,18)]
        points = [(cy+dy, cx+dx) for dx,dy in offsets] + [(cy-dy, cx-dx) for dx,dy in offsets]
        for index, (y, x) in enumerate(points):
            if index % 3 == 0:
                old[y, x:x+2] = 1.0
                new[y, x+65:x+67] = 1.0
            elif index % 3 == 1:
                old[y:y+2, x] = 1.0
                new[y:y+2, x+65] = 1.0
            else:
                old[y, x:x+2] = 1.0
                new[y, x+65:x+67] = 1.0
        reference = prepare_reference(sample(old, "large-translation-old"), "large-translation-ref")
        results = compare_frame(reference, sample(new, "large-translation-new"))
        movement = by_kind(results, ObservationKind.MOVEMENT)
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertGreater(movement.metrics["distance"], .08)
        self.assertEqual(movement.status, ObservationStatus.OBSERVED)
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])

    def test_pure_small_translation_is_not_rotation(self):
        old = np.zeros((128, 128, 3), dtype=float)
        new = np.zeros_like(old)
        cx, cy = 50, 64
        offsets = [(-28,-24),(-24,12),(-15,-5),(-8,27),(5,-20),(21,18)]
        points = [(cy+dy, cx+dx) for dx,dy in offsets] + [(cy-dy, cx-dx) for dx,dy in offsets]
        for index, (y, x) in enumerate(points):
            if index % 2:
                old[y:y+2, x] = 1.0
                new[y:y+2, x+3] = 1.0
            else:
                old[y, x:x+2] = 1.0
                new[y, x+3:x+5] = 1.0
        reference = prepare_reference(sample(old, "small-translation-old"), "small-translation-ref")
        results = compare_frame(reference, sample(new, "small-translation-new"))
        movement = by_kind(results, ObservationKind.MOVEMENT)
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertEqual(movement.status, ObservationStatus.OBSERVED)
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])


    def test_noise_rejection_keeps_truthful_visible_emitter_state(self):
        old = np.full((64, 64, 3), .2, dtype=float)
        old[16:48, 16:48] = .8
        new = old.copy()
        points = [(y, x) for y in range(4, 61, 6) for x in range(4, 61, 6)][:80]
        for index, (y, x) in enumerate(points):
            new[y, x] += .12 if index % 2 == 0 else -.12
        reference = prepare_reference(sample(old, "emitter-noise-old"), "emitter-noise-ref")
        results = compare_frame(reference, sample(new, "emitter-noise-new"))
        emitter = by_kind(results, ObservationKind.EMITTER)
        self.assertTrue(emitter.metrics["fragmented_balanced_noise"])
        self.assertEqual(emitter.status, ObservationStatus.NO_RESPONSE)
        self.assertEqual(emitter.value, "on")

    def test_high_snr_texture_change_inside_lit_projection_survives_noise_guard(self):
        old = np.zeros((64, 64, 3), dtype=float)
        old[8:56, 8:56] = .5
        new = old.copy()
        points = [(y, x) for y in range(11, 54, 6) for x in range(11, 54, 6)][:60]
        for index, (y, x) in enumerate(points):
            new[y, x] = .9 if index % 2 == 0 else .1
        reference = prepare_reference(sample(old, "interior-texture-old"), "interior-texture-ref")
        results = compare_frame(reference, sample(new, "interior-texture-new"))
        texture = by_kind(results, ObservationKind.TEXTURE)
        self.assertTrue(texture.metrics["fragmented_balanced_noise"])
        self.assertFalse(texture.metrics["changed_endpoint_support"])
        self.assertGreater(texture.metrics["signal_to_noise"], 20)
        self.assertGreater(texture.metrics["texture_variation_delta"], .008)
        self.assertEqual(texture.status, ObservationStatus.OBSERVED)
        self.assertTrue(texture.value["changed"])

    def test_common_center_rotation_counts_unmatched_components_on_both_sides(self):
        import JoLight.vision_observations as vo
        old = np.zeros((160, 160), dtype=bool)
        new = np.zeros_like(old)
        cx = cy = 80
        offsets = [(-25,-5),(-18,12),(-10,-22),(-6,18),(-14,7),
                   (25,5),(18,-12),(10,22),(6,-18),(14,-7)]
        for dx, dy in offsets:
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            old[y, x:x+2] = True
            new[ny, nx:nx+2] = True
        for dy in (-55, -45, 45, 55):
            for dx in (-54, -42, -30, -18, -6, 6, 18, 30, 42, 54):
                y, x = cy + dy, cx + dx
                new[y, x:x+2] = True
        observed, angle, matches, eligible, _ = vo._common_center_rotation_evidence(
            old, new, 90.0, reference_changed=old, current_changed=new)
        self.assertEqual(matches, 10)
        self.assertEqual(eligible, 50)
        self.assertFalse(observed)
        self.assertIsNone(angle)

    def test_attached_stationary_pixels_do_not_bias_common_center_fit(self):
        height, width = 480, 640
        old = np.zeros((height, width, 3), dtype=float)
        new = np.zeros_like(old)
        cx, cy = 320, 240
        residuals = [(-120,-80),(120,80),(-90,60),(90,-60),(-60,-120),(60,120),
                     (-30,90),(30,-90),(-100,20),(100,-20),(-50,50),(50,-50),(-20,-40),(20,40)]
        for index, (rx, ry) in enumerate(residuals):
            dx, dy = 20 + rx, ry
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            if index < 10:
                old[y, x-1:x+2] = 1.0
                new[ny-1:ny+2, nx] = 1.0
            else:
                old[y-1:y+2, x] = 1.0
                new[ny, nx-1:nx+2] = 1.0
        # Unchanged geometry is deliberately 8-connected to the first old fragment.
        old[160, 220:470] = 1.0
        new[160, 220:470] = 1.0
        reference = prepare_reference(sample(old, "attached-static-old"), "attached-static-ref")
        rotation = by_kind(compare_frame(reference, sample(new, "attached-static-new")), ObservationKind.ROTATION)
        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertEqual(rotation.status, ObservationStatus.OBSERVED)
        self.assertTrue(rotation.value["rotated"])
        self.assertGreaterEqual(rotation.metrics["transform_rotation_pairs"], 10)

    def test_common_center_rotation_falls_back_when_supplied_angle_is_biased(self):
        import JoLight.vision_observations as vo
        old = np.zeros((160, 160), dtype=bool)
        new = np.zeros_like(old)
        cx = cy = 80
        offsets = [(-32,-18),(-24,14),(-16,-30),(-8,26),(-4,-20),(10,32),(18,-26),
                   (26,20),(30,-10),(-28,6),(-14,34),(6,-34),(22,28),(34,4)]
        for dx, dy in offsets:
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            old[y, x:x+2] = True
            new[ny, nx:nx+2] = True
        observed, angle, matches, eligible, _ = vo._common_center_rotation_evidence(
            old, new, 16.0, reference_changed=old, current_changed=new)
        self.assertTrue(observed)
        self.assertGreaterEqual(matches, 12)
        self.assertEqual(eligible, 14)
        self.assertGreaterEqual(angle, 80.0)


    def test_signed_fragment_rotation_rejects_pure_one_pixel_translation(self):
        shape = np.array([
            [0,1,1,1,0],
            [0,0,0,0,0],
            [0,0,0,0,1],
            [0,0,1,0,1],
            [1,1,1,1,0],
        ], dtype=float)
        old = np.zeros((96, 96, 3), dtype=float)
        new = np.zeros_like(old)
        anchors = [(8,8),(8,34),(8,60),(34,8),(34,34),(34,60),(60,8),(60,34)]
        for y, x in anchors:
            old[y:y+5, x:x+5] = shape[:, :, None]
            new[y:y+5, x+1:x+6] = shape[:, :, None]
        reference = prepare_reference(sample(old, "signed-translation-old"), "signed-translation-ref")
        results = compare_frame(reference, sample(new, "signed-translation-new"))
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertGreaterEqual(rotation.metrics["fragment_rotation_pairs"], 3)
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])


    def test_sparse_rejected_response_does_not_turn_visible_emitter_off(self):
        old = np.zeros((480, 640, 3), dtype=float)
        old[180:260, 280:360] = .8
        new = old.copy()
        points = [
            (185, 285), (185, 300), (185, 315), (185, 330), (185, 345),
            (200, 285), (200, 300), (200, 315), (200, 330), (200, 345),
            (220, 285), (220, 300), (220, 315), (220, 330), (220, 345),
            (240, 285), (240, 300), (240, 315), (240, 330), (240, 345),
        ]
        for index, (y, x) in enumerate(points):
            new[y, x] += .12 if index % 2 == 0 else -.12
        reference = prepare_reference(sample(old, "sparse-emitter-old"), "sparse-emitter-ref")
        emitter = by_kind(compare_frame(reference, sample(new, "sparse-emitter-new")), ObservationKind.EMITTER)
        self.assertLess(emitter.metrics["changed_fraction"], .001)
        self.assertTrue(emitter.metrics["fragmented_balanced_noise"])
        self.assertEqual(emitter.status, ObservationStatus.NO_RESPONSE)
        self.assertEqual(emitter.value, "on")


    def test_isolated_hot_pixel_does_not_report_emitter_on(self):
        stable = np.zeros((480, 640, 3), dtype=float)
        stable[123, 456] = .1
        stable_reference = prepare_reference(sample(stable, "hot-stable-old"), "hot-stable-ref")
        stable_emitter = by_kind(
            compare_frame(stable_reference, sample(stable.copy(), "hot-stable-new")),
            ObservationKind.EMITTER)
        self.assertEqual(stable_emitter.status, ObservationStatus.NO_RESPONSE)
        self.assertEqual(stable_emitter.value, "off")

        dark = np.zeros((480, 640, 3), dtype=float)
        transient = dark.copy()
        transient[123, 456] = .1
        dark_reference = prepare_reference(sample(dark, "hot-transient-old"), "hot-transient-ref")
        transient_emitter = by_kind(
            compare_frame(dark_reference, sample(transient, "hot-transient-new")),
            ObservationKind.EMITTER)
        self.assertEqual(transient_emitter.status, ObservationStatus.UNCLEAR)
        self.assertIn("tiny_active_region", transient_emitter.reason_codes)
        self.assertEqual(transient_emitter.value, "off")

    def test_fragmented_interior_artifacts_do_not_override_texture_noise_guard(self):
        old = np.zeros((64, 64, 3), dtype=float)
        old[8:56, 8:56] = .5
        new = old.copy()
        points = [(y, x) for y in range(10, 55, 4) for x in range(10, 55, 4)][:98]
        for index, (y, x) in enumerate(points):
            new[y, x] = .75 if index % 2 == 0 else .25
        reference = prepare_reference(sample(old, "interior-artifact-old"), "interior-artifact-ref")
        results = compare_frame(reference, sample(new, "interior-artifact-new"))
        texture = by_kind(results, ObservationKind.TEXTURE)
        self.assertTrue(texture.metrics["fragmented_balanced_noise"])
        self.assertFalse(texture.metrics["changed_endpoint_support"])
        self.assertGreater(texture.metrics["texture_variation_delta"], .008)
        self.assertEqual(texture.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(texture.value["changed"])
        self.assertIn("fragmented_balanced_noise", texture.reason_codes)

    def test_shape_varying_one_pixel_translation_is_not_rotation(self):
        base = np.array([
            [0,1,1,1,0],
            [0,0,0,0,0],
            [0,0,0,0,1],
            [0,0,1,0,1],
            [1,1,1,1,0],
        ], dtype=float)
        variants = [
            base, np.rot90(base, 1), np.rot90(base, 2), np.rot90(base, 3),
            np.fliplr(base), np.flipud(base),
            np.rot90(np.fliplr(base), 1), np.rot90(np.flipud(base), 1),
        ]
        old = np.zeros((96, 96, 3), dtype=float)
        new = np.zeros_like(old)
        anchors = [(8,8),(8,34),(8,60),(34,8),(34,34),(34,60),(60,8),(60,34)]
        for (y, x), shape in zip(anchors, variants):
            old[y:y+5, x:x+5] = shape[:, :, None]
            new[y:y+5, x+1:x+6] = shape[:, :, None]
        reference = prepare_reference(sample(old, "shape-translation-old"), "shape-translation-ref")
        results = compare_frame(reference, sample(new, "shape-translation-new"))
        rotation = by_kind(results, ObservationKind.ROTATION)
        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertGreaterEqual(rotation.metrics["fragment_rotation_pairs"], 3)
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])

    def test_changed_islands_are_resplit_after_stationary_connector_removed(self):
        import JoLight.vision_observations as vo
        old_changed = np.zeros((160, 160), dtype=bool)
        new_changed = np.zeros_like(old_changed)
        cx = cy = 80
        offsets = [(-32,-18),(-24,14),(-16,-30),(-8,26),(-4,-20),(10,32),(18,-26),
                   (26,20),(30,-10),(-28,6),(-14,34),(6,-34),(22,28),(34,4)]
        old_points = []
        new_points = []
        for dx, dy in offsets:
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            old_changed[y, x:x+2] = True
            new_changed[ny, nx:nx+2] = True
            old_points.append((y, x))
            new_points.append((ny, nx))
        connector = np.zeros_like(old_changed)
        connector[:, 5] = True
        for y, x in old_points + new_points:
            connector[y, 5:x] = True
        old = old_changed | connector
        new = new_changed | connector
        observed, angle, matches, eligible, _ = vo._common_center_rotation_evidence(
            old, new, 90.0, reference_changed=old_changed, current_changed=new_changed)
        self.assertTrue(observed)
        self.assertEqual(angle, 90.0)
        self.assertGreaterEqual(matches, 12)
        self.assertEqual(eligible, 14)

    def test_singleton_unmatched_fragments_count_against_rotation_coherence(self):
        import JoLight.vision_observations as vo
        old = np.zeros((160, 160), dtype=bool)
        new = np.zeros_like(old)
        cx = cy = 80
        offsets = [(-25,-5),(-18,12),(-10,-22),(-6,18),(-14,7),
                   (25,5),(18,-12),(10,22),(6,-18),(14,-7)]
        for dx, dy in offsets:
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            old[y, x:x+2] = True
            new[ny, nx:nx+2] = True
        added = 0
        for y in range(6, 155, 10):
            for x in range(6, 155, 10):
                if added >= 50:
                    break
                y0, y1 = max(0, y-1), min(new.shape[0], y+2)
                x0, x1 = max(0, x-1), min(new.shape[1], x+2)
                if new[y0:y1, x0:x1].any():
                    continue
                new[y, x] = True
                added += 1
            if added >= 50:
                break
        self.assertEqual(added, 50)
        observed, angle, matches, eligible, _ = vo._common_center_rotation_evidence(
            old, new, 90.0, reference_changed=old, current_changed=new)
        self.assertEqual(matches, 10)
        self.assertEqual(eligible, 60)
        self.assertFalse(observed)
        self.assertIsNone(angle)

    def test_random_singletons_do_not_corroborate_rotation_transform(self):
        import JoLight.vision_observations as vo
        size = 240
        old = np.zeros((size, size), dtype=bool)
        new = np.zeros_like(old)
        center = np.array((120.0, 120.0))
        radians = np.deg2rad(175.0)
        rotation = np.array(((np.cos(radians), -np.sin(radians)),
                             (np.sin(radians), np.cos(radians))))
        fit_offsets = ((-54, -31), (42, -27), (12, 63))
        reserved: list[tuple[int, int]] = []
        for dx, dy in fit_offsets:
            point = center + np.array((dx, dy), dtype=float)
            target = (point - center) @ rotation.T + center
            x, y = int(round(point[0])), int(round(point[1]))
            nx, ny = int(round(target[0])), int(round(target[1]))
            old[y, x:x+2] = True
            new[ny, nx:nx+2] = True
            reserved.extend(((y, x), (ny, nx)))

        candidates = [
            (y, x) for y in range(2, size-2, 2) for x in range(2, size-2, 2)
            if all(abs(y-ry) > 3 or abs(x-rx) > 3 for ry, rx in reserved)
        ]
        rng = np.random.default_rng(4178005726)
        chosen = rng.choice(len(candidates), size=6000, replace=False)
        for index in chosen[:3000]:
            y, x = candidates[int(index)]
            old[y, x] = True
        for index in chosen[3000:]:
            y, x = candidates[int(index)]
            new[y, x] = True

        observed, angle, matches, eligible, _ = vo._common_center_rotation_evidence(
            old, new, 175.0, reference_changed=old, current_changed=new)

        self.assertGreaterEqual(eligible, 3000)
        self.assertGreaterEqual(matches / eligible, .6)
        self.assertFalse(observed)
        self.assertIsNone(angle)


    def test_common_center_rotation_matches_coherent_singleton_fragments(self):
        import JoLight.vision_observations as vo
        old = np.zeros((160, 160), dtype=bool)
        new = np.zeros_like(old)
        cx = cy = 80
        fit_offsets = [(-25,-5),(-18,12),(-10,-22),(-6,18),(-14,7),
                       (25,5),(18,-12),(10,22),(6,-18),(14,-7)]
        for dx, dy in fit_offsets:
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            old[y, x:x+2] = True
            new[ny, nx:nx+2] = True
        singleton_offsets = [(-35,-20),(-33,0),(-30,20),(-22,30),(-12,36),
                             (0,35),(12,36),(22,30),(30,20),(33,0),
                             (35,-20),(25,-30),(10,-38),(-10,-38),(-25,-30),
                             (-38,-8),(38,8),(-5,28),(5,-28),(28,-5)]
        for dx, dy in singleton_offsets:
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            old[y, x] = True
            new[ny, nx] = True
        observed, angle, matches, eligible, _ = vo._common_center_rotation_evidence(
            old, new, 90.0, reference_changed=old, current_changed=new)
        self.assertTrue(observed)
        self.assertEqual(angle, 90.0)
        self.assertEqual(matches, 30)
        self.assertEqual(eligible, 30)

    def test_crop_biased_centroid_translation_searches_true_shift(self):
        base = np.array([
            [0,1,1,1,0],
            [0,0,0,0,0],
            [0,0,0,0,1],
            [0,0,1,0,1],
            [1,1,1,1,0],
        ], dtype=float)
        variants = [
            base, np.rot90(base, 1), np.rot90(base, 2), np.rot90(base, 3),
            np.fliplr(base), np.flipud(base),
            np.rot90(np.fliplr(base), 1), np.rot90(np.flipud(base), 1),
        ]
        old = np.zeros((200, 200, 3), dtype=float)
        edge_positions = (193, 194, 195, 195, 193, 194, 195, 195)
        for index, (shape, x) in enumerate(zip(variants, edge_positions)):
            y = 8 + index * 22
            old[y:y+5, x:x+5] = shape[:, :, None]
        new = np.zeros_like(old)
        new[:, 3:] = old[:, :-3]

        reference = prepare_reference(sample(old, "crop-biased-shift-old"), "crop-biased-shift-ref")
        rotation = by_kind(
            compare_frame(reference, sample(new, "crop-biased-shift-new")),
            ObservationKind.ROTATION)

        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])
        self.assertEqual(rotation.metrics["projection_translation_shift_px"], (3, 0))
        self.assertGreaterEqual(rotation.metrics["projection_translation_score"], .9)
        self.assertTrue(rotation.metrics["projection_translation_degenerate"])

    def test_clipped_shape_varying_translation_is_not_rotation(self):
        base = np.array([
            [0,1,1,1,0],
            [0,0,0,0,0],
            [0,0,0,0,1],
            [0,0,1,0,1],
            [1,1,1,1,0],
        ], dtype=float)
        variants = [
            base, np.rot90(base, 1), np.rot90(base, 2), np.rot90(base, 3),
            np.fliplr(base), np.flipud(base),
            np.rot90(np.fliplr(base), 1), np.rot90(np.flipud(base), 1),
        ]
        old = np.zeros((96, 96, 3), dtype=float)
        for index, shape in enumerate(variants):
            y = 4 + index * 11
            old[y:y+5, 90:95] = shape[:, :, None]
        new = np.zeros_like(old)
        new[:, 3:] = old[:, :-3]
        reference = prepare_reference(sample(old, "clipped-translation-old"), "clipped-translation-ref")
        rotation = by_kind(
            compare_frame(reference, sample(new, "clipped-translation-new")),
            ObservationKind.ROTATION)
        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertGreaterEqual(rotation.metrics["fragment_rotation_pairs"], 3)
        self.assertGreaterEqual(rotation.metrics["projection_translation_score"], .9)
        self.assertTrue(rotation.metrics["projection_translation_degenerate"])
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])

    def test_multiple_isolated_hot_pixels_do_not_report_emitter_on(self):
        frame = np.zeros((480, 640, 3), dtype=float)
        hot_pixels = ((40, 50), (40, 250), (40, 450), (180, 120),
                      (180, 360), (320, 50), (320, 250), (320, 450))
        for y, x in hot_pixels:
            frame[y, x] = .8

        reference = prepare_reference(sample(frame, "isolated-hot-old"), "isolated-hot-ref")
        emitter = by_kind(
            compare_frame(reference, sample(frame.copy(), "isolated-hot-new")),
            ObservationKind.EMITTER)

        self.assertEqual(emitter.status, ObservationStatus.NO_RESPONSE)
        self.assertEqual(emitter.metrics["emitter_support_pixels"], 8)
        self.assertEqual(emitter.metrics["emitter_largest_support"], 1)
        self.assertEqual(emitter.value, "off")

    def test_connected_two_and_three_pixel_emitters_remain_on(self):
        for width in (2, 3):
            with self.subTest(width=width):
                frame = np.zeros((480, 640, 3), dtype=float)
                frame[123, 456:456+width] = .8
                reference = prepare_reference(sample(frame, f"tiny-connected-{width}-old"),
                                              f"tiny-connected-{width}-ref")
                emitter = by_kind(
                    compare_frame(reference, sample(frame.copy(), f"tiny-connected-{width}-new")),
                    ObservationKind.EMITTER)
                self.assertEqual(emitter.status, ObservationStatus.NO_RESPONSE)
                self.assertEqual(emitter.metrics["emitter_largest_support"], width)
                self.assertEqual(emitter.value, "on")

    def test_dense_regular_interior_texture_survives_noise_guard(self):
        old = np.zeros((480, 640, 3), dtype=float)
        old[160:320, 240:400] = .5
        new = old.copy()
        points = [(y, x) for y in range(161, 319, 3) for x in range(241, 399, 3)]
        for index, (y, x) in enumerate(points):
            new[y, x] = 1.0 if index % 2 == 0 else 0.0
        reference = prepare_reference(sample(old, "dense-regular-texture-old"), "dense-regular-texture-ref")
        texture = by_kind(
            compare_frame(reference, sample(new, "dense-regular-texture-new")),
            ObservationKind.TEXTURE)
        self.assertTrue(texture.metrics["fragmented_balanced_noise"])
        self.assertFalse(texture.metrics["changed_endpoint_support"])
        self.assertAlmostEqual(texture.metrics["changed_fraction"], .009144, places=6)
        self.assertAlmostEqual(texture.metrics["texture_variation_delta"], .009161, places=6)
        self.assertGreater(texture.metrics["interior_texture_component_density"], .03)
        self.assertEqual(texture.status, ObservationStatus.OBSERVED)
        self.assertTrue(texture.value["changed"])

    def test_scattered_red_green_artifacts_do_not_bypass_fragmented_noise(self):
        old = np.full((480, 640, 3), .5, dtype=float)
        new = old.copy()
        points = [(y, x) for y in range(10, 410, 20) for x in range(10, 410, 20)]
        for index, (y, x) in enumerate(points):
            new[y, x] = (1.0, 0.0, 0.0) if index % 2 == 0 else (0.0, 1.0, 0.0)

        reference = prepare_reference(sample(old, "scattered-chroma-old"), "scattered-chroma-ref")
        results = compare_frame(reference, sample(new, "scattered-chroma-new"))

        for kind in (ObservationKind.BRIGHTNESS, ObservationKind.COLOR, ObservationKind.ACTIVE_ROI):
            with self.subTest(kind=kind):
                result = by_kind(results, kind)
                self.assertEqual(result.status, ObservationStatus.NO_RESPONSE)
                self.assertTrue(result.metrics["fragmented_balanced_noise"])
                self.assertFalse(result.metrics["strong_chroma_evidence"])
                self.assertIn("fragmented_balanced_noise", result.reason_codes)

    def test_random_dense_interior_pixels_do_not_form_texture_lattice(self):
        old = np.zeros((480, 640, 3), dtype=float)
        old[160:320, 240:400] = .5
        new = old.copy()
        rng = np.random.default_rng(4178005721)
        selected = rng.choice(160 * 160, size=1800, replace=False)
        for index, flat_index in enumerate(selected):
            y, x = divmod(int(flat_index), 160)
            new[160+y, 240+x] = 1.0 if index % 2 == 0 else 0.0

        reference = prepare_reference(sample(old, "random-texture-old"), "random-texture-ref")
        texture = by_kind(
            compare_frame(reference, sample(new, "random-texture-new")),
            ObservationKind.TEXTURE)

        self.assertTrue(texture.metrics["fragmented_balanced_noise"])
        self.assertFalse(texture.metrics["changed_endpoint_support"])
        self.assertEqual(texture.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(texture.value["changed"])
        self.assertIn("fragmented_balanced_noise", texture.reason_codes)


    def test_translation_entering_crop_is_not_rotation(self):
        base = np.array([
            [0,1,1,1,0],
            [0,0,0,0,0],
            [0,0,0,0,1],
            [0,0,1,0,1],
            [1,1,1,1,0],
        ], dtype=float)
        variants = [
            base, np.rot90(base, 1), np.rot90(base, 2), np.rot90(base, 3),
            np.fliplr(base), np.flipud(base),
            np.rot90(np.fliplr(base), 1), np.rot90(np.flipud(base), 1),
        ]
        full = np.zeros((200, 200, 3), dtype=float)
        edge_positions = (193, 194, 195, 195, 193, 194, 195, 195)
        for index, (shape, x) in enumerate(zip(variants, edge_positions)):
            y = 8 + index * 22
            full[y:y+5, x:x+5] = shape[:, :, None]
        clipped = np.zeros_like(full)
        clipped[:, 3:] = full[:, :-3]

        reference = prepare_reference(
            sample(clipped, "entering-crop-old"), "entering-crop-ref")
        rotation = by_kind(
            compare_frame(reference, sample(full, "entering-crop-new")),
            ObservationKind.ROTATION)

        self.assertTrue(rotation.metrics["changed_endpoint_support"])
        self.assertEqual(rotation.metrics["projection_translation_shift_px"], (-3, 0))
        self.assertGreaterEqual(rotation.metrics["projection_translation_score"], .9)
        self.assertTrue(rotation.metrics["projection_translation_degenerate"])
        self.assertEqual(rotation.status, ObservationStatus.NO_RESPONSE)
        self.assertFalse(rotation.value["rotated"])

    def test_disconnected_two_pixel_chroma_pairs_remain_noise(self):
        old = np.full((480, 640, 3), .5, dtype=float)
        new = old.copy()
        points = [(y, x) for y in range(10, 210, 20) for x in range(10, 410, 20)]
        red, green = np.array((1.0, 0.0, 0.0)), np.array((0.0, 1.0, 0.0))
        for index, (y, x) in enumerate(points):
            new[y, x:x+2] = red if index % 2 == 0 else green

        reference = prepare_reference(sample(old, "two-pixel-chroma-old"), "two-pixel-chroma-ref")
        results = compare_frame(reference, sample(new, "two-pixel-chroma-new"))
        brightness = by_kind(results, ObservationKind.BRIGHTNESS)

        self.assertEqual(brightness.metrics["strong_chroma_largest_support"], 2)
        self.assertGreater(brightness.metrics["strong_chroma_connected_ratio"], .9)
        self.assertFalse(brightness.metrics["strong_chroma_evidence"])
        self.assertTrue(brightness.metrics["fragmented_balanced_noise"])
        for kind in (ObservationKind.BRIGHTNESS, ObservationKind.COLOR, ObservationKind.ACTIVE_ROI):
            with self.subTest(kind=kind):
                result = by_kind(results, kind)
                self.assertEqual(result.status, ObservationStatus.NO_RESPONSE)
                self.assertIn("fragmented_balanced_noise", result.reason_codes)

    def test_exact_half_turn_is_in_fallback_rotation_search(self):
        import JoLight.vision_observations as vo
        old = np.zeros((400, 400), dtype=bool)
        new = np.zeros_like(old)
        cx = cy = 200
        offsets = [
            (120,-110),(135,-85),(145,-55),(150,-25),(148,5),(140,35),(128,65),
            (112,90),(95,112),(78,130),(60,145),(40,152),(20,148),(5,138),
        ]
        for dx, dy in offsets:
            x, y = cx + dx, cy + dy
            nx, ny = cx - dx, cy - dy
            old[y, x:x+2] = True
            new[ny, nx:nx+2] = True

        observed, angle, matches, eligible, _ = vo._common_center_rotation_evidence(
            old, new, 0.0, reference_changed=old, current_changed=new)

        self.assertTrue(observed)
        self.assertEqual(angle, 180.0)
        self.assertEqual(matches, eligible)
        self.assertEqual(eligible, len(offsets))

    def test_localized_random_singletons_do_not_corroborate_rotation(self):
        import JoLight.vision_observations as vo
        size = 400
        old = np.zeros((size, size), dtype=bool)
        new = np.zeros_like(old)
        cx = cy = 200
        fit_offsets = ((-28,-16),(-20,22),(-8,-30),(12,28),(24,-20),(30,10))
        reserved: list[tuple[int, int]] = []
        for dx, dy in fit_offsets:
            x, y = cx + dx, cy + dy
            nx, ny = cx - dy, cy + dx
            old[y, x:x+2] = True
            new[ny, nx:nx+2] = True
            reserved.extend(((y, x), (ny, nx)))

        candidates = [
            (y, x)
            for y in range(164, 237, 4)
            for x in range(164, 237, 4)
            if all(abs(y-ry) > 3 or abs(x-rx) > 3 for ry, rx in reserved)
        ]
        rng = np.random.default_rng(4180591235)
        chosen = rng.choice(len(candidates), size=200, replace=False)
        for index in chosen[:100]:
            y, x = candidates[int(index)]
            old[y, x] = True
        for index in chosen[100:]:
            y, x = candidates[int(index)]
            new[y, x] = True

        observed, angle, matches, eligible, _ = vo._common_center_rotation_evidence(
            old, new, 90.0, reference_changed=old, current_changed=new)

        self.assertGreaterEqual(matches / eligible, .6)
        self.assertFalse(observed)
        self.assertIsNone(angle)

    def test_uniform_prepared_background_is_not_emitter_support(self):
        background = np.full((64, 64, 3), .04, dtype=float)
        reference = prepare_reference(
            sample(background, "ambient-background-old"), "ambient-background-ref")
        emitter = by_kind(
            compare_frame(reference, sample(background.copy(), "ambient-background-new")),
            ObservationKind.EMITTER)

        self.assertEqual(emitter.status, ObservationStatus.NO_RESPONSE)
        self.assertEqual(emitter.metrics["emitter_support_pixels"], 0)
        self.assertEqual(emitter.metrics["emitter_largest_support"], 0)
        self.assertEqual(emitter.value, "off")


if __name__ == "__main__":
    unittest.main()
