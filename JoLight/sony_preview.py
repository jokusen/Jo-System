"""Existing Sony Wi-Fi preview interface using the bounded Sony client.

The user selects an explicit trusted local camera endpoint and owns live view.
No implicit discovery-to-open, startRecMode, capture recording or reconnect.
"""
from __future__ import annotations

import threading

from .sony_camera_client import SonyClient, SonyCameraError, _route, _local_ip
from .camera_capture import local_camera_identity, LatestFrame, decode_jpeg, camera_available


class SonyWifiCapture:
    startup_timeout_s=10.0
    failure_limit=100

    def __init__(self,endpoint,interface_ip=None,interface_name=None):
        if not endpoint:
            raise ValueError("choose a Sony camera endpoint explicitly")
        self._client=SonyClient(endpoint,source_ip=interface_ip,timeout=2.0)
        if not camera_available():
            raise SonyCameraError("OpenCV is required for Sony preview")
        self.network_summary="Sony • explicit local preview"
        self.camera_identity=local_camera_identity("sony",_route(endpoint)+(_local_ip(interface_ip) if interface_ip is not None else None,))
        self.last_error=None
        self._remote_stop_confirmed=False
        self._frames=LatestFrame(max_age=1.5)
        self._stop=threading.Event()
        self._thread=threading.Thread(target=self._worker,name="JoLight-Sony",daemon=True)
        self._thread.start()

    def _worker(self):
        try:
            if self._stop.is_set():
                self._remote_stop_confirmed=True
                return
            with self._client.preview_exclusive() as read:
                try:
                    while not self._stop.is_set():
                        packet=read()
                        image=decode_jpeg(packet.jpeg)
                        if not self._stop.is_set():
                            self._frames.publish(image)
                except (SonyCameraError,ValueError,RuntimeError,OSError):
                    self.last_error="Sony preview failed; waiting for remote cleanup"
            # The context exit separately confirms the remote stop.
            self._remote_stop_confirmed=True
        except (SonyCameraError,ValueError,RuntimeError,OSError):
            self.last_error="Sony preview or cleanup unconfirmed; inspect camera before reopening"
        finally:
            self._frames.close()
            self._stop.set()

    @property
    def frame_id(self):
        return self._frames.frame_id

    def read(self):
        return self._frames.read()

    def read_fresh(self,*,after_frame_id=None,timeout=3.0):
        return self._frames.read_fresh(after_frame_id=after_frame_id,timeout=timeout)

    def isOpened(self):
        return not self._stop.is_set() and self._thread.is_alive()

    def release(self):
        self._stop.set()
        self._frames.close()
        if self._thread is not threading.current_thread():
            self._thread.join(timeout=4.5)
            if self._thread.is_alive():
                self.last_error="Sony live-view cleanup pending; inspect camera before reopening"
        return not self._thread.is_alive() and self._remote_stop_confirmed


def open_sony_wifi_camera(endpoint=None,interface_ip=None,interface_name=None):
    if not endpoint:
        raise ValueError("choose a Sony camera endpoint explicitly")
    return SonyWifiCapture(endpoint,interface_ip,interface_name)
