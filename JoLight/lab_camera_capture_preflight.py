"""Explicit one-shot camera snapshot inspection for local JoLight tests.

Uses the already selected CalCam and KiCam snapshot adapters. No device
enumeration, persistent video, output, camera settings or calibration.
A successful frame receipt never proves physical identity, calibration,
fresh exposure or authorization to emit light.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time
from typing import Callable

from .calcam_http import CapturedJpeg
from .kicam_transport import UnifiedFrame
from .jocam_endpoints import _device_id
from .test_services import ServiceHealth


class CameraInspectionDenied(RuntimeError):
    """Sanitized fail-closed camera observation error."""


@dataclass(frozen=True, slots=True)
class CameraFrameQuality:
    """Descriptive 8-bit preview statistics, NEVER an optical calibration."""
    mean_luma_8bit: float
    stddev_luma_8bit: float
    p90_luma_8bit: float
    fraction_over_30: float
    fraction_saturated_250: float
    low_scene_variation: bool

    def to_dict(self) -> dict[str, float | bool]:
        return {
            "mean_luma_8bit": self.mean_luma_8bit,
            "stddev_luma_8bit": self.stddev_luma_8bit,
            "p90_luma_8bit": self.p90_luma_8bit,
            "fraction_over_30": self.fraction_over_30,
            "fraction_saturated_250": self.fraction_saturated_250,
            "low_scene_variation": self.low_scene_variation,
        }


@dataclass(frozen=True, slots=True)
class CameraCaptureEvidence:
    role: str
    device_id: str | None = field(repr=False)
    jpeg_bytes: int
    capture_monotonic: float
    frame_valid: bool
    transport: str
    quality: CameraFrameQuality | None = None



_MAX_JPEG_BYTES = 2_000_000
_REQUIRED_ROLES = frozenset({"calcam", "kicam_left", "kicam_right"})


def _known_id(value: str) -> str:
    try:
        return _device_id(value)
    except ValueError as exc:
        raise CameraInspectionDenied("KICAM_EXPECTED_ID_NOT_CANONICAL") from exc


def _jpeg_dimensions(payload: bytes) -> tuple[int, int] | None:
    """Read the frame header before handing compressed data to OpenCV."""
    if type(payload) is not bytes or not 128 <= len(payload) <= _MAX_JPEG_BYTES:
        return None
    if not payload.startswith(b"\xff\xd8") or not payload.endswith(b"\xff\xd9"):
        return None
    offset = 2
    sof = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}
    while offset < len(payload):
        if payload[offset] != 0xff:
            return None
        while offset < len(payload) and payload[offset] == 0xff:
            offset += 1
        if offset + 2 >= len(payload):
            return None
        marker = payload[offset]
        offset += 1
        if marker in (0x00, 0xd8, 0xd9, 0xda) or 0xd0 <= marker <= 0xd7:
            return None
        length = int.from_bytes(payload[offset:offset+2], "big")
        if length < 2 or offset + length > len(payload):
            return None
        if marker in sof:
            if length < 8:
                return None
            height = int.from_bytes(payload[offset+3:offset+5], "big")
            width = int.from_bytes(payload[offset+5:offset+7], "big")
            if not 1 <= height <= 4096 or not 1 <= width <= 4096:
                return None
            return width, height
        offset += length
    return None


def _analyze_jpeg_quality(payload: bytes) -> tuple[bool, CameraFrameQuality | None]:
    """Decode once, return only bounded scene statistics. Retain no image."""
    if (type(payload) is not bytes or not 128 <= len(payload) <= _MAX_JPEG_BYTES
            or not payload.startswith(bytes((0xff, 0xd8)))
            or not payload.endswith(bytes((0xff, 0xd9)))):
        return False, None
    dimensions = _jpeg_dimensions(payload)
    if dimensions is None:
        return False, None
    try:
        import cv2
        import numpy as np
        image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if (image is None or image.ndim != 3
                or not 1 <= image.shape[0] <= 4096
                or not 1 <= image.shape[1] <= 4096
                or (image.shape[1], image.shape[0]) != dimensions):
            return False, None
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        stdev = float(gray.std())
        quality = CameraFrameQuality(
            mean_luma_8bit=round(float(gray.mean()), 3),
            stddev_luma_8bit=round(stdev, 3),
            p90_luma_8bit=round(float(np.percentile(gray, 90)), 3),
            fraction_over_30=round(float((gray > 30).mean()), 6),
            fraction_saturated_250=round(float((gray >= 250).mean()), 6),
            # This is a scene-variation hint, NOT a camera-defect claim.
            # A correctly exposed dark reference may also have low variation.
            low_scene_variation=stdev < 5.0,
        )
        return True, quality
    except Exception:
        return False, None


def _valid_decodable_jpeg(payload: bytes) -> bool:
    return _analyze_jpeg_quality(payload)[0]



def _identity(source, role: str, expected: str) -> None:
    result = source.identify()
    if not isinstance(result, dict) or result.get("device_id") != expected or result.get("role") != role:
        raise CameraInspectionDenied("KICAM_ID_NOT_EXPECTED")


def _received_in_request(frame, started_ns: int) -> float:
    now = time.monotonic_ns()
    request, receive = frame.request_monotonic_ns, frame.receive_monotonic_ns
    if (type(request) is not int or type(receive) is not int
            or not started_ns <= request <= receive <= now):
        raise CameraInspectionDenied("CAMERA_RECEIPT_STALE_OR_INVALID")
    return receive / 1e9


class CameraInspection:
    """One-use inspection of explicit, independently selected adapters.

    The caller transfers ownership of both KiCam adapters for this one
    invocation. Closing them and any outstanding read is the worker's job.
    If the deadline expires, the caller gets no result and no further
    calls start after the worker notices cancellation. Never reuse these
    adapters concurrently or create another inspection while a read is active.
    """

    def __init__(self, calcam, left, right, left_id: str, right_id: str,
                 *, timeout_s: float = 28.0):
        self._left_id, self._right_id = _known_id(left_id), _known_id(right_id)
        if self._left_id == self._right_id or left is right:
            raise CameraInspectionDenied("KICAM_IDENTITIES_NOT_DISTINCT")
        if type(timeout_s) not in (int, float) or not math.isfinite(timeout_s) or not 0 < timeout_s <= 60:
            raise CameraInspectionDenied("CAMERA_PROBE_TIMEOUT_INVALID")
        self._calcam, self._left, self._right = calcam, left, right
        self._timeout_s = float(timeout_s)
        self._lock = threading.Lock()
        self._used = False

    def capture(self) -> tuple[CameraCaptureEvidence, ...]:
        """Run just once; no real show, inference, or output authorization."""
        with self._lock:
            if self._used:
                raise CameraInspectionDenied("CAMERA_INSPECTION_ALREADY_USED")
            self._used = True
        completed, cancelled = threading.Event(), threading.Event()
        results: list[tuple[CameraCaptureEvidence, ...]] = []
        errors: list[Exception] = []
        deadline = time.monotonic() + self._timeout_s

        def guard():
            if cancelled.is_set() or time.monotonic() >= deadline:
                raise CameraInspectionDenied("CAMERA_PROBE_ABSOLUTE_TIMEOUT")

        def worker():
            try:
                guard()
                start = time.monotonic_ns()
                frame = self._calcam.capture()
                guard()
                if (not isinstance(frame, CapturedJpeg) or frame.transport not in ("snapshot", "mjpeg")
                        or frame.camera_ready_reported is False
                        or frame.camera_ready_reported is not None and type(frame.camera_ready_reported) is not bool):
                    raise CameraInspectionDenied("CALCAM_RECEIPT_INVALID")
                received = _received_in_request(frame, start)
                valid, quality = _analyze_jpeg_quality(frame.jpeg)
                records = [CameraCaptureEvidence("calcam", None, len(frame.jpeg), received,
                           valid, "http_snapshot" if frame.transport == "snapshot" else "http_stream_frame", quality)]
                del frame
                for role, expected, source in (
                    ("kicam_left", self._left_id, self._left),
                    ("kicam_right", self._right_id, self._right),
                ):
                    guard()
                    _identity(source, role, expected)
                    guard()
                    start = time.monotonic_ns()
                    frame = source.snapshot()
                    guard()
                    if (not isinstance(frame, UnifiedFrame) or frame.role != role
                            or frame.device_id != expected or frame.transport not in ("serial", "network")):
                        raise CameraInspectionDenied("KICAM_RECEIPT_INVALID")
                    received = _received_in_request(frame, start)
                    valid, quality = _analyze_jpeg_quality(frame.jpeg)
                    guard()
                    _identity(source, role, expected)
                    records.append(CameraCaptureEvidence(role, expected, len(frame.jpeg), received,
                                   valid, "sscma_snapshot" if frame.transport == "serial" else "gateway_snapshot", quality))
                    del frame
                guard()
                results.append(tuple(records))
            except Exception as exc:
                errors.append(exc)
            finally:
                for source in (self._left, self._right):
                    try:
                        source.close()
                    except Exception as exc:
                        errors.append(exc)
                completed.set()

        threading.Thread(target=worker, daemon=True, name="LabCam-SnapshotOnly").start()
        if not completed.wait(self._timeout_s):
            cancelled.set()
            raise CameraInspectionDenied("CAMERA_PROBE_ABSOLUTE_TIMEOUT")
        if errors or not results:
            raise CameraInspectionDenied("CAMERA_PROBE_FAILED") from (errors[0] if errors else None)
        return results[0]


def verify_camera_capture_observations(
    evidence: tuple[CameraCaptureEvidence, ...],
    left_id: str, right_id: str, *,
    now_monotonic: float,
) -> bool:
    """Return if CalCam *reported* an ID; never prove authentic identity."""
    left = _known_id(left_id)
    right = _known_id(right_id)
    if left == right:
        raise CameraInspectionDenied("KICAM_IDENTITIES_NOT_DISTINCT")
    if (type(evidence) is not tuple or len(evidence) != 3
            or type(now_monotonic) not in (float, int)
            or not math.isfinite(now_monotonic)):
        raise CameraInspectionDenied("CAMERA_EVIDENCE_SHAPE_INVALID")
    records = {}
    for item in evidence:
        if type(item) is not CameraCaptureEvidence or type(item.role) is not str or item.role not in _REQUIRED_ROLES:
            raise CameraInspectionDenied("CAMERA_EVIDENCE_UNEXPECTED_ROLE")
        if item.role in records:
            raise CameraInspectionDenied("CAMERA_EVIDENCE_DUPLICATE_ROLE")
        if (type(item.jpeg_bytes) is not int or not 128 <= item.jpeg_bytes <= _MAX_JPEG_BYTES
                or type(item.frame_valid) is not bool or not item.frame_valid):
            raise CameraInspectionDenied("CAMERA_JPEG_NOT_VERIFIED")
        if (type(item.capture_monotonic) not in (float, int)
                or not math.isfinite(item.capture_monotonic)
                or not 0 <= now_monotonic - item.capture_monotonic <= 20):
            raise CameraInspectionDenied("CAMERA_CAPTURE_STALE")
        if item.transport not in ("http_snapshot", "http_stream_frame", "sscma_snapshot", "gateway_snapshot"):
            raise CameraInspectionDenied("CAMERA_TRANSPORT_NOT_EXPECTED")
        quality = item.quality
        if quality is not None:
            if type(quality) is not CameraFrameQuality or type(quality.low_scene_variation) is not bool:
                raise CameraInspectionDenied("CAMERA_QUALITY_INVALID")
            for number, maximum in (
                (quality.mean_luma_8bit, 255), (quality.stddev_luma_8bit, 255),
                (quality.p90_luma_8bit, 255), (quality.fraction_over_30, 1),
                (quality.fraction_saturated_250, 1),
            ):
                if type(number) not in (int, float) or not 0 <= number <= maximum:
                    raise CameraInspectionDenied("CAMERA_QUALITY_INVALID")
        records[item.role] = item
    if set(records) != _REQUIRED_ROLES:
        raise CameraInspectionDenied("CAMERA_ROLES_INCOMPLETE")
    if records["kicam_left"].device_id != left or records["kicam_right"].device_id != right:
        raise CameraInspectionDenied("KICAM_ID_NOT_EXPECTED")
    if (records["kicam_left"].transport not in ("sscma_snapshot", "gateway_snapshot")
            or records["kicam_right"].transport not in ("sscma_snapshot", "gateway_snapshot")
            or records["calcam"].transport not in ("http_snapshot", "http_stream_frame")):
        raise CameraInspectionDenied("CAMERA_ROLE_TRANSPORT_MISMATCH")
    reported_calcam = records["calcam"].device_id
    if reported_calcam is not None and (
        type(reported_calcam) is not str or
        not reported_calcam.strip() or reported_calcam != reported_calcam.strip()
        or reported_calcam in (left, right)
    ):
        raise CameraInspectionDenied("CALCAM_ID_NOT_CANONICAL")
    return reported_calcam is not None



def summarize_camera_capture(samples: tuple[CameraCaptureEvidence, ...], left_id: str,
                             right_id: str, *, now_monotonic: float) -> tuple[ServiceHealth, ...]:
    """Sanitized original service-health report; no image, IP or device ID."""
    calcam_id_reported = verify_camera_capture_observations(
        samples, left_id, right_id, now_monotonic=now_monotonic
    )
    by_role = {item.role: item for item in samples}
    frame_health = ServiceHealth(
        "local_camera_frames", "CAMERA_FRAMES_OBSERVED", True,
        {"verification": "camera_snapshot_request_only",
         "received_roles": sorted(by_role),
         "bytes_by_role": {role: by_role[role].jpeg_bytes for role in sorted(by_role)},
         "scene_statistics_by_role": {
             role: item.quality.to_dict()
             for role, item in sorted(by_role.items())
             if item.quality is not None
         },
         "scene_statistics_descriptive_only": True,
         "physical_calibration_proven": False, "output_authorized": False},
    )
    identity_health = ServiceHealth(
        "local_calcam_identity",
        "CALCAM_REPORTED_ID_UNAUTHENTICATED" if calcam_id_reported else "CALCAM_STABLE_ID_UNVERIFIED",
        False,
        {"verification": "unauthenticated_http", "stable_identity_proven": False},
    )

    return (
        frame_health, identity_health,
        ServiceHealth("local_camera_calibration", "CAMERA_CALIBRATION_UNVERIFIED", False,
                      {"verification": "physical_calibration_not_performed"}),
    )
