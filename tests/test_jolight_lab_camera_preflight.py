from __future__ import annotations
from dataclasses import asdict, replace
from datetime import datetime, timezone
import time
import threading
import unittest
from unittest.mock import patch
import cv2
import numpy as np
from JoLight.calcam_http import CapturedJpeg
from JoLight.kicam_transport import UnifiedFrame
from JoLight.lab_camera_capture_preflight import (
    CameraCaptureEvidence, CameraInspectionDenied, CameraInspection,
    verify_camera_capture_observations, summarize_camera_capture, _analyze_jpeg_quality,
)
def frame(role, identity, *, age=0.2, bytes_count=1800):
    return CameraCaptureEvidence(role, identity, bytes_count,
                                 capture_monotonic=100.0-age,
                                 frame_valid=True, transport=(
                                     "http_snapshot" if role == "calcam"
                                     else "sscma_snapshot"))



def jpeg():
    image = np.full((32, 32, 3), 30, dtype=np.uint8)
    image[8:24,8:24] = 230
    ok, raw = cv2.imencode(".jpg", image)
    assert ok
    return raw.tobytes()

class CalCam:
    def __init__(self): self.calls = 0
    def capture(self):
        self.calls += 1
        now = time.monotonic_ns()
        return CapturedJpeg(jpeg(), "snapshot", now-1, now, datetime.now(timezone.utc).isoformat(), True, 0)

class KiCam:
    def __init__(self, identity, role):
        self.identity, self.role = identity, role
        self.calls = []
        self.closed = False
    def identify(self):
        self.calls.append("identify")
        return {"device_id": self.identity, "role": self.role}
    def snapshot(self):
        self.calls.append("snapshot")
        now = time.monotonic_ns()
        return UnifiedFrame(self.identity, self.role, datetime.now(timezone.utc).isoformat(),
                            now-1, now, jpeg(), 32, 32, transport="serial")
    def close(self): self.closed = True

class CameraPreflightTests(unittest.TestCase):
    def test_fake_or_stale_frames_do_not_pass(self):
        evidence=(frame("calcam","calcam-1"),frame("kicam_left","left"),
                  frame("kicam_right","right"))
        verify_camera_capture_observations(evidence,"left","right",
                                           now_monotonic=100.0)
        failures=(
            evidence[:2],
            (evidence[0],evidence[1],frame("kicam_right","wrong")),
            (evidence[0],evidence[1],CameraCaptureEvidence(
                "kicam_right","right",0,99.8,False,"sscma_snapshot")),
            (evidence[0],evidence[1],CameraCaptureEvidence(
                "kicam_right","right",1700,79.0,True,"sscma_snapshot")),
            (evidence[0],evidence[1],frame("kicam_right","left")),
            (evidence[0],evidence[1],frame("kicam_right"," right")),
        )
        for case in failures:
            with self.subTest(case=case):
                with self.assertRaises(CameraInspectionDenied):
                    verify_camera_capture_observations(case,"left","right",
                                                       now_monotonic=100.0)

    def test_jpeg_markers_alone_do_not_count_as_decoded_frame(self):
        from JoLight.lab_camera_capture_preflight import _valid_decodable_jpeg
        self.assertFalse(_valid_decodable_jpeg(
            bytes((0xff, 0xd8)) + b"not-a-real-picture" + bytes((0xff, 0xd9))
        ))
        self.assertFalse(_valid_decodable_jpeg(b""))

    def test_preview_quality_is_metadata_not_camera_defect_or_calibration(self):
        import numpy as np
        import cv2
        from JoLight.lab_camera_capture_preflight import _analyze_jpeg_quality

        flat = np.full((240, 240, 3), 21, dtype=np.uint8)
        textured = flat.copy()
        textured[50:170, 80:180] = (200, 200, 200)
        for pixels, low_variation in ((flat, True), (textured, False)):
            with self.subTest(low_variation=low_variation):
                ok, jpeg = cv2.imencode(".jpg", pixels)
                self.assertTrue(ok)
                valid, quality = _analyze_jpeg_quality(jpeg.tobytes())
                self.assertTrue(valid)
                self.assertIsNotNone(quality)
                self.assertEqual(quality.low_scene_variation, low_variation)
                self.assertGreaterEqual(quality.p90_luma_8bit, 0.0)
                self.assertLessEqual(quality.p90_luma_8bit, 255.0)
                self.assertGreaterEqual(quality.fraction_saturated_250, 0.0)
                self.assertLessEqual(quality.fraction_saturated_250, 1.0)
        self.assertEqual(_analyze_jpeg_quality(b"not jpeg"), (False, None))


    def test_explicit_one_shot_cameras_and_sanitized_summary(self):
        cal, left, right = CalCam(), KiCam("left-demo", "kicam_left"), KiCam("right-demo", "kicam_right")
        inspection = CameraInspection(cal, left, right, "left-demo", "right-demo")
        self.assertEqual(cal.calls, 0)
        self.assertEqual(left.calls, [])
        frames = inspection.capture()
        self.assertEqual(cal.calls, 1)
        self.assertEqual(left.calls, ["identify", "snapshot", "identify"])
        self.assertEqual(right.calls, ["identify", "snapshot", "identify"])
        self.assertTrue(left.closed and right.closed)
        result = summarize_camera_capture(frames, "left-demo", "right-demo", now_monotonic=time.monotonic())
        self.assertTrue(result[0].ready)
        self.assertFalse(result[0].details["output_authorized"])
        self.assertFalse(result[1].ready)
        self.assertFalse(result[2].ready)
        self.assertNotIn("left-demo", str(result))
        self.assertNotIn("right-demo", str(result))
        self.assertIn("calcam", result[0].details["scene_statistics_by_role"])
        with self.assertRaises(CameraInspectionDenied):
            inspection.capture()

    def test_mismatch_and_timeout_do_not_start_next_camera(self):
        cal = CalCam()
        left, right = KiCam("wrong", "kicam_left"), KiCam("right-demo", "kicam_right")
        inspection = CameraInspection(cal, left, right, "left-demo", "right-demo")
        with self.assertRaises(CameraInspectionDenied):
            inspection.capture()
        self.assertNotIn("snapshot", left.calls)
        self.assertEqual(right.calls, [])
        self.assertTrue(left.closed and right.closed)
        left, right = KiCam("left-demo", "kicam_left"), KiCam("right-demo", "kicam_right")
        release = threading.Event()
        started = threading.Event()
        closed = threading.Event()
        old_close = left.close
        def close():
            old_close()
            closed.set()
        left.close = close
        original = left.snapshot
        def slow():
            started.set()
            release.wait(1)
            return original()
        left.snapshot = slow
        inspection = CameraInspection(CalCam(), left, right, "left-demo", "right-demo", timeout_s=.08)
        try:
            with self.assertRaises(CameraInspectionDenied):
                inspection.capture()
            self.assertTrue(started.is_set())
            with self.assertRaises(CameraInspectionDenied):
                inspection.capture()
        finally:
            release.set()
        self.assertTrue(closed.wait(1))
        self.assertEqual(right.calls, [])

    def test_malformed_quality_and_duplicate_calcam_identity_rejected(self):
        from JoLight.lab_camera_capture_preflight import CameraFrameQuality
        good = (frame("calcam", "cc"), frame("kicam_left", "left"), frame("kicam_right", "right"))
        for bad in (
            replace(good[0], quality=CameraFrameQuality(float("nan"), 1, 1, 0, 0, True)),
            replace(good[0], quality=CameraFrameQuality(1, 1, 1, 2, 0, True)),
            replace(good[0], device_id="left"),
        ):
            with self.subTest(bad=bad), self.assertRaises(CameraInspectionDenied):
                summarize_camera_capture((bad, *good[1:]), "left", "right", now_monotonic=100.0)

    def test_calcam_not_ready_receipt_does_not_start_kicam(self):
        cal, left, right = CalCam(), KiCam("left-demo", "kicam_left"), KiCam("right-demo", "kicam_right")
        original = cal.capture
        cal.capture = lambda: replace(original(), camera_ready_reported=False)
        with self.assertRaises(CameraInspectionDenied):
            CameraInspection(cal, left, right, "left-demo", "right-demo").capture()
        self.assertEqual(left.calls, [])
        self.assertEqual(right.calls, [])

    def test_jpeg_declared_huge_dimensions_rejected_before_decode(self):
        raw = bytearray(jpeg())
        # OpenCV emits baseline SOF0, length, precision, dimensions.
        pos = raw.index(b"\xff\xc0")
        raw[pos+5:pos+7] = b"\xff\xff"
        with patch("cv2.imdecode", side_effect=AssertionError("decode must not be called")) as decode:
            self.assertEqual(_analyze_jpeg_quality(bytes(raw)), (False, None))
            decode.assert_not_called()

if __name__ == "__main__":
    unittest.main()
