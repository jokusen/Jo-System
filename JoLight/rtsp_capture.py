"""JoLight network camera latest-frame adapter for a known trusted RTSP source.

The decoder belongs to one background thread. UI reads use only a current
memory copy. No device discovery, PTZ, recording, or process-wide FFmpeg changes.
"""
from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
import math
import threading
import time
from urllib.parse import urlsplit

import numpy as np


_LOCAL = tuple(IPv4Network(x) for x in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))


class NetworkCameraError(RuntimeError):
    pass


def normalize_rtsp_url(uri: str) -> str:
    """Validate an explicit credential-free local target, without guessing."""
    if (not isinstance(uri, str) or not 1 <= len(uri) <= 2048
            or any(ord(c) <= 32 or ord(c) >= 127 for c in uri)
            or any(c in uri for c in ("\\", "#", "?", "@"))):
        raise ValueError("invalid RTSP address")
    parsed = urlsplit(uri)
    if parsed.scheme != "rtsp" or not parsed.hostname:
        raise ValueError("explicit RTSP address required")
    address = IPv4Address(parsed.hostname)
    if not any(address in net for net in _LOCAL):
        raise ValueError("local RTSP address required")
    port = parsed.port if parsed.port is not None else 554
    if not 1 <= port <= 65535:
        raise ValueError("invalid RTSP port")
    return uri


def _open_capture(url):
    """Existing OpenCV/FFmpeg path, with no silent fallback to other backends."""
    try:
        import cv2
        params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000,
                  cv2.CAP_PROP_READ_TIMEOUT_MSEC, 3000]
        return cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)
    except Exception:
        raise NetworkCameraError("OpenCV/FFmpeg RTSP backend unavailable") from None


def _seconds(value, *, max_value, zero=False):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value > max_value or value < 0 or (not zero and value == 0)):
        raise ValueError("invalid timeout or age")
    return value


class NetworkCameraCapture:
    """Original VideoCapture-like latest-frame worker, with bounded retries.

    The known camera and decoder must be trusted, including any network
    routing performed by the decoder. No credentials in this interface.
    """
    def __init__(self, rtsp_url: str, *, reconnects: int = 2,
                 max_age: float = 4.0, _opener=None):
        self._url = normalize_rtsp_url(rtsp_url)
        if type(reconnects) is not int or not 0 <= reconnects <= 5:
            raise ValueError("invalid reconnect count")
        self._age = _seconds(max_age, max_value=30)
        self._reconnects = reconnects
        self._opener = _open_capture if _opener is None else _opener
        self._changed = threading.Condition()
        self._stop = threading.Event()
        self._frame = None
        self._frame_time = 0.0
        self._status = "connecting"
        self._last_error = None
        self._thread = threading.Thread(target=self._worker, name="JoLight-RTSP", daemon=True)
        self._thread.start()

    @property
    def status(self):
        with self._changed:
            return self._status

    @property
    def last_error(self):
        with self._changed:
            return self._last_error

    def _fresh(self):
        return (not self._stop.is_set() and self._status == "streaming"
                and self._frame is not None
                and time.monotonic() - self._frame_time <= self._age)

    def _invalidate(self, status, error=None):
        with self._changed:
            self._frame = None
            self._frame_time = 0.0
            if self._stop.is_set() and status not in ("closed", "cleanup_failed"):
                self._status = "closing"
            else:
                self._status = status
            self._last_error = error
            self._changed.notify_all()

    def _worker(self):
        for attempt in range(self._reconnects + 1):
            if self._stop.is_set():
                break
            cap = None
            cleanup_failed = False
            self._invalidate("connecting")
            try:
                cap = self._opener(self._url)
                if cap is None or not cap.isOpened():
                    raise NetworkCameraError("RTSP stream not opened")
                while not self._stop.is_set():
                    ok, frame = cap.read()
                    if (not ok or not isinstance(frame, np.ndarray)
                            or frame.dtype != np.uint8 or frame.ndim != 3
                            or frame.shape[2] != 3 or not frame.size
                            or frame.nbytes > 64 * 1024 * 1024):
                        raise NetworkCameraError("RTSP frame unavailable or invalid")
                    # Backend may recycle its buffer. Neither it nor a UI
                    # consumer owns the published copy.
                    image = frame.copy()
                    with self._changed:
                        if self._stop.is_set():
                            break
                        self._frame = image
                        self._frame_time = time.monotonic()
                        self._status = "streaming"
                        self._last_error = None
                        self._changed.notify_all()
            except Exception:
                # Do not expose a URL, camera data or backend exception.
                self._invalidate("retry_wait", "RTSP stream interrupted")
            finally:
                # Invalidate before any potentially blocking decoder cleanup.
                self._invalidate("retry_wait", self.last_error)
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        cleanup_failed = True
                if cleanup_failed:
                    self._invalidate("cleanup_failed", "RTSP decoder cleanup unconfirmed")
                    return
            if self._stop.is_set():
                break
            if attempt < self._reconnects:
                self._stop.wait(0.6)
        if self._stop.is_set():
            self._invalidate("closed")
        else:
            self._invalidate("failed", "RTSP stream unavailable")

    def read(self):
        """Return (ok, image copy); never call the decoder on the UI thread."""
        with self._changed:
            if not self._fresh():
                return False, None
            return True, self._frame.copy()

    def isOpened(self):
        """Report current frame readiness, not a formerly successful open."""
        with self._changed:
            return self._fresh()

    def wait_ready(self, timeout: float = 7.0):
        deadline = time.monotonic() + _seconds(timeout, max_value=30, zero=True)
        with self._changed:
            while not self._fresh():
                remaining = deadline - time.monotonic()
                if (remaining <= 0 or self._stop.is_set()
                        or self._status in ("failed", "closed", "cleanup_failed")):
                    return False
                self._changed.wait(remaining)
            return True

    def release(self, timeout: float = 1.2) -> bool:
        """Invalidate immediately; False means decoder shutdown is unconfirmed."""
        timeout = _seconds(timeout, max_value=30, zero=True)
        self._stop.set()
        with self._changed:
            self._frame = None
            self._frame_time = 0.0
            if self._status not in ("closed", "cleanup_failed"):
                self._status = "closing" if self._thread.is_alive() else "closed"
            self._changed.notify_all()
        self._thread.join(timeout)
        with self._changed:
            if self._thread.is_alive() or self._status == "cleanup_failed":
                return False
            self._status = "closed"
            self._changed.notify_all()
            return True


def open_rtsp_camera(rtsp_url: str, *, timeout: float = 7.0, **kwargs):
    """Wait for a first fresh frame or stop the single background worker."""
    _seconds(timeout, max_value=30, zero=True)
    capture = NetworkCameraCapture(rtsp_url, **kwargs)
    if not capture.wait_ready(timeout):
        if not capture.release():
            raise NetworkCameraError("RTSP startup failed; decoder shutdown unconfirmed")
        raise NetworkCameraError("RTSP stream not ready")
    return capture
