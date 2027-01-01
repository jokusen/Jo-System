"""Transport-neutral camera observation and deterministic evidence fusion.

Copied or injected observations only. No camera discovery, capture or output.
Observation provenance is reported by the caller, not authenticated hardware evidence.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import math
from typing import Any, Mapping
from .kicam_transport import UnifiedFrame

SCHEMA_VERSION = 1
CONTRACT = "jolight-camera-observation-v1"

class ResultState(str, Enum):
    VALID = "valid"
    UNCLEAR = "unclear"
    CONFLICTING = "conflicting"
    CAMERA_ERROR = "camera_error"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


_TRANSPORT_SENSITIVE_PARTS = ("password", "passwd", "token", "apikey", "api_key",
                              "secret", "credential", "credentials", "ssid")


def _sanitize_transport_diagnostics(value: Mapping[str, Any] | None) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, item in dict(value or {}).items():
        normalized = str(key).casefold().replace("-", "_")
        if any(part in normalized for part in _TRANSPORT_SENSITIVE_PARTS):
            continue
        if isinstance(item, Mapping):
            clean[str(key)] = _sanitize_transport_diagnostics(item)
        elif isinstance(item, str):
            folded = item.casefold()
            if (any(part in folded for part in _TRANSPORT_SENSITIVE_PARTS)
                    or ("://" in item and "@" in item)):
                clean[str(key)] = "redacted transport diagnostic"
            else:
                clean[str(key)] = item
        elif isinstance(item, (int, float, bool)) or item is None:
            clean[str(key)] = item
        else:
            clean[str(key)] = str(type(item).__name__)
    return clean


@dataclass(frozen=True, slots=True)
class CameraObservation:
    observation_id: str
    measurement_id: str
    camera_role: str
    camera_device_id: str
    source_type: str
    transport: str
    request_time: str
    receive_time: str
    session_id: str
    software_provenance: str
    width: int | None = None
    height: int | None = None
    content_hash: str | None = None
    frame_valid: bool = False
    jpeg_reference: str | None = None
    boxes: tuple[Any, ...] = ()
    perf: tuple[Any, ...] = ()
    raw_inference: Mapping[str, Any] = field(default_factory=dict)
    features: Mapping[str, Any] = field(default_factory=dict)
    attempts: int = 1
    timeout_count: int = 0
    recovered: bool = False
    health_state: str = "healthy"
    result_state: ResultState = ResultState.VALID
    error: str | None = None
    schema_version: int = SCHEMA_VERSION
    contract: str = CONTRACT
    route_state: str | None = None
    transport_diagnostics: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        identities = (self.observation_id, self.measurement_id, self.session_id,
                      self.camera_role, self.camera_device_id, self.source_type,
                      self.transport, self.software_provenance)
        if not all(isinstance(item, str) and item.strip() for item in identities):
            raise ValueError("observation, measurement, session and camera IDs are required")
        if type(self.frame_valid) is not bool or not isinstance(self.result_state, ResultState):
            raise ValueError("frame validity and result state must be typed")
        if type(self.attempts) is not int or self.attempts < 1 or type(self.timeout_count) is not int or self.timeout_count < 0:
            raise ValueError("invalid camera attempt counters")
        if self.schema_version != SCHEMA_VERSION or self.contract != CONTRACT:
            raise ValueError("unsupported camera observation contract")
        if self.result_state is ResultState.CAMERA_ERROR and not self.error:
            raise ValueError("camera_error requires an error")
        object.__setattr__(self, "transport_diagnostics",
                           _sanitize_transport_diagnostics(self.transport_diagnostics))

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["result_state"] = self.result_state.value
        return value

    @classmethod
    def from_frame(cls, frame: UnifiedFrame, *, observation_id: str,
                   measurement_id: str, session_id: str,
                   software_provenance: str, source_type: str | None = None,
                   features: Mapping[str, Any] | None = None,
                   route_state: str | None = None,
                   transport_diagnostics: Mapping[str, Any] | None = None) -> "CameraObservation":
        return cls(observation_id, measurement_id, frame.role or "unknown",
                   frame.device_id, source_type or frame.role or "kicam",
                   frame.transport, frame.captured_at, utc_now(), session_id,
                   software_provenance, frame.width, frame.height, frame.sha256,
                   True, None, frame.inference, frame.perf,
                   {"backend": frame.backend, "provenance": frame.provenance},
                   dict(features or {}), frame.attempts, frame.timeout_count,
                   frame.recovered, frame.recovery_health_state or "healthy",
                   route_state=route_state,
                   transport_diagnostics=dict(transport_diagnostics or {}))

    @classmethod
    def camera_error(cls, *, observation_id: str, measurement_id: str,
                     camera_role: str, camera_device_id: str, source_type: str,
                     transport: str, session_id: str, software_provenance: str,
                     error: str, timeout_count: int = 0,
                     attempts: int = 1, health_state: str = "camera_error",
                     route_state: str | None = None,
                     transport_diagnostics: Mapping[str, Any] | None = None) -> "CameraObservation":
        now = utc_now()
        return cls(observation_id, measurement_id, camera_role, camera_device_id,
                   source_type, transport, now, now, session_id,
                   software_provenance, attempts=attempts,
                   timeout_count=timeout_count, health_state=health_state,
                   result_state=ResultState.CAMERA_ERROR, error=str(error),
                   route_state=route_state,
                   transport_diagnostics=dict(transport_diagnostics or {}))


@dataclass(frozen=True, slots=True)
class FusedEvidence:
    evidence_id: str
    measurement_id: str
    state: ResultState
    confidence: int
    features: Mapping[str, Any]
    observation_ids: tuple[str, ...]
    camera_ids: tuple[str, ...]
    camera_errors: tuple[str, ...]
    session_id: str = ""
    # Deprecated: no-response may only come from an explicit validated
    # semantic claim, never from absence of raw image changes.
    fixture_no_response: bool = False
    algorithm: str = "jolight.multi-camera-evidence/v1"
    # Explicit association, not inferred from a caller-selected ID suffix.
    primary_observation_id: str | None = None
    camera_conflicts: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self); value["state"] = self.state.value
        return value


def _fuse_values(values: list[Any]) -> tuple[bool, Any]:
    """Compare vision metrics deterministically, allowing sensor-sized noise.

    Numeric readings use a two-percent relative tolerance (and a small absolute
    floor for normalized coordinates).  Agreed readings are represented by
    their arithmetic mean rather than arbitrarily selecting one camera.
    """
    if values and all(isinstance(value, (int, float)) and not isinstance(value, bool)
                      and math.isfinite(float(value)) for value in values):
        numbers = [float(value) for value in values]
        if math.isclose(min(numbers), max(numbers), rel_tol=0.02, abs_tol=0.02):
            return True, sum(numbers) / len(numbers)
        return False, None
    if values and all(isinstance(value, Mapping) for value in values):
        keys = set(values[0])
        if any(set(value) != keys for value in values[1:]):
            return False, None
        combined = {}
        for key in sorted(keys):
            agrees, item = _fuse_values([value[key] for value in values])
            if not agrees:
                return False, None
            combined[key] = item
        return True, combined
    if values and all(isinstance(value, (list, tuple)) for value in values):
        length = len(values[0])
        if any(len(value) != length for value in values[1:]):
            return False, None
        combined = []
        for index in range(length):
            agrees, item = _fuse_values([value[index] for value in values])
            if not agrees:
                return False, None
            combined.append(item)
        return True, combined
    encoded = {json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
               for value in values}
    return len(encoded) == 1, values[0] if values else None


def fuse_observations(observations: list[CameraObservation]) -> FusedEvidence:
    """Fuse camera claims, tolerating normal variation in numeric metrics."""
    if not observations:
        raise ValueError("at least one camera observation is required")
    if any(not isinstance(item, CameraObservation) for item in observations):
        raise ValueError("typed camera observations required")
    observations = sorted(observations, key=lambda item: item.observation_id)
    for attribute in ("observation_id", "camera_role", "camera_device_id"):
        if len({getattr(item, attribute) for item in observations}) != len(observations):
            raise ValueError("ambiguous or duplicate observation identity")
    measurement = observations[0].measurement_id
    if any(item.measurement_id != measurement for item in observations):
        raise ValueError("observations belong to different measurements")
    session = observations[0].session_id
    if not session or any(not item.session_id or item.session_id != session
                          for item in observations):
        raise ValueError("observations belong to different sessions")
    usable = [item for item in observations
              if item.frame_valid is True and item.result_state is ResultState.VALID]
    errors = tuple(item.camera_role for item in observations
                   if item.result_state is ResultState.CAMERA_ERROR)
    reported_conflicts = tuple(item.camera_role for item in observations
                               if item.frame_valid is True
                               and item.result_state is ResultState.CONFLICTING)
    # These sensor/view-dependent measurements are useful audit evidence, but
    # cameras with different lenses and ROIs cannot corroborate their absolute
    # values.  Preserve them per camera and fuse only semantic fixture claims.
    camera_metrics = frozenset({"brightness", "saturation", "dominant_rgb",
        "bright_fraction", "overexposed_fraction", "centroid_x", "centroid_y",
        "motion", "sharpness", "signal_to_noise", "local_contrast"})
    # A null semantic measurement is unspecified, not an assertion.
    keys = sorted({key for item in usable for key, value in item.features.items()
                   if key not in camera_metrics and value is not None})
    fused: dict[str, Any] = {"camera_metrics": {
        item.camera_role: {key: value for key, value in item.features.items()
                           if key in camera_metrics}
        for item in usable}}
    conflict = False
    independent_support: list[int] = []
    contributing = [item for item in usable
                    if any(item.features.get(key) is not None for key in keys)]
    for key in keys:
        providers = [item for item in usable if item.features.get(key) is not None]
        values = [item.features[key] for item in providers]
        if key == "fixture_response" and any(type(value) is not bool for value in values):
            # Equal malformed responses cannot corroborate a semantic claim.
            agrees, combined = False, None
        else:
            agrees, combined = _fuse_values(values)
        if agrees:
            fused[key] = combined
            independent_support.append(len({item.camera_device_id for item in providers}))
        elif values:
            fused[key] = {"conflicting_values": values}; conflict = True
    if reported_conflicts:
        state, confidence = ResultState.CONFLICTING, 0
    elif not usable:
        state, confidence = (ResultState.UNCLEAR, 0) if any(
            item.frame_valid is True and item.result_state is ResultState.UNCLEAR
            for item in observations) else (ResultState.CAMERA_ERROR, 0)
    elif conflict:
        state, confidence = (ResultState.CONFLICTING,
                             min(4900, 1800 + 500 * len(contributing)))
    elif not keys:
        state, confidence = ResultState.UNCLEAR, 2000
    else:
        state = ResultState.VALID
        # Overall confidence cannot exceed the least corroborated included
        # semantic claim. Disjoint singleton claims are not corroboration.
        independent = min(independent_support)
        confidence = min(9000, 4500 + 1500 * independent + min(500, independent * 50))
    identity = {"session_id": session, "measurement_id": measurement,
                "observations": [item.to_dict() for item in sorted(
                    observations, key=lambda value: value.observation_id)]}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":"),
                                       allow_nan=False).encode()).hexdigest()[:20]
    explicit_no_response = (state is ResultState.VALID and
                            fused.get("fixture_response") is False)
    return FusedEvidence("evidence-" + digest, measurement, state, confidence, fused,
                         tuple(item.observation_id for item in observations),
                         tuple(item.camera_device_id for item in usable), errors, session,
                         explicit_no_response,
                         primary_observation_id=next((item.observation_id for item in usable
                                                      if item.camera_role == "calcam"), None),
                         camera_conflicts=reported_conflicts)


