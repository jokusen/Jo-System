"""Hardware-free bridge from Vision Observations to Fixture Knowledge candidates.

This module deliberately contains no output, camera, or session-control code.  A
caller supplies explicit steps and already-created :class:`Observation` values.
The bridge validates their provenance, records rejected attempts, and exposes a
separate adapter which can create *unconfirmed* Knowledge evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
import json
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from .fixture_knowledge import (SCHEMA_VERSION as KNOWLEDGE_SCHEMA_VERSION,
                                Capability, Coverage, Evidence, FixtureIdentity)
from .research_hints import research_hints
from .vision_observations import ALGORITHM_ID as VISION_ALGORITHM_ID
from .vision_observations import SCHEMA_VERSION as VISION_SCHEMA_VERSION
from .vision_observations import Observation, ObservationKind, ObservationStatus


SCHEMA_VERSION = 1
ALGORITHM_ID = "jolight.fixture-research-integration.p0/v1"
_VALIDATED_REPORT_SEAL = object()


class ResearchError(ValueError):
    """Invalid or ambiguous research input."""


class Acceptance(str, Enum):
    ACCEPTED = "accepted"
    DISCARDED = "discarded"


class ResultStatus(str, Enum):
    CANDIDATE = "candidate"
    SUSPECTED = "suspected"
    NO_RESPONSE = "no_response"
    UNCLEAR = "unclear"
    CONFLICTING = "conflicting"
    RESTRICTED = "restricted"
    DISCARDED = "discarded"
    REFERENCE_REQUIRED = "reference_required"


_CAPABILITIES: dict[str, Capability] = {
    "pan": Capability.PAN, "pan_fine": Capability.PAN_FINE,
    "tilt": Capability.TILT, "tilt_fine": Capability.TILT_FINE,
    "movement_speed": Capability.MOVEMENT_SPEED, "dimmer": Capability.DIMMER,
    "red": Capability.RGB, "green": Capability.RGB, "blue": Capability.RGB,
    "white": Capability.RGBW, "uv": Capability.UV, "color_wheel": Capability.COLOR_WHEEL,
    "gobo": Capability.GOBO, "rotation": Capability.ROTATION,
    "strobe": Capability.SHUTTER_STROBE, "strobe_program": Capability.SHUTTER_STROBE,
    "dimmer_strobe": Capability.SHUTTER_STROBE, "program": Capability.AUTO_SOUND,
    "reset": Capability.RESET_SERVICE, "haze": Capability.OTHER_EFFECT,
    "fan": Capability.OTHER_EFFECT,
}
_RELEVANT_KINDS: dict[Capability, frozenset[ObservationKind]] = {
    Capability.DIMMER: frozenset({ObservationKind.EMITTER, ObservationKind.BRIGHTNESS,
                                  ObservationKind.COLOR, ObservationKind.ACTIVE_ROI}),
    Capability.EMITTER: frozenset({ObservationKind.EMITTER, ObservationKind.BRIGHTNESS,
                                   ObservationKind.ACTIVE_ROI}),
    Capability.RGB: frozenset({ObservationKind.COLOR, ObservationKind.EMITTER,
                               ObservationKind.BRIGHTNESS, ObservationKind.ACTIVE_ROI}),
    Capability.RGBW: frozenset({ObservationKind.COLOR, ObservationKind.EMITTER,
                                ObservationKind.BRIGHTNESS, ObservationKind.ACTIVE_ROI}),
    Capability.UV: frozenset({ObservationKind.COLOR, ObservationKind.EMITTER,
                              ObservationKind.BRIGHTNESS, ObservationKind.ACTIVE_ROI}),
    Capability.COLOR_WHEEL: frozenset({ObservationKind.COLOR, ObservationKind.EMITTER,
                                       ObservationKind.BRIGHTNESS, ObservationKind.ACTIVE_ROI,
                                       ObservationKind.EFFECT}),
    Capability.PAN: frozenset({ObservationKind.MOVEMENT}),
    Capability.PAN_FINE: frozenset({ObservationKind.MOVEMENT}),
    Capability.TILT: frozenset({ObservationKind.MOVEMENT}),
    Capability.TILT_FINE: frozenset({ObservationKind.MOVEMENT}),
    Capability.MOVEMENT: frozenset({ObservationKind.MOVEMENT}),
    Capability.MOVEMENT_SPEED: frozenset({ObservationKind.MOVEMENT}),
    Capability.GOBO: frozenset({ObservationKind.TEXTURE, ObservationKind.EFFECT,
                                ObservationKind.EMITTER, ObservationKind.ACTIVE_ROI}),
    Capability.ROTATION: frozenset({ObservationKind.ROTATION, ObservationKind.EFFECT}),
    Capability.OTHER_EFFECT: frozenset({ObservationKind.EFFECT, ObservationKind.TEXTURE,
                                        ObservationKind.ROTATION, ObservationKind.EMITTER,
                                        ObservationKind.ACTIVE_ROI}),
}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _json_copy(value: Any) -> Any:
    def plain(item: Any) -> Any:
        if isinstance(item, Mapping):
            return {str(key): plain(child) for key, child in item.items()}
        if isinstance(item, (tuple, list)):
            return [plain(child) for child in item]
        return item
    try:
        return json.loads(_canonical(plain(value)))
    except (TypeError, ValueError) as exc:
        raise ResearchError("research values must be finite JSON data") from exc


def _freeze(value: Any) -> Any:
    """Return a recursively immutable, JSON-compatible snapshot."""
    value = _json_copy(value)
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(child) for child in value)
    return value


def _timestamp(value: str) -> tuple[datetime, str]:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResearchError("observation timestamps must be ISO-8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ResearchError("observation timestamps must include an offset")
    instant = parsed.astimezone(timezone.utc)
    return instant, instant.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _clipped(observation: Observation) -> bool:
    reasons = {reason.casefold() for reason in observation.reason_codes}
    if any("clip" in reason or "overexpos" in reason for reason in reasons):
        return True
    for key in ("overexposed_fraction", "clipped_fraction", "saturated_fraction", "clipping_fraction"):
        value = observation.metrics.get(key)
        if value is not None:
            try:
                if float(value) > 0:
                    return True
            except (TypeError, ValueError):
                return True
    rgb = observation.metrics.get("dominant_rgb")
    if isinstance(rgb, (tuple, list)) and len(rgb) == 3:
        try:
            # Saturation of any primary destroys both that colour measurement
            # and a conservative estimate of the response magnitude.  Requiring
            # every channel to saturate would detect white clipping only.
            if max(float(channel) for channel in rgb) >= .999:
                return True
        except (TypeError, ValueError):
            return True
    return False


@dataclass(frozen=True, slots=True)
class ResearchProvenance:
    run_id: str
    profile_fingerprint: str
    expected_reference_id: str
    expected_generation_id: str
    expected_camera_id: str
    algorithm_id: str = ALGORITHM_ID
    vision_algorithm_id: str = VISION_ALGORITHM_ID

    def __post_init__(self) -> None:
        for name in self.__dataclass_fields__:
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ResearchError(f"{name} must not be empty")

    def to_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


@dataclass(frozen=True, slots=True)
class ResearchStep:
    step_id: str
    channel: int
    value: int
    capability: Capability
    label: str
    executable: bool = True
    restriction: str | None = None

    def __post_init__(self) -> None:
        if not all(isinstance(item, str) and item.strip() for item in (self.step_id, self.label)):
            raise ResearchError("step_id and label must not be empty")
        if (type(self.channel) is not int or type(self.value) is not int
                or not 1 <= self.channel <= 512 or not 0 <= self.value <= 255):
            raise ResearchError("step channel/value is outside the DMX domain")
        if not isinstance(self.capability, Capability) or type(self.executable) is not bool:
            raise ResearchError("step capability and executable flag must be typed")
        if self.restriction is not None and (not isinstance(self.restriction, str) or not self.restriction.strip()):
            raise ResearchError("invalid step restriction")
        if not self.executable and not self.restriction:
            raise ResearchError("a non-executable step requires a restriction")

    def to_dict(self) -> dict[str, Any]:
        return {"step_id": self.step_id, "channel": self.channel, "value": self.value,
                "capability": self.capability.value, "label": self.label,
                "executable": self.executable, "restriction": self.restriction}


def semantic_steps(identity: FixtureIdentity, values: Iterable[int] = (0, 64, 128, 192, 255)) -> tuple[ResearchStep, ...]:
    """Create a deterministic semantic plan; it is data, never an execution request."""
    supplied = tuple(values)
    if not supplied or any(type(value) is not int or not 0 <= value <= 255 for value in supplied):
        raise ResearchError("research values must be DMX bytes")
    points = tuple(sorted(set(supplied)))
    steps: list[ResearchStep] = []
    profile = identity.profile_id or ""
    for hint in research_hints(profile, identity.channel_count):
        for value in points:
            restricted = _hint_value_restricted(hint, value)
            capability = _CAPABILITIES.get(hint.kind, Capability.OTHER_EFFECT)
            if hint.kind == "dimmer_strobe" and not restricted:
                capability = Capability.DIMMER
            reason = "normal_first_pass_restricted" if restricted else None
            steps.append(ResearchStep(f"ch{hint.number:03d}-v{value:03d}", hint.number, value,
                                      capability, hint.name, not restricted, reason))
    return tuple(steps)


def _hint_value_restricted(hint: Any, value: int) -> bool:
    """Apply profile range semantics; mixed channels are never trusted wholesale."""
    if hint.physical_output or hint.kind in {
            "unknown", "program", "reset", "haze", "fan", "strobe", "strobe_program"}:
        return True
    matching = [item for item in hint.ranges if item.start <= value <= item.end]
    unsafe_words = ("auto", "sound", "musik", "reset", "service", "strobe", "hz", "haze", "nebel", "fan")
    return any(item.command or any(word in item.label.casefold() for word in unsafe_words) for item in matching)


def step_restriction(identity: FixtureIdentity, step: ResearchStep) -> str | None:
    """Return the effective restriction, independent of caller-supplied flags."""
    if step.restriction:
        return step.restriction
    if step.capability in (Capability.AUTO_SOUND, Capability.RESET_SERVICE, Capability.SHUTTER_STROBE):
        return "restricted_capability"
    hints = {hint.number: hint for hint in research_hints(identity.profile_id or "", identity.channel_count)}
    hint = hints.get(step.channel)
    if hint is None or step.channel > identity.channel_count:
        return "fixture_profile_restricted"
    if _hint_value_restricted(hint, step.value):
        return "fixture_profile_restricted"
    return None


def is_safe_mixed_dimmer_step(identity: FixtureIdentity, step: ResearchStep) -> bool:
    """Return whether profile semantics make this mixed-channel value a safe dimmer probe."""
    if step.capability is not Capability.DIMMER or not identity.profile_id:
        return False
    hint = next((item for item in research_hints(identity.profile_id, identity.channel_count)
                 if item.number == step.channel), None)
    return bool(hint and hint.kind == "dimmer_strobe"
                and not _hint_value_restricted(hint, step.value))


@dataclass(frozen=True, slots=True)
class ResearchSample:
    sample_id: str
    step_id: str
    attempt: int
    acceptance: Acceptance
    observations: tuple[Observation, ...]
    rejection_reason: str | None = None

    def __post_init__(self) -> None:
        if (not all(isinstance(item, str) and item.strip() for item in (self.sample_id, self.step_id))
                or type(self.attempt) is not int or self.attempt < 1):
            raise ResearchError("sample identity and positive attempt are required")
        if not isinstance(self.acceptance, Acceptance):
            raise ResearchError("sample acceptance must be a typed Acceptance")
        if not isinstance(self.observations, tuple) or any(not isinstance(item, Observation) for item in self.observations):
            raise ResearchError("sample observations must be an immutable Observation tuple")
        if self.acceptance is Acceptance.DISCARDED and not self.rejection_reason:
            raise ResearchError("discarded samples require an explicit reason")
        if self.acceptance is Acceptance.ACCEPTED and not self.observations:
            raise ResearchError("accepted samples require observations")


@dataclass(frozen=True, slots=True)
class ResearchResult:
    sample_id: str
    step_id: str
    attempt: int
    status: ResultStatus
    value: Any
    confidence: int
    source_ids: tuple[str, ...]
    reason_codes: tuple[str, ...]
    reference_id: str | None
    generation_id: str | None
    observed_at: str | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _freeze(self.value))
        object.__setattr__(self, "source_ids", tuple(str(item) for item in self.source_ids))
        object.__setattr__(self, "reason_codes", tuple(str(item) for item in self.reason_codes))

    @property
    def candidate_only(self) -> bool:
        return self.status in (ResultStatus.CANDIDATE, ResultStatus.SUSPECTED, ResultStatus.CONFLICTING)

    def to_dict(self) -> dict[str, Any]:
        return {"sample_id": self.sample_id, "step_id": self.step_id, "attempt": self.attempt,
                "status": self.status.value,
                "value": _json_copy(self.value), "confidence": self.confidence,
                "source_ids": list(self.source_ids), "reason_codes": list(self.reason_codes),
                "reference_id": self.reference_id, "generation_id": self.generation_id,
                "observed_at": self.observed_at,
                "candidate_only": self.candidate_only}


@dataclass(frozen=True, slots=True)
class ResearchReport:
    identity: FixtureIdentity
    provenance: ResearchProvenance
    steps: tuple[ResearchStep, ...]
    results: tuple[ResearchResult, ...]
    # Set only by ``evaluate_research`` after all observation/provenance checks
    # have completed.  A directly constructed report is deliberately not a
    # validation boundary.
    _validation_seal: object | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def accepted_results(self) -> tuple[ResearchResult, ...]:
        return tuple(item for item in self.results if item.status is not ResultStatus.DISCARDED)

    @property
    def tested_step_ids(self) -> tuple[str, ...]:
        valid = {ResultStatus.CANDIDATE, ResultStatus.SUSPECTED, ResultStatus.NO_RESPONSE, ResultStatus.CONFLICTING}
        return tuple(sorted({item.step_id for item in self.results if item.status in valid}))

    @property
    def completeness(self) -> tuple[int, int]:
        executable = {step.step_id for step in self.steps if step.executable}
        return len(executable.intersection(self.tested_step_ids)), len(executable)

    def summary(self) -> dict[str, Any]:
        accepted = self.accepted_results
        counts = {status.value: sum(item.status is status for item in accepted)
                  for status in ResultStatus if status is not ResultStatus.DISCARDED}
        dimmer: dict[str, Any] | None = None
        brightness = []
        movement: dict[str, int] = {}
        boundary_points: dict[int, set[int]] = {}
        by_step = {step.step_id: step for step in self.steps}
        for result in self.results:
            step = by_step[result.step_id]
            if result.status not in (ResultStatus.CANDIDATE, ResultStatus.SUSPECTED):
                continue
            boundary_points.setdefault(step.channel, set()).add(step.value)
            # A single observation is stored directly; a composite result
            # carries each value under its observation kind.
            def measurement(kind: ObservationKind) -> Mapping | None:
                if isinstance(result.value, Mapping):
                    return result.value
                if isinstance(result.value, (tuple, list)):
                    return next((entry["value"] for entry in result.value
                                 if isinstance(entry, Mapping) and entry.get("kind") == kind.value
                                 and isinstance(entry.get("value"), Mapping)), None)
                return None

            if step.capability is Capability.DIMMER:
                measured = measurement(ObservationKind.BRIGHTNESS)
                if measured is not None and "delta" in measured:
                    brightness.append((step.value, float(measured["delta"])))
            if step.capability in (Capability.PAN, Capability.TILT, Capability.MOVEMENT_SPEED):
                measured = measurement(ObservationKind.MOVEMENT)
                direction = measured.get("direction") if measured is not None else None
                if direction:
                    movement[str(direction)] = movement.get(str(direction), 0) + 1
        if brightness:
            ordered = sorted(brightness)
            dimmer = {"points": [[x, y] for x, y in ordered],
                      "monotonic_non_decreasing": all(a[1] <= b[1] for a, b in zip(ordered, ordered[1:]))}
        done, total = self.completeness
        return ({"counts": counts, "discarded_audit_count": len(self.results) - len(accepted),
                 "coverage": {"tested_steps": done, "executable_steps": total},
                 "dimmer_response": dimmer, "movement_directions": dict(sorted(movement.items()))}
                | {"candidate_boundaries": {str(channel): [min(points), max(points)]
                                              for channel, points in sorted(boundary_points.items())}})

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": SCHEMA_VERSION, "identity": self.identity.to_dict(),
                "provenance": self.provenance.to_dict(),
                "steps": [step.to_dict() for step in self.steps],
                "results": [result.to_dict() for result in self.results], "summary": self.summary()}

    def to_json(self) -> str:
        return _canonical(self.to_dict())


def evaluate_research(identity: FixtureIdentity, provenance: ResearchProvenance,
                      steps: Iterable[ResearchStep], samples: Iterable[ResearchSample]) -> ResearchReport:
    """Validate explicit samples and produce deterministic, non-executable results."""
    supplied_steps = tuple(sorted(steps, key=lambda item: item.step_id))
    if any(step.channel > identity.channel_count for step in supplied_steps):
        raise ResearchError("step channel exceeds fixture mode channel_count")
    # The returned plan is the authority consumed by later planning phases.  Do
    # not merely restrict results while retaining an unsafe caller-provided
    # executable flag in that plan.
    ordered_steps = tuple(
        replace(step, executable=False,
                restriction=step_restriction(identity, step) or step.restriction or "restricted")
        if (not step.executable or step_restriction(identity, step)) else step
        for step in supplied_steps
    )
    by_step = {step.step_id: step for step in ordered_steps}
    if len(by_step) != len(ordered_steps):
        raise ResearchError("step_id values must be unique")
    seen: set[str] = set()
    seen_attempts: set[tuple[str, int]] = set()
    seen_observations: set[str] = set()
    results: list[ResearchResult] = []
    for sample in sorted(samples, key=lambda item: (item.step_id, item.attempt, item.sample_id)):
        if sample.sample_id in seen:
            raise ResearchError("sample_id values must be unique; a retry may be accepted only once")
        seen.add(sample.sample_id)
        attempt_key = (sample.step_id, sample.attempt)
        if attempt_key in seen_attempts:
            raise ResearchError("(step_id, attempt) values must be unique")
        seen_attempts.add(attempt_key)
        if sample.step_id not in by_step:
            raise ResearchError(f"unknown step_id: {sample.step_id}")
        step = by_step[sample.step_id]
        if sample.acceptance is Acceptance.DISCARDED:
            results.append(ResearchResult(sample.sample_id, sample.step_id, sample.attempt,
                                          ResultStatus.DISCARDED, None, 0, (),
                                          (sample.rejection_reason or "discarded",), None, None, None))
            continue
        restriction = step_restriction(identity, step)
        if not step.executable or restriction:
            results.append(ResearchResult(sample.sample_id, sample.step_id, sample.attempt,
                                          ResultStatus.RESTRICTED, None, 0, (),
                                          (restriction or step.restriction or "restricted",), None, None, None))
            continue
        # Identical stored observations are idempotent. Their canonical contract
        # includes all provenance, metrics, values and status fields.
        unique = {_canonical(obs.to_dict()): obs for obs in sample.observations}
        observation_keys = tuple(sorted(unique))
        new_keys = tuple(key for key in observation_keys if key not in seen_observations)
        if not new_keys:
            results.append(ResearchResult(sample.sample_id, sample.step_id, sample.attempt,
                                          ResultStatus.DISCARDED, None, 0, (),
                                          ("duplicate_observations_across_attempts",), None, None, None))
            continue
        seen_observations.update(new_keys)
        observations = tuple(unique[key] for key in new_keys)
        sources = tuple(sorted({source for obs in observations for source in obs.source_ids}))
        references = {obs.reference_id for obs in observations}
        generations = {obs.generation_id for obs in observations}
        invalid = [obs for obs in observations if obs.status is ObservationStatus.INVALID_REFERENCE]
        # The expected Vision contract is fixed by this bridge, not by
        # caller-provided provenance.  Both provenance and observations must
        # independently identify the current algorithm.
        wrong_algorithm = (provenance.vision_algorithm_id != VISION_ALGORITHM_ID
                           or any(obs.algorithm_id != VISION_ALGORITHM_ID for obs in observations))
        wrong_schema = [obs for obs in observations if obs.schema_version != VISION_SCHEMA_VERSION]
        cameras = {obs.camera_id for obs in observations}
        drift = sorted({reason for obs in observations for reason in obs.reason_codes
                        if reason.endswith("_drift") or reason in {"global_image_shift", "camera_identity_changed"}})
        stale = references != {provenance.expected_reference_id} or generations != {provenance.expected_generation_id}
        camera_mismatch = cameras != {provenance.expected_camera_id}
        if invalid or stale or drift or wrong_algorithm or wrong_schema or camera_mismatch:
            reasons = set(drift)
            reasons.update(reason for obs in invalid for reason in obs.reason_codes)
            if stale: reasons.add("reference_identity_or_generation_mismatch")
            if wrong_algorithm: reasons.add("vision_algorithm_mismatch")
            if wrong_schema: reasons.add("vision_schema_mismatch")
            if camera_mismatch: reasons.add("camera_identity_mismatch")
            observed_at = max((_timestamp(obs.observed_at) for obs in observations), key=lambda item: item[0])[1]
            results.append(ResearchResult(sample.sample_id, sample.step_id, sample.attempt,
                                          ResultStatus.REFERENCE_REQUIRED, None, 0,
                                          sources, tuple(sorted(reasons)), min(references, default=None),
                                          min(generations, default=None), observed_at))
            continue
        relevant_kinds = _RELEVANT_KINDS.get(step.capability, frozenset(ObservationKind))
        relevant = [obs for obs in observations if obs.kind in relevant_kinds]
        observed = [obs for obs in relevant if obs.status is ObservationStatus.OBSERVED]
        unclear = [obs for obs in relevant if obs.status is ObservationStatus.UNCLEAR]
        clipped = [obs for obs in observed if _clipped(obs)]
        if clipped:
            reasons = tuple(sorted({reason for obs in clipped for reason in obs.reason_codes}
                                   | {"clipped_or_overexposed_evidence"}))
            status, value, confidence = ResultStatus.UNCLEAR, None, 0
        elif unclear:
            reasons = tuple(sorted({reason for obs in unclear for reason in obs.reason_codes} or {"unclear"}))
            status, value, confidence = ResultStatus.UNCLEAR, None, 0
        elif not relevant:
            status, value, confidence, reasons = ResultStatus.UNCLEAR, None, 0, ("no_capability_evidence",)
        elif not observed:
            # A current, reference-backed dark/no-change observation is evidence,
            # not missing data. It remains a no-response rather than a candidate.
            status, value, confidence, reasons = ResultStatus.NO_RESPONSE, {"reference_backed": True}, max(
                (obs.confidence for obs in observations), default=0), ("reference_backed_no_response",)
        else:
            # Colour is usable only when the same accepted comparison proves a
            # local fixture response (emitter or active ROI).
            colors = [obs for obs in observed if obs.kind is ObservationKind.COLOR]
            def locally_corroborated(color: Observation) -> bool:
                source_set = frozenset(color.source_ids)
                return any(obs.kind in (ObservationKind.EMITTER, ObservationKind.ACTIVE_ROI)
                           and obs.status is ObservationStatus.OBSERVED
                           and frozenset(obs.source_ids) == source_set for obs in observations)

            corroborated_colors = [color for color in colors if locally_corroborated(color)]
            useful = [obs for obs in observed
                      if obs.kind is not ObservationKind.COLOR or obs in corroborated_colors]
            if colors and not corroborated_colors and not useful:
                status, value, confidence, reasons = ResultStatus.UNCLEAR, None, 0, ("color_without_fixture_response",)
            elif not useful:
                status, value, confidence, reasons = ResultStatus.UNCLEAR, None, 0, ("no_capability_evidence",)
            else:
                by_kind: dict[ObservationKind, set[str]] = {}
                for observation in useful:
                    by_kind.setdefault(observation.kind, set()).add(_canonical(_json_copy(observation.value)))
                status = (ResultStatus.CONFLICTING if any(len(values) > 1 for values in by_kind.values())
                          else ResultStatus.CANDIDATE)
                value = ([{"kind": obs.kind.value, "value": _json_copy(obs.value)} for obs in useful]
                         if len(useful) > 1 else _json_copy(useful[0].value))
                confidence = min(obs.confidence for obs in useful)
                reasons = ("conflicting_observations",) if status is ResultStatus.CONFLICTING else ()
        observed_at = max((_timestamp(obs.observed_at) for obs in observations), key=lambda item: item[0])[1]
        results.append(ResearchResult(sample.sample_id, sample.step_id, sample.attempt,
                                      status, value, confidence, sources, reasons,
                                      min(references), min(generations), observed_at))
    # Repeated accepted evidence for the same exact probe is append-only. If it
    # disagrees, mark every side as conflicting instead of choosing the latest.
    groups: dict[str, list[int]] = {}
    for index, result in enumerate(results):
        if result.status in (ResultStatus.CANDIDATE, ResultStatus.SUSPECTED, ResultStatus.CONFLICTING, ResultStatus.NO_RESPONSE):
            groups.setdefault(result.step_id, []).append(index)
    for indices in groups.values():
        values = {_canonical(_json_copy(results[index].value)) for index in indices}
        has_internal_conflict = any(results[index].status is ResultStatus.CONFLICTING for index in indices)
        if has_internal_conflict or len(values) > 1:
            for index in indices:
                results[index] = replace(results[index], status=ResultStatus.CONFLICTING,
                                         reason_codes=tuple(sorted(set(results[index].reason_codes)
                                                                   | {"conflicting_accepted_samples"})))
    report = ResearchReport(identity, provenance, ordered_steps, tuple(results))
    object.__setattr__(report, "_validation_seal", _VALIDATED_REPORT_SEAL)
    return report


def is_validated_report_result(report: ResearchReport, result: ResearchResult) -> bool:
    """Return whether ``result`` is an identity member of an evaluator-sealed report."""
    return (report._validation_seal is _VALIDATED_REPORT_SEAL
            and any(result is item for item in report.results))


def candidate_to_knowledge_evidence(report: ResearchReport, result: ResearchResult) -> Evidence:
    """Adapt one candidate without confirmation or persistence side effects."""
    if not is_validated_report_result(report, result) or not result.candidate_only:
        raise ResearchError("only a candidate result from this report can become Knowledge evidence")
    if result.status is ResultStatus.CONFLICTING:
        raise ResearchError("conflicting research must be resolved as conflict, not adapted as one assertion")
    step = next(step for step in report.steps if step.step_id == result.step_id)
    if not step.executable:
        raise ResearchError("restricted research cannot become candidate evidence")
    source_reference = _canonical({"run_id": report.provenance.run_id, "sample_id": result.sample_id,
                                   "attempt": result.attempt,
                                   "source_ids": result.source_ids,
                                   "camera_id": report.provenance.expected_camera_id,
                                   "reference_id": result.reference_id, "generation_id": result.generation_id,
                                   "vision_algorithm_id": report.provenance.vision_algorithm_id,
                                   "vision_schema_version": VISION_SCHEMA_VERSION,
                                   "research_algorithm_id": report.provenance.algorithm_id,
                                   "research_schema_version": SCHEMA_VERSION})
    return Evidence(source="fixture_research", observed_result=_json_copy(result.value), confidence=result.confidence,
                    observed_at=result.observed_at or "1970-01-01T00:00:00Z", source_reference=source_reference,
                    physically_confirmed=False, visually_confirmed=False,
                    coverage=Coverage((step.value,), (), 256),
                    notes="candidate_only; explicit confirmation required",
                    profile_fingerprint=report.provenance.profile_fingerprint,
                    algorithm_fingerprint=report.provenance.algorithm_id,
                    schema_identity=KNOWLEDGE_SCHEMA_VERSION)
