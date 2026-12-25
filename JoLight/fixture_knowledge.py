"""Persistent, hardware-independent fixture knowledge.

Confidence is stored as integer basis points in the inclusive range 0..10_000.
This avoids platform-dependent floating point merge behaviour.  Observations are
append-only and their confidence is never combined probabilistically: the
confidence of a fact is the maximum confidence supporting its asserted result.
Only an explicitly confirming observation with confidence >= 8_000 and either
physical or visual confirmation may promote a suspected fact to confirmed.

This module describes knowledge only.  It deliberately has no dependency on
DMX outputs and restricted capabilities never constitute output authorization.
"""

from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from enum import Enum
import hashlib
import threading
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterable, Mapping


SCHEMA_VERSION = 2
CONFIRMATION_THRESHOLD = 8_000
MAX_COVERAGE_POINTS = 1_024
MAX_COVERAGE_RANGES = 256


class KnowledgeError(ValueError):
    """Base error for invalid fixture knowledge."""


class CorruptKnowledgeStore(KnowledgeError):
    """The source exists but cannot safely be interpreted."""


class UnsupportedSchemaVersion(KnowledgeError):
    """The source was written by an unsupported schema version."""


class KnowledgeState(str, Enum):
    UNKNOWN = "unknown"
    SUSPECTED = "suspected"
    CONFIRMED = "confirmed"
    CONFLICTING = "conflicting"
    STALE = "stale"


class Capability(str, Enum):
    EMITTER = "emitter_on_off"
    DIMMER = "dimmer_intensity"
    RGB = "rgb"
    RGBW = "rgbw"
    UV = "uv"
    COLOR_WHEEL = "color_wheel"
    PAN = "pan"
    PAN_FINE = "pan_fine"
    TILT = "tilt"
    TILT_FINE = "tilt_fine"
    MOVEMENT = "movement_direction"
    MOVEMENT_SPEED = "movement_speed"
    GOBO = "gobo"
    SHUTTER_STROBE = "shutter_strobe"
    ROTATION = "rotation"
    OTHER_EFFECT = "other_effect"
    ACTIVE_EMITTING_AREA = "active_emitting_area"
    AUTO_SOUND = "auto_sound"
    RESET_SERVICE = "reset_service"


RESTRICTED_CAPABILITIES = frozenset({Capability.AUTO_SOUND.value, Capability.RESET_SERVICE.value})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _required_text(value: str, name: str) -> str:
    if value is None:
        raise KnowledgeError(f"{name} must not be null")
    result = str(value).strip()
    if not result:
        raise KnowledgeError(f"{name} must not be empty")
    return result


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _validated_timestamp(value: Any, name: str) -> str:
    result = _required_text(value, name)
    try:
        parsed = datetime.fromisoformat(result.replace("Z", "+00:00"))
    except ValueError as exc:
        raise KnowledgeError(f"{name} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise KnowledgeError(f"{name} must include a timezone offset")
    return result


def _timestamp_instant(value: str) -> datetime:
    """Return the absolute instant represented by an already validated timestamp."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def confidence_basis_points(value: int | float) -> int:
    """Return bounded confidence; floats in 0..1 are accepted for convenience."""
    if isinstance(value, bool):
        raise KnowledgeError("confidence must be numeric, not boolean")
    if isinstance(value, float):
        if not 0.0 <= value <= 1.0:
            raise KnowledgeError("floating confidence must be between 0 and 1")
        return int(round(value * 10_000))
    result = int(value)
    if not 0 <= result <= 10_000:
        raise KnowledgeError("confidence basis points must be between 0 and 10000")
    return result


def _json_value(value: Any) -> Any:
    """Validate/copy an observation result into deterministic JSON data."""
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return json.loads(encoded)
    except (TypeError, ValueError) as exc:
        raise KnowledgeError("observed_result must be finite JSON data") from exc


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True, slots=True)
class FixtureIdentity:
    manufacturer: str
    model: str
    dmx_mode: str
    channel_count: int
    profile_id: str | None = None
    device_instance_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "manufacturer", _required_text(self.manufacturer, "manufacturer"))
        object.__setattr__(self, "model", _required_text(self.model, "model"))
        object.__setattr__(self, "dmx_mode", _required_text(self.dmx_mode, "dmx_mode"))
        if not 1 <= int(self.channel_count) <= 512:
            raise KnowledgeError("channel_count must be between 1 and 512")
        object.__setattr__(self, "channel_count", int(self.channel_count))
        for name in ("profile_id", "device_instance_id"):
            object.__setattr__(self, name, _optional_text(getattr(self, name)))

    @property
    def scope(self) -> str:
        return "device" if self.device_instance_id else "model"

    @property
    def key(self) -> str:
        material = _canonical(self.to_dict())
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "manufacturer": self.manufacturer, "model": self.model, "dmx_mode": self.dmx_mode,
            "channel_count": self.channel_count, "profile_id": self.profile_id,
            "device_instance_id": self.device_instance_id,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "FixtureIdentity":
        return cls(**{name: value.get(name) for name in (
            "manufacturer", "model", "dmx_mode", "channel_count", "profile_id", "device_instance_id")})


@dataclass(frozen=True, slots=True)
class ChannelRange:
    channel: int
    minimum: int = 0
    maximum: int = 255
    fine_channel: int | None = None

    def __post_init__(self) -> None:
        if not 1 <= int(self.channel) <= 512:
            raise KnowledgeError("channel must be between 1 and 512")
        if not 0 <= int(self.minimum) <= int(self.maximum) <= 255:
            raise KnowledgeError("DMX range must satisfy 0 <= minimum <= maximum <= 255")
        if self.fine_channel is not None and not 1 <= int(self.fine_channel) <= 512:
            raise KnowledgeError("fine_channel must be between 1 and 512")

    def to_dict(self) -> dict[str, Any]:
        return {"channel": self.channel, "minimum": self.minimum, "maximum": self.maximum,
                "fine_channel": self.fine_channel}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ChannelRange":
        return cls(int(value["channel"]), int(value.get("minimum", 0)), int(value.get("maximum", 255)),
                   int(value["fine_channel"]) if value.get("fine_channel") is not None else None)


@dataclass(slots=True)
class Coverage:
    """Bounded tested support: unique DMX points and inclusive ranges."""
    tested_points: tuple[int, ...] = ()
    tested_ranges: tuple[tuple[int, int], ...] = ()
    possible_points: int | None = None

    def __post_init__(self) -> None:
        self.tested_points = tuple(sorted({int(point) for point in self.tested_points}))
        self.tested_ranges = tuple(sorted({(int(start), int(end)) for start, end in self.tested_ranges}))
        if len(self.tested_points) > MAX_COVERAGE_POINTS or len(self.tested_ranges) > MAX_COVERAGE_RANGES:
            raise KnowledgeError("coverage exceeds bounded representation")
        if any(not 0 <= point <= 65_535 for point in self.tested_points):
            raise KnowledgeError("coverage point is outside DMX bounds")
        if any(not 0 <= start <= end <= 65_535 for start, end in self.tested_ranges):
            raise KnowledgeError("coverage range is outside DMX bounds")
        if self.possible_points is not None and int(self.possible_points) < 1:
            raise KnowledgeError("possible_points must be positive")
        if self.possible_points is not None:
            self.possible_points = int(self.possible_points)

    def merge(self, other: "Coverage", *, aggregate: bool = False) -> "Coverage":
        possible = self.possible_points if self.possible_points == other.possible_points else (
            self.possible_points or other.possible_points)
        points = tuple(sorted(set(self.tested_points + other.tested_points)))
        ranges = tuple(sorted(set(self.tested_ranges + other.tested_ranges)))
        if aggregate:
            points = points[:MAX_COVERAGE_POINTS]
            ranges = ranges[:MAX_COVERAGE_RANGES]
        return Coverage(points, ranges, possible)

    def to_dict(self) -> dict[str, Any]:
        return {"tested_points": list(self.tested_points), "tested_ranges": [list(v) for v in self.tested_ranges],
                "possible_points": self.possible_points}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "Coverage":
        value = value or {}
        return cls(tuple(value.get("tested_points", ())), tuple(tuple(v) for v in value.get("tested_ranges", ())),
                   value.get("possible_points"))


def _coverage_overlaps(left: Coverage, right: Coverage) -> bool:
    """Conservatively decide whether two observations test any same DMX value."""
    if not (left.tested_points or left.tested_ranges) or not (right.tested_points or right.tested_ranges):
        return True
    if set(left.tested_points).intersection(right.tested_points):
        return True
    if any(start <= point <= end for point in left.tested_points for start, end in right.tested_ranges):
        return True
    if any(start <= point <= end for point in right.tested_points for start, end in left.tested_ranges):
        return True
    return any(max(a0, b0) <= min(a1, b1)
               for a0, a1 in left.tested_ranges for b0, b1 in right.tested_ranges)


@dataclass(slots=True)
class Evidence:
    source: str
    observed_result: Any
    confidence: int | float
    observed_at: str = field(default_factory=_now)
    source_reference: str | None = None
    physically_confirmed: bool = False
    visually_confirmed: bool = False
    coverage: Coverage = field(default_factory=Coverage)
    notes: str = ""
    evidence_id: str = ""
    profile_fingerprint: str = ""
    algorithm_fingerprint: str = ""
    schema_identity: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        self.source = _required_text(self.source, "source")
        self.observed_result = _json_value(self.observed_result)
        self.confidence = confidence_basis_points(self.confidence)
        self.observed_at = _validated_timestamp(self.observed_at, "observed_at")
        self.source_reference = _optional_text(self.source_reference)
        if not isinstance(self.physically_confirmed, bool) or not isinstance(self.visually_confirmed, bool):
            raise KnowledgeError("confirmation flags must be booleans")
        self.profile_fingerprint = str(self.profile_fingerprint)
        self.algorithm_fingerprint = str(self.algorithm_fingerprint)
        if isinstance(self.schema_identity, bool):
            raise KnowledgeError("schema_identity must be an integer")
        self.schema_identity = int(self.schema_identity)
        if not isinstance(self.coverage, Coverage):
            self.coverage = Coverage.from_dict(self.coverage)
        if not self.evidence_id:
            payload = self.to_dict(include_id=False)
            self.evidence_id = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()

    @property
    def strong_confirmation(self) -> bool:
        return self.confidence >= CONFIRMATION_THRESHOLD and (self.physically_confirmed or self.visually_confirmed)

    def to_dict(self, *, include_id: bool = True) -> dict[str, Any]:
        result = {"source": self.source, "source_reference": self.source_reference,
                  "observed_result": self.observed_result, "confidence": self.confidence,
                  "physically_confirmed": bool(self.physically_confirmed),
                  "visually_confirmed": bool(self.visually_confirmed), "coverage": self.coverage.to_dict(),
                  "observed_at": self.observed_at, "notes": self.notes,
                  "profile_fingerprint": self.profile_fingerprint,
                  "algorithm_fingerprint": self.algorithm_fingerprint,
                  "schema_identity": self.schema_identity}
        if include_id:
            result["evidence_id"] = self.evidence_id
        return result

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "Evidence":
        for name in ("physically_confirmed", "visually_confirmed"):
            if name in value and not isinstance(value[name], bool):
                raise KnowledgeError(f"{name} must be a boolean")
        if "observed_at" not in value:
            raise KnowledgeError("observed_at is required")
        for name in ("evidence_id", "profile_fingerprint", "algorithm_fingerprint"):
            if name in value and value[name] is None:
                raise KnowledgeError(f"{name} must not be null")
        return cls(source=value["source"], source_reference=value.get("source_reference"),
                   observed_result=value.get("observed_result"), confidence=value.get("confidence", 0),
                   physically_confirmed=value.get("physically_confirmed", False),
                   visually_confirmed=value.get("visually_confirmed", False),
                   coverage=Coverage.from_dict(value.get("coverage")), observed_at=value["observed_at"],
                   notes=str(value.get("notes", "")), evidence_id=str(value.get("evidence_id", "")),
                   profile_fingerprint=str(value.get("profile_fingerprint", "")),
                   algorithm_fingerprint=str(value.get("algorithm_fingerprint", "")),
                   schema_identity=value.get("schema_identity", SCHEMA_VERSION))


@dataclass(slots=True)
class KnowledgeFact:
    semantic_key: str
    capability: str
    location: ChannelRange | None = None
    safe_ranges: tuple[tuple[int, int], ...] = ()
    state: KnowledgeState = KnowledgeState.UNKNOWN
    asserted_result: Any = None
    evidence: list[Evidence] = field(default_factory=list)
    profile_fingerprint: str = ""
    algorithm_fingerprint: str = ""
    schema_identity: int = SCHEMA_VERSION
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    last_tested_at: str | None = None
    stale_reason: str | None = None
    safe_range_disputes: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.semantic_key = _required_text(self.semantic_key, "semantic_key")
        self.capability = _required_text(self.capability, "capability")
        self.state = KnowledgeState(self.state)
        self.safe_ranges = tuple(sorted({(int(a), int(b)) for a, b in self.safe_ranges}))
        if any(not 0 <= a <= b <= 255 for a, b in self.safe_ranges):
            raise KnowledgeError("safe ranges must be bounded DMX byte ranges")
        self.asserted_result = _json_value(self.asserted_result)
        self.created_at = _validated_timestamp(self.created_at, "created_at")
        self.updated_at = _validated_timestamp(self.updated_at, "updated_at")
        if self.last_tested_at is not None:
            self.last_tested_at = _validated_timestamp(self.last_tested_at, "last_tested_at")

    @property
    def confidence(self) -> int:
        matching = [item.confidence for item in self.active_evidence
                    if _canonical(item.observed_result) == _canonical(self.asserted_result)]
        return max(matching, default=0)

    @property
    def active_evidence(self) -> tuple[Evidence, ...]:
        if self.state is KnowledgeState.STALE:
            return ()
        return tuple(item for item in self.evidence
                     if item.profile_fingerprint == self.profile_fingerprint
                     and item.algorithm_fingerprint == self.algorithm_fingerprint
                     and item.schema_identity == self.schema_identity)

    @property
    def coverage(self) -> Coverage:
        result = Coverage()
        for item in self.active_evidence:
            result = result.merge(item.coverage, aggregate=True)
        return result

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(sorted({item.source for item in self.evidence}))

    @property
    def executable_authorization(self) -> bool:
        """Knowledge never grants hardware authorization, including restricted semantics."""
        return False

    def record(self, item: Evidence) -> "KnowledgeFact":
        item = deepcopy(item)
        if not item.profile_fingerprint and not item.algorithm_fingerprint:
            # Direct callers receive the same deterministic scoping as the
            # FixtureKnowledge facade; an unscoped item may never affect state.
            item.profile_fingerprint = self.profile_fingerprint
            item.algorithm_fingerprint = self.algorithm_fingerprint
            item.schema_identity = self.schema_identity
        elif not item.profile_fingerprint or not item.algorithm_fingerprint:
            raise KnowledgeError("evidence identity must be complete")
        for existing in self.evidence:
            if existing.evidence_id == item.evidence_id:
                if _canonical(existing.to_dict(include_id=False)) != _canonical(item.to_dict(include_id=False)):
                    raise KnowledgeError("evidence_id is reused with a different payload")
                return self
        previous_state = self.state
        previous_active = self.active_evidence
        was_empty = not previous_active
        self.evidence.append(item)
        self.evidence.sort(key=lambda evidence: (_timestamp_instant(evidence.observed_at), evidence.evidence_id))
        # Preserve historical evidence without changing the state of current knowledge.
        if (item.profile_fingerprint != self.profile_fingerprint
                or item.algorithm_fingerprint != self.algorithm_fingerprint
                or item.schema_identity != self.schema_identity):
            return self
        self.updated_at = max((self.updated_at, item.observed_at), key=_timestamp_instant)
        self.last_tested_at = max(filter(None, (self.last_tested_at, item.observed_at)), key=_timestamp_instant)
        if previous_state in (KnowledgeState.UNKNOWN, KnowledgeState.STALE) or was_empty:
            self.asserted_result = deepcopy(item.observed_result)
            self.state = KnowledgeState.CONFIRMED if item.strong_confirmation else KnowledgeState.SUSPECTED
        elif previous_state is KnowledgeState.CONFLICTING or any(
                _canonical(existing.observed_result) != _canonical(item.observed_result)
                and _coverage_overlaps(existing.coverage, item.coverage)
                for existing in previous_active):
            # Compare overlapping observations even when the new result agrees
            # with the assertion. Disjoint support describes a response curve.
            self.state = KnowledgeState.CONFLICTING
        elif _canonical(item.observed_result) != _canonical(self.asserted_result):
            self.state = KnowledgeState.SUSPECTED
        elif item.strong_confirmation or previous_state is KnowledgeState.CONFIRMED:
            self.state = KnowledgeState.CONFIRMED
        else:
            self.state = KnowledgeState.SUSPECTED
        self.stale_reason = None
        return self

    def mark_stale(self, reason: str) -> None:
        self.state = KnowledgeState.STALE
        self.stale_reason = _required_text(reason, "stale reason")
        self.updated_at = _now()

    def to_dict(self) -> dict[str, Any]:
        return {"semantic_key": self.semantic_key, "capability": self.capability,
                "location": self.location.to_dict() if self.location else None,
                "safe_ranges": [list(v) for v in self.safe_ranges], "state": self.state.value,
                "asserted_result": self.asserted_result, "evidence": [item.to_dict() for item in self.evidence],
                "profile_fingerprint": self.profile_fingerprint,
                "algorithm_fingerprint": self.algorithm_fingerprint, "schema_identity": self.schema_identity,
                "created_at": self.created_at, "updated_at": self.updated_at,
                "last_tested_at": self.last_tested_at, "stale_reason": self.stale_reason,
                "safe_range_disputes": deepcopy(self.safe_range_disputes)}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "KnowledgeFact":
        declared_state = KnowledgeState(value.get("state", "unknown"))
        fact = cls(semantic_key=value["semantic_key"], capability=value["capability"],
                   location=ChannelRange.from_dict(value["location"]) if value.get("location") else None,
                   safe_ranges=tuple(tuple(v) for v in value.get("safe_ranges", ())),
                   state=declared_state, asserted_result=value.get("asserted_result"),
                   evidence=[Evidence.from_dict(v) for v in value.get("evidence", ())],
                   profile_fingerprint=_required_text(value.get("profile_fingerprint"), "profile_fingerprint"),
                   algorithm_fingerprint=_required_text(value.get("algorithm_fingerprint"), "algorithm_fingerprint"),
                   schema_identity=int(value.get("schema_identity", SCHEMA_VERSION)),
                   created_at=value["created_at"], updated_at=value["updated_at"],
                   last_tested_at=value.get("last_tested_at"), stale_reason=value.get("stale_reason"),
                   safe_range_disputes=deepcopy(value.get("safe_range_disputes", [])))
        # Schema-2 evidence predating evidence-level identities inherits the fact identity.
        for item in fact.evidence:
            if not item.profile_fingerprint and not item.algorithm_fingerprint:
                item.profile_fingerprint = fact.profile_fingerprint
                item.algorithm_fingerprint = fact.algorithm_fingerprint
                item.schema_identity = fact.schema_identity
        unique: dict[str, Evidence] = {}
        for item in fact.evidence:
            previous = unique.get(item.evidence_id)
            if previous is not None and _canonical(previous.to_dict(include_id=False)) != _canonical(item.to_dict(include_id=False)):
                raise KnowledgeError("evidence_id is reused with a different payload")
            unique.setdefault(item.evidence_id, item)  # identical duplicates: deterministically keep first
        fact.evidence = sorted(unique.values(), key=lambda item: (_timestamp_instant(item.observed_at), item.evidence_id))
        if not isinstance(fact.safe_range_disputes, list):
            raise KnowledgeError("safe_range_disputes must be a list")
        for dispute in fact.safe_range_disputes:
            if not isinstance(dispute, Mapping) or not isinstance(dispute.get("safe_ranges"), list) \
                    or not isinstance(dispute.get("evidence_ids"), list):
                raise KnowledgeError("safe range dispute provenance is invalid")
            for evidence_id in dispute["evidence_ids"]:
                _required_text(evidence_id, "safe range dispute evidence_id")
        if declared_state is KnowledgeState.CONFIRMED:
            matching = [item for item in fact.active_evidence
                        if _canonical(item.observed_result) == _canonical(fact.asserted_result)]
            active = fact.active_evidence
            contradictory = any(
                _canonical(left.observed_result) != _canonical(right.observed_result)
                and _coverage_overlaps(left.coverage, right.coverage)
                for index, left in enumerate(active)
                for right in active[index + 1:])
            if contradictory or not any(item.strong_confirmation for item in matching):
                raise KnowledgeError("confirmed fact has inconsistent active evidence")
        if fact.safe_range_disputes and fact.state is not KnowledgeState.STALE:
            fact.state = KnowledgeState.CONFLICTING
        return fact


@dataclass(slots=True)
class FixtureKnowledge:
    identity: FixtureIdentity
    profile_fingerprint: str
    algorithm_fingerprint: str
    facts: dict[str, KnowledgeFact] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def query(self, semantic_key: str) -> KnowledgeFact | None:
        return self.facts.get(semantic_key)

    def capabilities(self, *, state: KnowledgeState | str | None = None) -> tuple[KnowledgeFact, ...]:
        wanted = KnowledgeState(state) if state is not None else None
        return tuple(self.facts[key] for key in sorted(self.facts)
                     if wanted is None or self.facts[key].state is wanted)

    def record_observation(self, semantic_key: str, capability: Capability | str, evidence: Evidence, *,
                           location: ChannelRange | None = None,
                           safe_ranges: Iterable[tuple[int, int]] = ()) -> KnowledgeFact:
        key = _required_text(semantic_key, "semantic_key")
        capability_value = capability.value if isinstance(capability, Capability) else _required_text(capability, "capability")
        incoming_ranges = tuple(sorted({(int(a), int(b)) for a, b in safe_ranges}))
        if location and (location.channel > self.identity.channel_count or
                         (location.fine_channel or 0) > self.identity.channel_count):
            raise KnowledgeError("channel location exceeds fixture channel count")
        fact = self.facts.get(key)
        if fact is None:
            fact = KnowledgeFact(key, capability_value, location, incoming_ranges,
                                 profile_fingerprint=self.profile_fingerprint,
                                 algorithm_fingerprint=self.algorithm_fingerprint)
            self.facts[key] = fact
        elif fact.capability != capability_value or (location is not None and fact.location != location):
            raise KnowledgeError("semantic key cannot silently change capability or channel location")
        # Transition identity first: dispute handling must never hide STALE and
        # accidentally reactivate obsolete evidence under its former identity.
        if fact.state is KnowledgeState.STALE:
            fact.profile_fingerprint = self.profile_fingerprint
            fact.algorithm_fingerprint = self.algorithm_fingerprint
            fact.schema_identity = SCHEMA_VERSION
        if fact.safe_ranges != incoming_ranges:
            dispute = {"safe_ranges": [list(value) for value in incoming_ranges],
                       "evidence_ids": [evidence.evidence_id]}
            if dispute not in fact.safe_range_disputes:
                fact.safe_range_disputes.append(dispute)
            fact.state = KnowledgeState.CONFLICTING
        item = deepcopy(evidence)
        item.profile_fingerprint = self.profile_fingerprint
        item.algorithm_fingerprint = self.algorithm_fingerprint
        item.schema_identity = SCHEMA_VERSION
        fact.record(item)
        if fact.safe_range_disputes:
            fact.state = KnowledgeState.CONFLICTING
        self.updated_at = fact.updated_at
        return fact

    def merge(self, other: "FixtureKnowledge") -> "FixtureKnowledge":
        """Append another record's evidence without weakening normal merge rules."""
        if other.identity != self.identity:
            raise KnowledgeError("knowledge from different fixture scopes cannot be merged")
        if (other.profile_fingerprint != self.profile_fingerprint or
                other.algorithm_fingerprint != self.algorithm_fingerprint):
            raise KnowledgeError("knowledge with incompatible profile or algorithm fingerprints cannot be merged")
        candidate = deepcopy(self)
        for incoming in other.capabilities():
            if incoming.schema_identity != SCHEMA_VERSION:
                raise KnowledgeError("knowledge with incompatible schema identity cannot be merged")
            if incoming.semantic_key not in candidate.facts:
                candidate.facts[incoming.semantic_key] = KnowledgeFact.from_dict(incoming.to_dict())
                continue
            current = candidate.facts[incoming.semantic_key]
            if current.capability != incoming.capability or current.location != incoming.location:
                raise KnowledgeError("matching semantic keys have incompatible definitions")
            for existing_dispute in incoming.safe_range_disputes:
                dispute = deepcopy(existing_dispute)
                if dispute not in current.safe_range_disputes:
                    current.safe_range_disputes.append(dispute)
            if current.safe_ranges != incoming.safe_ranges:
                dispute = {"safe_ranges": [list(value) for value in incoming.safe_ranges],
                           "evidence_ids": [item.evidence_id for item in incoming.evidence]}
                if dispute not in current.safe_range_disputes:
                    current.safe_range_disputes.append(dispute)
            for item in incoming.evidence:
                imported = Evidence.from_dict(item.to_dict())
                is_current = (imported.profile_fingerprint == candidate.profile_fingerprint
                              and imported.algorithm_fingerprint == candidate.algorithm_fingerprint
                              and imported.schema_identity == SCHEMA_VERSION)
                if current.state is KnowledgeState.STALE and not is_current:
                    # Preserve obsolete provenance without allowing it to
                    # reactivate stale knowledge.
                    duplicate = next((old for old in current.evidence
                                      if old.evidence_id == imported.evidence_id), None)
                    if duplicate and _canonical(duplicate.to_dict(include_id=False)) != _canonical(imported.to_dict(include_id=False)):
                        raise KnowledgeError("evidence_id is reused with a different payload")
                    if duplicate is None:
                        current.evidence.append(imported)
                        current.evidence.sort(key=lambda evidence: (_timestamp_instant(evidence.observed_at), evidence.evidence_id))
                    continue
                if current.state is KnowledgeState.STALE:
                    current.profile_fingerprint = candidate.profile_fingerprint
                    current.algorithm_fingerprint = candidate.algorithm_fingerprint
                    current.schema_identity = SCHEMA_VERSION
                current.record(imported)
            if current.safe_range_disputes and current.state is not KnowledgeState.STALE:
                current.state = KnowledgeState.CONFLICTING
        candidate.updated_at = max((candidate.updated_at, other.updated_at), key=_timestamp_instant)
        # Apply only after the entire candidate validates. Keep the existing
        # fact objects live for callers that retain a query/record reference.
        for key, merged in candidate.facts.items():
            current = self.facts.get(key)
            if current is None:
                self.facts[key] = merged
            else:
                for attribute in fields(KnowledgeFact):
                    setattr(current, attribute.name, getattr(merged, attribute.name))
        self.updated_at = candidate.updated_at
        return self

    def mark_stale_for_identity(self, *, profile_fingerprint: str | None = None,
                                algorithm_fingerprint: str | None = None,
                                schema_identity: int = SCHEMA_VERSION) -> tuple[str, ...]:
        reasons = []
        if profile_fingerprint is not None and profile_fingerprint != self.profile_fingerprint:
            reasons.append("profile fingerprint changed")
        if algorithm_fingerprint is not None and algorithm_fingerprint != self.algorithm_fingerprint:
            reasons.append("algorithm fingerprint changed")
        changed = []
        for key, fact in sorted(self.facts.items()):
            fact_reasons = list(reasons)
            if fact.schema_identity != int(schema_identity):
                fact_reasons.append("knowledge schema identity changed")
            if fact_reasons:
                fact.mark_stale("; ".join(fact_reasons)); changed.append(key)
        if changed:
            self.updated_at = _now()
        return tuple(changed)

    def to_dict(self) -> dict[str, Any]:
        return {"identity": self.identity.to_dict(), "profile_fingerprint": self.profile_fingerprint,
                "algorithm_fingerprint": self.algorithm_fingerprint, "created_at": self.created_at,
                "updated_at": self.updated_at,
                "facts": {key: self.facts[key].to_dict() for key in sorted(self.facts)}}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "FixtureKnowledge":
        result = cls(FixtureIdentity.from_dict(value["identity"]),
                     _required_text(value.get("profile_fingerprint"), "profile_fingerprint"),
                     _required_text(value.get("algorithm_fingerprint"), "algorithm_fingerprint"),
                     created_at=_validated_timestamp(value.get("created_at"), "created_at"),
                     updated_at=_validated_timestamp(value.get("updated_at"), "updated_at"))
        result.facts = {str(key): KnowledgeFact.from_dict(fact)
                        for key, fact in value.get("facts", {}).items()}
        for key, fact in result.facts.items():
            if key != fact.semantic_key:
                raise KnowledgeError("fact semantic key mismatch")
            if fact.location and (fact.location.channel > result.identity.channel_count or
                                  (fact.location.fine_channel or 0) > result.identity.channel_count):
                raise KnowledgeError("fact channel location exceeds fixture channel count")
        return result


def _migrate_v1_to_v2(document: dict[str, Any]) -> dict[str, Any]:
    """Add deterministic record keys to the initial list-based draft schema."""
    migrated = deepcopy(document)
    if "records" not in migrated or not isinstance(migrated["records"], list):
        raise CorruptKnowledgeStore("schema 1 records must be a list")
    mapped = {}
    for raw in migrated["records"]:
        identity = FixtureIdentity.from_dict(raw["identity"])
        if identity.key in mapped:
            raise CorruptKnowledgeStore("duplicate fixture identity in schema 1 records")
        mapped[identity.key] = raw
    migrated["records"] = mapped
    migrated["schema_version"] = 2
    return migrated


MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {1: _migrate_v1_to_v2}


def migrate_document(document: Mapping[str, Any]) -> dict[str, Any]:
    """Migrate without mutating input; calling this repeatedly is idempotent."""
    if not isinstance(document, Mapping):
        raise CorruptKnowledgeStore("fixture knowledge root must be an object")
    result = deepcopy(dict(document))
    version = result.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise CorruptKnowledgeStore("fixture knowledge schema_version is missing or invalid")
    if version > SCHEMA_VERSION or version < 1:
        raise UnsupportedSchemaVersion(f"unsupported fixture knowledge schema version: {version}")
    while version < SCHEMA_VERSION:
        migration = MIGRATIONS.get(version)
        if migration is None:
            raise UnsupportedSchemaVersion(f"no fixture knowledge migration from schema {version}")
        result = migration(result)
        next_version = result.get("schema_version")
        if not isinstance(next_version, int) or next_version <= version:
            raise CorruptKnowledgeStore("fixture knowledge migration made no progress")
        version = next_version
    return result


class FixtureKnowledgeStore:
    """Small collection/store API with atomic, deterministic JSON persistence."""

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.records: dict[str, FixtureKnowledge] = {}
        self._expected_prior_fingerprints: dict[str, tuple[str, str]] = {}

    def create(self, identity: FixtureIdentity, *, profile_fingerprint: str,
               algorithm_fingerprint: str) -> FixtureKnowledge:
        key = identity.key
        existing = self.records.get(key)
        if existing is not None:
            if (existing.profile_fingerprint != profile_fingerprint or
                    existing.algorithm_fingerprint != algorithm_fingerprint):
                self._expected_prior_fingerprints.setdefault(key, (
                    existing.profile_fingerprint, existing.algorithm_fingerprint))
                existing.mark_stale_for_identity(profile_fingerprint=profile_fingerprint,
                                                 algorithm_fingerprint=algorithm_fingerprint)
                existing.profile_fingerprint = str(profile_fingerprint)
                existing.algorithm_fingerprint = str(algorithm_fingerprint)
            return existing
        knowledge = FixtureKnowledge(identity, str(profile_fingerprint), str(algorithm_fingerprint))
        self.records[key] = knowledge
        return knowledge

    def get(self, identity: FixtureIdentity) -> FixtureKnowledge | None:
        return self.records.get(identity.key)

    def query(self, identity: FixtureIdentity, semantic_key: str) -> KnowledgeFact | None:
        knowledge = self.get(identity)
        return knowledge.query(semantic_key) if knowledge else None

    def to_document(self) -> dict[str, Any]:
        return {"schema_version": SCHEMA_VERSION,
                "records": {key: self.records[key].to_dict() for key in sorted(self.records)}}

    def serialize(self) -> str:
        return json.dumps(self.to_document(), ensure_ascii=False, indent=2, sort_keys=True,
                          allow_nan=False) + "\n"

    def load(self) -> "FixtureKnowledgeStore":
        """Load completely or raise; existing memory and source file remain untouched."""
        try:
            raw = self.path.read_text(encoding="utf-8")
            def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
                result: dict[str, Any] = {}
                for key, value in pairs:
                    if key in result:
                        raise CorruptKnowledgeStore(f"duplicate JSON object key: {key}")
                    result[key] = value
                return result

            parsed = json.loads(raw, object_pairs_hook=reject_duplicate_keys)
            document = migrate_document(parsed)
            records_raw = document.get("records")
            if not isinstance(records_raw, Mapping):
                raise CorruptKnowledgeStore("fixture knowledge records must be an object")
            loaded: dict[str, FixtureKnowledge] = {}
            for stored_key, value in records_raw.items():
                knowledge = FixtureKnowledge.from_dict(value)
                if stored_key != knowledge.identity.key:
                    raise CorruptKnowledgeStore("fixture knowledge identity key mismatch")
                loaded[stored_key] = knowledge
        except (UnsupportedSchemaVersion, CorruptKnowledgeStore):
            raise
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise CorruptKnowledgeStore(f"cannot load fixture knowledge from {self.path}") from exc
        self.records = loaded
        return self

    @classmethod
    def open(cls, path: str | os.PathLike[str]) -> "FixtureKnowledgeStore":
        return cls(path).load()

    def save(self, *, replace: Callable[[str, str], None] = os.replace) -> Path:
        """Fsync a same-directory temporary file, then atomically replace the target."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _store_lock(self.path):
            return self._save_locked(replace=replace)

    def _save_locked(self, *, replace: Callable[[str, str], None]) -> Path:
        """Merge a current valid disk snapshot before atomic replacement."""
        temporary: str | None = None
        with _advisory_file_lock(self.path):
            try:
                # An injected replacement is a low-level atomicity test hook; do
                # not reinterpret its deliberately non-JSON sentinel as a store.
                if self.path.exists() and replace is os.replace:
                    latest = FixtureKnowledgeStore(self.path).load()
                    for key, disk_record in latest.records.items():
                        current = self.records.get(key)
                        if current is None:
                            self.records[key] = disk_record
                        else:
                            prior = self._expected_prior_fingerprints.get(key)
                            disk_fingerprints = (disk_record.profile_fingerprint,
                                                 disk_record.algorithm_fingerprint)
                            if prior == disk_fingerprints and disk_fingerprints != (
                                    current.profile_fingerprint, current.algorithm_fingerprint):
                                disk_record.mark_stale_for_identity(
                                    profile_fingerprint=current.profile_fingerprint,
                                    algorithm_fingerprint=current.algorithm_fingerprint)
                                disk_record.profile_fingerprint = current.profile_fingerprint
                                disk_record.algorithm_fingerprint = current.algorithm_fingerprint
                            current.merge(disk_record)
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent,
                                                 prefix=f".{self.path.name}.", suffix=".tmp",
                                                 delete=False) as handle:
                    temporary = handle.name
                    handle.write(self.serialize())
                    handle.flush()
                    os.fsync(handle.fileno())
                replace(temporary, str(self.path))
                temporary = None
                try:
                    directory_fd = os.open(self.path.parent, os.O_RDONLY)
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
                except OSError:
                    # Some platforms reject directory fsync; replacement is still atomic.
                    pass
                self._expected_prior_fingerprints.clear()
                return self.path
            finally:
                if temporary is not None:
                    try:
                        os.unlink(temporary)
                    except FileNotFoundError:
                        pass


@contextmanager
def _advisory_file_lock(path: Path):
    """Non-blocking OS lock; stale lock files have no ownership semantics."""
    lock_path = path.with_name(f".{path.name}.lock")
    handle = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            if handle.tell() == 0:
                handle.write(b"\0"); handle.flush()
            handle.seek(0)
            try: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise KnowledgeError("concurrent fixture knowledge writer detected") from exc
        else:
            import fcntl
            try: fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise KnowledgeError("concurrent fixture knowledge writer detected") from exc
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


_STORE_LOCKS: dict[str, threading.RLock] = {}
_STORE_LOCKS_GUARD = threading.Lock()


def _store_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _STORE_LOCKS_GUARD:
        return _STORE_LOCKS.setdefault(key, threading.RLock())
