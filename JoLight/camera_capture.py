"""Existing JoLight USB-camera acquisition and latest decoded preview frames.

Nothing opens a device on import. USB probing/opening is explicit; network
adapters reuse the same BGR/frame-freshness contract without device guessing.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time

import numpy as np
try:
    import cv2
except Exception:
    cv2 = None

from .calcam_stream import JpegStreamParser, MAX_CHUNK, MAX_JPEG_BYTES, SOF

MAX_PIXELS = 3840 * 2160
MAX_DIMENSION = 4096
MAX_CAMERA_INDEX = 31


def local_camera_identity(kind, route):
    """Stable local endpoint key; not cryptographic physical-device identity.

    Only normalized route fields without userinfo enter the key. It is not
    the display summary, and raw network addresses are not recorded.
    """
    if kind not in {"calcam","sony","rtsp"} or not isinstance(route,tuple) or not route:
        raise ValueError("invalid camera identity route")
    encoded=json.dumps(route,ensure_ascii=True,separators=(",",":")).encode("ascii")
    return kind+":"+hashlib.sha256(encoded).hexdigest()


def _bgr(frame):
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.ndim != 3 or frame.shape[2] != 3
            or min(frame.shape[:2]) < 1 or max(frame.shape[:2]) > MAX_DIMENSION
            or frame.shape[0] * frame.shape[1] > MAX_PIXELS):
        raise ValueError("invalid bounded BGR frame")
    return frame


def _jpeg_size(jpeg):
    # All real frame headers, including after progressive scans, are checked
    # before the allocating decoder. A second SOF is not an allowed preview.
    pos, entropy, dimensions = 2, False, None
    while pos < len(jpeg):
        if entropy:
            pos = jpeg.find(b"\xff", pos)
            if pos < 0:
                break
        if jpeg[pos] != 0xff:
            break
        while pos < len(jpeg) and jpeg[pos] == 0xff:
            pos += 1
        if pos >= len(jpeg):
            break
        marker = jpeg[pos]
        start = pos + 1
        if marker == 0xd9:
            if dimensions is not None and start == len(jpeg):
                return dimensions
            break
        if entropy and (marker == 0 or 0xd0 <= marker <= 0xd7):
            pos = start
            continue
        if start + 2 > len(jpeg):
            break
        length = int.from_bytes(jpeg[start:start + 2], "big")
        end = start + length
        if length < 2 or end > len(jpeg):
            break
        if marker in SOF:
            if length < 8 or dimensions is not None:
                raise ValueError("ambiguous JPEG frame header")
            height = int.from_bytes(jpeg[start + 3:start + 5], "big")
            width = int.from_bytes(jpeg[start + 5:start + 7], "big")
            if (not 1 <= width <= MAX_DIMENSION or not 1 <= height <= MAX_DIMENSION
                    or width * height > MAX_PIXELS):
                raise ValueError("JPEG pixel limit exceeded")
            dimensions = (height,width)
        entropy = marker == 0xda
        pos = end
    raise ValueError("JPEG dimensions unavailable")

def decode_jpeg(jpeg):
    if type(jpeg) is not bytes or not 128 <= len(jpeg) <= MAX_JPEG_BYTES:
        raise ValueError("invalid JPEG size")
    parser = JpegStreamParser()
    frames = []
    for pos in range(0, len(jpeg), MAX_CHUNK):
        frames.extend(parser.feed(jpeg[pos:pos + MAX_CHUNK]))
    parser.finish()
    if len(frames) != 1 or frames[0] != jpeg or parser.malformed_jpeg_frames:
        raise ValueError("invalid JPEG structure")
    height, width = _jpeg_size(jpeg)
    if cv2 is None:
        raise RuntimeError("OpenCV is required for camera preview")
    try:
        # Do not silently rotate a measurement frame according to EXIF.
        flags = cv2.IMREAD_COLOR | getattr(cv2, "IMREAD_IGNORE_ORIENTATION", 128)
        frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), flags)
    except Exception:
        raise ValueError("JPEG decode failed") from None
    if _bgr(frame).shape[:2] != (height, width):
        raise ValueError("decoded JPEG size differs from header")
    return frame


class LatestFrame:
    """Only a recent decoded BGR copy, with monotonic publication IDs.

    Clearing or closing invalidates the image immediately without reusing IDs.
    A newer publication ID is a software receipt, not proof of optical timing.
    """
    def __init__(self, *, max_age=2.0, clock=time.monotonic):
        if type(max_age) not in (int, float) or not math.isfinite(max_age) or not 0 < max_age <= 10:
            raise ValueError("invalid preview age")
        self._clock = clock
        self._max_age = max_age
        self._condition = threading.Condition()
        self._closed = False
        self._paused = False
        self._frame = None
        self._id = 0
        self._stamp = 0.0

    @property
    def frame_id(self):
        with self._condition:
            return self._id

    def publish(self, frame):
        copy = _bgr(frame).copy()
        with self._condition:
            if self._closed or self._paused:
                return False
            self._id += 1
            self._frame = copy
            self._stamp = self._clock()
            self._condition.notify_all()
            return True

    def _recent(self):
        return (not self._closed and not self._paused and self._frame is not None
                and 0 <= self._clock() - self._stamp <= self._max_age)

    def read(self):
        with self._condition:
            return (True, self._frame.copy()) if self._recent() else (False, None)

    def read_fresh(self, *, after_frame_id=None, timeout=3.0):
        if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0 <= timeout <= 10:
            raise ValueError("invalid preview wait")
        deadline = time.monotonic() + timeout
        with self._condition:
            boundary = self._id if after_frame_id is None else after_frame_id
            if type(boundary) is not int or boundary < 0:
                raise ValueError("invalid preview boundary")
            while not self._closed:
                if self._id > boundary and self._recent():
                    return True, self._frame.copy(), self._id
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._condition.wait(remaining)
            return False, None, boundary

    def wait_ready(self, timeout=4.0):
        return self.read_fresh(after_frame_id=0, timeout=timeout)[0]

    def clear(self):
        with self._condition:
            self._frame = None
            self._condition.notify_all()

    def pause(self):
        with self._condition:
            self._paused = True
            self._frame = None
            self._condition.notify_all()

    def resume(self):
        with self._condition:
            if not self._closed:
                self._paused = False
                self._condition.notify_all()

    def close(self):
        with self._condition:
            self._closed = True
            self._frame = None
            self._condition.notify_all()


def camera_available():
    return cv2 is not None


def _local_camera_backends():
    """Original deterministic Windows MSMF/DirectShow fallback."""
    if cv2 is None:
        return []
    out = []
    if os.name == "nt":
        for name in ("CAP_MSMF", "CAP_DSHOW"):
            value = getattr(cv2, name, None)
            if value is not None and value not in out:
                out.append(value)
    default = getattr(cv2, "CAP_ANY", 0)
    if default not in out:
        out.append(default)
    return out


def _index(value):
    if type(value) is not int or not 0 <= value <= MAX_CAMERA_INDEX:
        raise ValueError("explicit numeric USB camera index required")
    return value


def open_camera(index, width=1280, height=720):
    index = _index(index)
    if (type(width) is not int or type(height) is not int or
            not 1 <= width <= MAX_DIMENSION or not 1 <= height <= MAX_DIMENSION
            or width * height > MAX_PIXELS):
        raise ValueError("invalid camera resolution")
    if cv2 is None:
        raise RuntimeError("OpenCV is not installed")
    for backend in _local_camera_backends():
        cap = None
        opened = False
        try:
            cap = cv2.VideoCapture(index, backend)
            opened = cap is not None and bool(cap.isOpened())
            if opened:
                for prop, value in ((cv2.CAP_PROP_FRAME_WIDTH,width),
                                    (cv2.CAP_PROP_FRAME_HEIGHT,height),
                                    (cv2.CAP_PROP_BUFFERSIZE,1)):
                    try:
                        cap.set(prop,value)
                    except Exception:
                        pass
                return cap
        except Exception:
            pass
        finally:
            if cap is not None and not opened:
                try:cap.release()
                except Exception:pass
    raise RuntimeError("USB camera could not be opened")


def discover_cameras(limit=8):
    """Explicit bounded USB index probe; every probe handle is released."""
    if type(limit) is not int or not 1 <= limit <= MAX_CAMERA_INDEX+1:
        raise ValueError("invalid USB probe range")
    if cv2 is None:
        return []
    for backend in _local_camera_backends():
        found = []
        for index in range(limit):
            cap = None
            try:
                cap = cv2.VideoCapture(index, backend)
                if cap is not None and cap.isOpened():
                    found.append(index)
            except Exception:
                pass
            finally:
                if cap is not None:
                    try:cap.release()
                    except Exception:pass
        if found:
            return found
    return []
