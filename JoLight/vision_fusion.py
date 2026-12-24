"""Deterministic, camera-role-independent fixture response fusion.

This module is deliberately side-effect free.  It evaluates observations that
were captured by a caller; it never opens cameras or controls fixture output.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Any, Mapping


class VisionOutcome(str, Enum):
    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class VisionEvidence:
    camera_id: str
    camera_role: str
    before_measurement_id: str
    after_measurement_id: str
    before_frame_id: str
    after_frame_id: str
    outcome: VisionOutcome
    brightness_change: float | None
    quality: float
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VisionDecision:
    outcome: VisionOutcome
    confidence: float
    evidence: tuple[VisionEvidence, ...]
    contributor_ids: tuple[str, ...]
    contributor_roles: tuple[str, ...]
    errors: tuple[str, ...]


def _text(value: Any) -> str:
    return str(getattr(value, "value", value) if value is not None else "")


def _identity(item: Mapping[str, Any]) -> tuple[str, str]:
    role = _text(item.get("camera_role") or item.get("role") or "unknown")
    camera_id = _text(item.get("camera_device_id") or item.get("camera_id") or role)
    return camera_id, role


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _brightness(item: Mapping[str, Any]) -> float | None:
    features = item.get("features")
    return _number(features.get("brightness")) if isinstance(features, Mapping) else None


def _explicit_quality(item: Mapping[str, Any]) -> tuple[bool, float | None]:
    # Presence matters: corrupted supplied quality must not become the
    # historical default for observations without any quality measurement.
    if "quality" in item:
        return True, _number(item["quality"])
    features = item.get("features")
    if isinstance(features, Mapping) and "quality" in features:
        return True, _number(features["quality"])
    return False, None


def _quality(item: Mapping[str, Any]) -> float:
    supplied, explicit = _explicit_quality(item)
    if supplied and explicit is None:
        return 0.0
    if explicit is None:
        if item.get("frame_valid", True) is False:
            return 0.0
        features = item.get("features")
        features = features if isinstance(features, Mapping) else {}
        # CameraObservation frames carry capture-health fields.  Score their
        # available image metrics deterministically rather than treating mere
        # decodability as perfect evidence.  Minimal legacy mappings without
        # observation health metadata retain their historical default.
        is_camera_observation = any(key in item for key in (
            "health_state", "recovered", "attempts", "timeout_count"))
        if not is_camera_observation:
            explicit = 1.0
        else:
            components: list[float] = []
            sharpness = _number(features.get("sharpness"))
            if sharpness is not None:
                # CameraObservation carries raw Laplacian variance, not a
                # normalized fraction. Use one scale even below 1.0.
                components.append(min(1.0, max(0.0, sharpness / 100.0)))
            snr = _number(features.get("signal_to_noise"))
            if snr is not None:
                components.append(min(1.0, max(0.0, snr / 8.0)))
            contrast = _number(features.get("local_contrast"))
            if contrast is not None:
                components.append(min(1.0, max(0.0, contrast / 0.20)))
            overexposed = _number(features.get("overexposed_fraction"))
            if overexposed is not None:
                components.append(1.0 - min(1.0, max(0.0, overexposed) / 0.25))
            explicit = sum(components) / len(components) if components else 0.5
            health = _text(item.get("health_state") or "healthy").casefold()
            if health not in {"healthy", "ok"}:
                explicit *= 0.5
            if item.get("recovered"):
                explicit *= 0.8
            timeouts = _number(item.get("timeout_count")) or 0.0
            attempts = max(1.0, _number(item.get("attempts")) or 1.0)
            explicit *= max(0.5, 1.0 - 0.1 * timeouts / attempts)
    return max(0.0, min(1.0, explicit))


def _error(item: Mapping[str, Any]) -> str | None:
    state = _text(item.get("result_state")).casefold()
    if "error" in state or item.get("frame_valid") is False or item.get("error"):
        return _text(item.get("error") or state or "invalid frame")
    supplied, quality = _explicit_quality(item)
    if supplied and quality is None:
        return "invalid supplied quality"
    return None


def fuse_fixture_observations(
        before: tuple[Mapping[str, Any], ...] | list[Mapping[str, Any]],
        after: tuple[Mapping[str, Any], ...] | list[Mapping[str, Any]],
        *, change_threshold: float = 0.02) -> VisionDecision:
    """Fuse matched before/after observations without privileging a role."""
    before_by_id = {_identity(item)[0]: item for item in before}
    after_by_id = {_identity(item)[0]: item for item in after}
    keys = sorted(set(before_by_id) | set(after_by_id))
    evidence: list[VisionEvidence] = []
    all_errors: list[str] = []
    for camera_id in keys:
        first = before_by_id.get(camera_id)
        second = after_by_id.get(camera_id)
        template = first or second or {}
        _, role = _identity(template)
        errors = []
        if first is None or second is None:
            errors.append("unmatched before/after observation")
        else:
            for item in (first, second):
                problem = _error(item)
                if problem:
                    errors.append(problem)
        quality = min(_quality(first or {}), _quality(second or {}))
        start = _brightness(first or {})
        end = _brightness(second or {})
        delta = end - start if start is not None and end is not None else None
        if errors or delta is None or quality <= 0:
            outcome = VisionOutcome.UNRESOLVED
            quality = 0.0 if errors else quality * 0.5
            if delta is None and not errors:
                errors.append("missing or invalid brightness")
        elif delta >= change_threshold:
            outcome = VisionOutcome.SUPPORTED
        elif delta <= -change_threshold:
            outcome = VisionOutcome.CONTRADICTED
        else:
            outcome = VisionOutcome.UNRESOLVED
        prefixed = tuple(f"{camera_id}:{error}" for error in errors)
        all_errors.extend(prefixed)
        evidence.append(VisionEvidence(
            camera_id, role, _text((first or {}).get("measurement_id")),
            _text((second or {}).get("measurement_id")),
            _text((first or {}).get("frame_id")), _text((second or {}).get("frame_id")),
            outcome, delta, quality, prefixed,
        ))

    usable = [item for item in evidence if item.quality > 0 and not item.errors]
    positive = sum(item.quality for item in usable if item.outcome is VisionOutcome.SUPPORTED)
    negative = sum(item.quality for item in usable if item.outcome is VisionOutcome.CONTRADICTED)
    # A strong observation can stand alone. Independent corroboration gives a
    # bounded bonus; low-quality/error observations never become votes.
    strongest_positive = max((item.quality for item in usable
                              if item.outcome is VisionOutcome.SUPPORTED), default=0.0)
    strongest_negative = max((item.quality for item in usable
                              if item.outcome is VisionOutcome.CONTRADICTED), default=0.0)
    pos_conf = min(1.0, strongest_positive + 0.15 * max(0.0, positive - strongest_positive))
    neg_conf = min(1.0, strongest_negative + 0.15 * max(0.0, negative - strongest_negative))
    if pos_conf >= 0.8 and neg_conf < 0.8:
        outcome, confidence = VisionOutcome.SUPPORTED, pos_conf
    elif neg_conf >= 0.8 and pos_conf < 0.8:
        outcome, confidence = VisionOutcome.CONTRADICTED, neg_conf
    else:
        outcome = VisionOutcome.UNRESOLVED
        confidence = max(pos_conf, neg_conf) if not (pos_conf and neg_conf) else abs(pos_conf - neg_conf)
    contributors = [item for item in usable if item.outcome is outcome]
    return VisionDecision(outcome, max(0.0, min(1.0, confidence)), tuple(evidence),
                          tuple(item.camera_id for item in contributors),
                          tuple(item.camera_role for item in contributors), tuple(all_errors))
