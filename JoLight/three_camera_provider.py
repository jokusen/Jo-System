# SPDX-License-Identifier: EUPL-1.2
"""Original three-role camera observation orchestration, with explicit sources.

Existing public camera adapters own their connections and bounded operations.
No discovery, auto-connect, camera settings, fixture responses or light output.
The caller explicitly hands over the already opened source objects and calls
capture; the provider owns their release. Frame and route checks are software
receipts, not authenticated hardware identities or optical synchronization.
"""
from __future__ import annotations

from dataclasses import asdict, replace
import hashlib
import threading
import time
from typing import Mapping

from .camera_capture import _bgr, decode_jpeg
from .camera_observation import CameraObservation, utc_now
from .jocam_endpoints import _device_id
from .kicam_transport import InvokeRecoveryError, UnifiedFrame
from .vision import FrameAnalyzer

ROLES = ("calcam","kicam_left","kicam_right")
_KICAM_ROLES = ROLES[1:]
_METRICS = ("brightness","saturation","dominant_rgb","bright_fraction",
            "overexposed_fraction","centroid_x","centroid_y","motion",
            "sharpness","signal_to_noise","local_contrast")
_ROUTES = {"network_primary","usb_primary","usb_fallback","unavailable","not_checked","closed"}
_PRIMARY_ERRORS = {"network timeout","network unavailable","KiCam stable identity mismatch",
                   "invalid network response"}


class ThreeCameraObservationProvider:
    """One CalCam fresh preview and two serialized KiCam observations.

    Expected IDs are explicit and distinct, including absent sources. The
    CalCam ID is the public preview adapter's local route identity; the
    KiCam IDs are the transport-reported IDs. Neither is authentication.
    """
    def __init__(self, expected_ids, *, calcam=None, kicams=None,
                 provenance="JoLight-public-three-camera", timeout=3.0):
        if not isinstance(expected_ids,Mapping) or set(expected_ids) != set(ROLES):
            raise ValueError("explicit three-role identity mapping required")
        self._ids = {r:_device_id(expected_ids[r]) for r in ROLES}
        if len(set(self._ids.values())) != len(ROLES):
            raise ValueError("duplicate expected camera identity")
        if kicams is None:
            kicams = {}
        if not isinstance(kicams,Mapping) or set(kicams)-set(_KICAM_ROLES):
            raise ValueError("invalid KiCam role bindings")
        self._sources = {"calcam":calcam, **{r:kicams.get(r) for r in _KICAM_ROLES}}
        present = [v for v in self._sources.values() if v is not None]
        if len({id(v) for v in present}) != len(present):
            raise ValueError("same source supplied to multiple roles")
        self._provenance = _device_id(provenance)
        if type(timeout) not in (int,float) or not 0 < timeout <= 10:
            raise ValueError("invalid preview timeout")
        self._timeout = timeout
        self._analyzers = {r:FrameAnalyzer() for r in ROLES}
        self._sequences = {}
        self._last_route = {}
        self._last_calcam_id = -1
        self._pair_index = 0
        self._session = None
        self._closed = False
        self._release_calls_ok = None
        self._lock = threading.Lock()

    def status(self):
        """Binding status only, no source call or connection assertion."""
        return {"closed":self._closed,"release_calls_ok":self._release_calls_ok,
                "device_authenticated":False,
                "roles":{r:{"bound":not self._closed and s is not None,
                            "expected_device_id":self._ids[r]}
                         for r,s in self._sources.items()}}

    def _features(self, role, image, transport):
        if self._last_route.get(role) != transport:
            self._analyzers[role] = FrameAnalyzer()
        self._last_route[role] = transport
        values = asdict(self._analyzers[role].analyze(image))
        return {key:values[key] for key in _METRICS if key in values}

    @staticmethod
    def _route(source):
        try:
            route = getattr(source,"route_state",None)
            primary = getattr(source,"last_primary_error",None)
        except Exception:
            return None,{}
        return (route if isinstance(route,str) and route in _ROUTES else None,
                {"primary_error":primary} if isinstance(primary,str) and primary in _PRIMARY_ERRORS else {})

    def _error(self, role, measurement, session, reason, exc=None):
        self._analyzers[role] = FrameAnalyzer()
        source = self._sources[role]
        route, diagnostics = self._route(source) if role != "calcam" else (None,{})
        transport = ("preview" if role == "calcam" and source is not None else
                     "network" if route == "network_primary" else
                     "serial" if route in {"usb_primary","usb_fallback"} else "none")
        attempts = 1
        timeouts = int(isinstance(exc,TimeoutError))
        if isinstance(exc,InvokeRecoveryError):
            if type(exc.attempts) is int and 1 <= exc.attempts <= 128:
                attempts = exc.attempts
            if type(exc.timeout_count) is int and 0 <= exc.timeout_count <= 128:
                timeouts = exc.timeout_count
        # Fixed category only: exception text may contain private endpoints.
        return CameraObservation.camera_error(
            observation_id=f"{measurement}:{role}", measurement_id=measurement,
            camera_role=role,camera_device_id=self._ids[role],source_type=role,
            transport=transport,session_id=session,software_provenance=self._provenance,
            error=reason,attempts=attempts,timeout_count=timeouts,
            route_state=route,transport_diagnostics=diagnostics)

    def _capture_calcam(self, measurement, session):
        role = "calcam"
        source = self._sources[role]
        if source is None:
            return self._error(role,measurement,session,"camera_not_bound")
        try:
            if source.camera_identity != self._ids[role]:
                raise ValueError("preview identity mismatch")
            boundary = source.frame_id
            if type(boundary) is not int or boundary < 0:
                raise ValueError("invalid preview publication ID")
            requested = utc_now()
            ok,image,frame_id = source.read_fresh(after_frame_id=boundary,timeout=self._timeout)
            received = utc_now()
            if source.camera_identity != self._ids[role]:
                raise ValueError("preview identity changed")
            current = source.frame_id
            if (ok is not True or type(frame_id) is not int or type(current) is not int or
                    not max(boundary,self._last_calcam_id) < frame_id <= current):
                raise ValueError("fresh preview not confirmed")
            image = _bgr(image).copy()
            features = self._features(role,image,"preview")
            self._last_calcam_id = frame_id
            return CameraObservation(
                observation_id=f"{measurement}:{role}",measurement_id=measurement,
                camera_role=role,camera_device_id=self._ids[role],source_type="calcam",
                transport="preview",request_time=requested,receive_time=received,
                session_id=session,software_provenance=self._provenance,
                width=image.shape[1],height=image.shape[0],
                content_hash=hashlib.sha256(image.tobytes()).hexdigest(),frame_valid=True,
                raw_inference={"backend":"calcam-preview","frame_hash_kind":"bgr_uint8",
                               "publication_id":frame_id,"device_authenticated":False},
                features=features)
        except Exception as exc:
            return self._error(role,measurement,session,"calcam_fresh_preview_unconfirmed",exc)

    def _capture_kicam(self, role, measurement, session):
        source = self._sources[role]
        if source is None:
            return self._error(role,measurement,session,"camera_not_bound")
        stage = "kicam_transport_unconfirmed"
        try:
            requested = utc_now()
            started = time.monotonic_ns()
            # Each supplied public transport owns identity checks and fallback.
            # Do not duplicate its serial/network identity or retry operations.
            frame = source.inference()
            finished = time.monotonic_ns()
            received = utc_now()
            stage = "kicam_identity_unconfirmed"
            if (not isinstance(frame,UnifiedFrame) or frame.device_id != self._ids[role]
                    or frame.role != role or frame.transport not in {"serial","network"}):
                raise ValueError("frame identity/role/transport mismatch")
            stage = "kicam_timing_unconfirmed"
            if (type(frame.request_monotonic_ns) is not int or
                    type(frame.receive_monotonic_ns) is not int or
                    not started <= frame.request_monotonic_ns <= frame.receive_monotonic_ns <= finished):
                raise ValueError("frame outside observation request")
            stage = "kicam_sequence_unconfirmed"
            key = (role,frame.transport)
            if frame.sequence is not None:
                if (type(frame.sequence) is not int or not 0 <= frame.sequence <= 2**63-1
                        or frame.sequence <= self._sequences.get(key,-1)):
                    raise ValueError("camera sequence repeated or regressed")
            stage = "kicam_jpeg_unconfirmed"
            image = decode_jpeg(frame.jpeg)
            stage = "kicam_geometry_unconfirmed"
            if ((frame.width is None)!=(frame.height is None) or
                    (frame.width is not None and
                     (type(frame.width) is not int or type(frame.height) is not int or
                      (frame.width,frame.height)!=(image.shape[1],image.shape[0])))):
                raise ValueError("reported and decoded frame geometry differ")
            stage = "kicam_analysis_unconfirmed"
            route,diagnostics = self._route(source)
            features = self._features(role,image,frame.transport)
            obs = CameraObservation.from_frame(frame,
                observation_id=f"{measurement}:{role}",measurement_id=measurement,
                session_id=session,software_provenance=self._provenance,
                source_type="kicam",features=features,route_state=route,
                transport_diagnostics=diagnostics)
            result = replace(obs,request_time=requested,receive_time=received,
                             width=image.shape[1],height=image.shape[0],
                             raw_inference={**obs.raw_inference,"frame_hash_kind":"jpeg",
                                            "frame_identity_reported":frame.frame_identity_reported is True,
                                            "device_authenticated":False})
            if frame.sequence is not None:
                self._sequences[key] = frame.sequence
            return result
        except Exception as exc:
            return self._error(role,measurement,session,stage,exc)

    def capture(self, *, measurement_id, session_id, pair_index=None):
        measurement = _device_id(measurement_id)
        session = _device_id(session_id)
        if pair_index is not None and (type(pair_index) is not int or pair_index<0):
            raise ValueError("invalid pair index")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("three-camera operation already active")
        try:
            if self._closed:
                raise RuntimeError("three-camera provider closed")
            if session != self._session:
                self._analyzers = {r:FrameAnalyzer() for r in ROLES}
                self._last_route.clear()
                self._session = session
            index = self._pair_index if pair_index is None else pair_index
            self._pair_index = index+1
            by_role = {"calcam":self._capture_calcam(measurement,session)}
            roles = _KICAM_ROLES if index%2==0 else _KICAM_ROLES[::-1]
            for role in roles:
                by_role[role] = self._capture_kicam(role,measurement,session)
            return tuple(by_role[r] for r in ROLES)
        finally:
            self._lock.release()

    def close(self):
        """Attempt all owned source releases once, including after an error."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("three-camera operation already active")
        try:
            if self._closed:
                return
            self._closed = True
            failed = False
            for role,source in self._sources.items():
                if source is None:
                    continue
                try:
                    result = source.release() if role=="calcam" else source.close()
                    if result is False:  # Existing preview adapters return False on timeout.
                        failed = True
                except Exception:
                    failed = True
            self._release_calls_ok = not failed
            if failed:
                raise RuntimeError("one or more camera releases unconfirmed")
        finally:
            self._lock.release()
