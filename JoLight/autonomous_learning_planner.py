"""Deterministic, hardware-free planning for VisionLab fixture research.

The planner only selects existing :class:`ResearchStep` objects.  It neither
executes those steps nor grants physical-output authority, and it never changes
Fixture Knowledge.  Capability order is deliberately explicit: core optical,
core motion, core colour, motion refinement, then optical/effect detail.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Iterable

from .fixture_knowledge import (CONFIRMATION_THRESHOLD, Capability, FixtureIdentity,
                                FixtureKnowledge, KnowledgeFact, KnowledgeState)
from .fixture_research_integration import (ALGORITHM_ID as RESEARCH_ALGORITHM_ID,
                                           SCHEMA_VERSION as RESEARCH_SCHEMA_VERSION,
                                           ResearchStep, is_safe_mixed_dimmer_step,
                                           step_restriction)


SCHEMA_VERSION = 1
ALGORITHM_ID = "jolight.autonomous-learning-planner.p0/v1"

# Lower is more important.  Never derive this ordering from caller containers.
_CAPABILITY_ORDER = (
    Capability.EMITTER, Capability.DIMMER,
    Capability.PAN, Capability.TILT, Capability.MOVEMENT,
    Capability.RGB, Capability.RGBW, Capability.UV, Capability.COLOR_WHEEL,
    Capability.PAN_FINE, Capability.TILT_FINE, Capability.MOVEMENT_SPEED,
    Capability.GOBO, Capability.ROTATION, Capability.ACTIVE_EMITTING_AREA,
    Capability.OTHER_EFFECT,
)
_RANK = {capability: rank for rank, capability in enumerate(_CAPABILITY_ORDER)}
_RESTRICTED = frozenset({Capability.AUTO_SOUND, Capability.RESET_SERVICE,
                         Capability.SHUTTER_STROBE, Capability.MOVEMENT_SPEED})
_PHYSICAL_WORDS = ("haze", "hazer", "nebel", "fog", "fan", "lüfter", "physical output")


@dataclass(frozen=True, slots=True)
class PlannerPolicy:
    """Finite V1 limits; ``max_steps=0`` is a valid inspection-only plan."""

    max_steps: int = 12
    max_points_per_capability: int = 3
    confirmation_threshold: int = CONFIRMATION_THRESHOLD

    def __post_init__(self) -> None:
        if any(type(value) is not int for value in (self.max_steps, self.max_points_per_capability, self.confirmation_threshold)):
            raise ValueError("planner limits must be integers")
        if not 0 <= self.max_steps <= 1_024:
            raise ValueError("max_steps must be between 0 and 1024")
        if not 1 <= self.max_points_per_capability <= 16:
            raise ValueError("max_points_per_capability must be between 1 and 16")
        if not 0 <= self.confirmation_threshold <= 10_000:
            raise ValueError("confirmation_threshold must be between 0 and 10000")

    def to_dict(self) -> dict[str, int]:
        return {"max_steps": self.max_steps,
                "max_points_per_capability": self.max_points_per_capability,
                "confirmation_threshold": self.confirmation_threshold}


@dataclass(frozen=True, slots=True)
class PlannedProbe:
    step: ResearchStep
    priority: int
    reason: str
    semantic_keys: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"step": self.step.to_dict(), "priority": self.priority,
                "reason": self.reason, "semantic_keys": list(self.semantic_keys)}


@dataclass(frozen=True, slots=True)
class PlanRecord:
    kind: str
    reason: str
    capability: str | None = None
    step_id: str | None = None
    semantic_keys: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "reason": self.reason, "capability": self.capability,
                "step_id": self.step_id, "semantic_keys": list(self.semantic_keys)}


@dataclass(frozen=True, slots=True)
class PlannerProvenance:
    schema_version: int = SCHEMA_VERSION
    algorithm_id: str = ALGORITHM_ID
    research_schema_version: int = RESEARCH_SCHEMA_VERSION
    research_algorithm_id: str = RESEARCH_ALGORITHM_ID

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": self.schema_version, "algorithm_id": self.algorithm_id,
                "research_schema_version": self.research_schema_version,
                "research_algorithm_id": self.research_algorithm_id}


@dataclass(frozen=True, slots=True)
class LearningPlan:
    identity: FixtureIdentity
    policy: PlannerPolicy
    provenance: PlannerProvenance
    knowledge_profile_fingerprint: str | None
    knowledge_algorithm_fingerprint: str | None
    probes: tuple[PlannedProbe, ...]
    skipped: tuple[PlanRecord, ...]
    gaps: tuple[PlanRecord, ...]
    early_stop_reason: str | None
    truncation_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return {"provenance": self.provenance.to_dict(), "identity": self.identity.to_dict(),
                "fixture_key": self.identity.key, "knowledge": {
                    "profile_fingerprint": self.knowledge_profile_fingerprint,
                    "algorithm_fingerprint": self.knowledge_algorithm_fingerprint},
                "policy": self.policy.to_dict(),
                "probes": [probe.to_dict() for probe in self.probes],
                "skipped": [item.to_dict() for item in self.skipped],
                "gaps": [item.to_dict() for item in self.gaps],
                "early_stop_reason": self.early_stop_reason,
                "truncation_reason": self.truncation_reason}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)


def _unsafe(identity: FixtureIdentity, step: ResearchStep) -> str | None:
    """Fail closed even when a caller lies about ``executable``."""
    if not step.executable:
        return "research_step_non_executable"
    if step.restriction:
        return "research_step_restricted"
    if step.capability in _RESTRICTED:
        return "restricted_capability"
    spotone = ("spotone" in identity.model.casefold()
               or "spotone" in (identity.profile_id or "").casefold())
    if spotone and step.channel in (7, 10, 11):
        return "spotone_channel_restricted"
    effective_restriction = step_restriction(identity, step)
    if effective_restriction:
        return "fixture_profile_restricted"
    label = step.label.casefold()
    if any(word in label for word in ("auto", "sound", "musik", "reset", "service")):
        return "restricted_semantics"
    # A recognized profile may describe a channel as mixed dimmer/strobe.  Its
    # per-value restriction above is authoritative: safe DIMMER values must not
    # be discarded merely because the human-readable channel name says strobe.
    mixed_safe_dimmer = is_safe_mixed_dimmer_step(identity, step)
    if not mixed_safe_dimmer and any(word in label for word in ("strobe", "shutter")):
        return "restricted_semantics"
    if any(word in label for word in _PHYSICAL_WORDS):
        return "physical_output_semantics"
    return None


def _facts_by_capability(knowledge: FixtureKnowledge | None) -> dict[Capability, tuple[KnowledgeFact, ...]]:
    grouped: dict[Capability, list[KnowledgeFact]] = {}
    if knowledge is not None:
        for fact in knowledge.capabilities():
            try:
                capability = Capability(fact.capability)
            except ValueError:
                continue
            grouped.setdefault(capability, []).append(fact)
    return {capability: tuple(sorted(facts, key=lambda fact: fact.semantic_key))
            for capability, facts in grouped.items()}


def _need(facts: tuple[KnowledgeFact, ...], policy: PlannerPolicy) -> tuple[int, str] | None:
    if not facts:
        return 3, "unknown_capability"
    states = {fact.state for fact in facts}
    if KnowledgeState.STALE in states:
        return 0, "stale_revalidation"
    if KnowledgeState.CONFLICTING in states:
        return 1, "conflict_retest"
    if KnowledgeState.SUSPECTED in states or KnowledgeState.UNKNOWN in states:
        return 2, "targeted_confirmation"
    if any(fact.confidence < policy.confirmation_threshold for fact in facts):
        return 2, "low_confidence_retest"
    # Useful coverage means at least one actual support point/range per fact.
    if any(not (fact.coverage.tested_points or fact.coverage.tested_ranges) for fact in facts):
        return 4, "coverage_confirmation"
    return None


def _informative(steps: tuple[ResearchStep, ...]) -> tuple[ResearchStep, ...]:
    """Order existing points midpoint, endpoints, then quarter-like detail."""
    values = sorted({step.value for step in steps})
    midpoint = (values[0] + values[-1]) / 2
    ordered_values = sorted(values, key=lambda value: (
        0 if value == min(values, key=lambda item: (abs(item - midpoint), item)) else
        1 if value in (values[0], values[-1]) else 2,
        abs(value - midpoint), value))
    value_rank = {value: index for index, value in enumerate(ordered_values)}
    return tuple(sorted(steps, key=lambda step: (value_rank[step.value], step.channel,
                                                  step.step_id, step.label)))


def _is_covered(facts: tuple[KnowledgeFact, ...], value: int) -> bool:
    return any(value in fact.coverage.tested_points
               or any(start <= value <= end for start, end in fact.coverage.tested_ranges)
               for fact in facts)


def plan_learning(identity: FixtureIdentity, knowledge: FixtureKnowledge | None,
                  research_steps: Iterable[ResearchStep],
                  policy: PlannerPolicy = PlannerPolicy()) -> LearningPlan:
    """Return a bounded plan without executing hardware or mutating knowledge."""
    if knowledge is not None and knowledge.identity != identity:
        raise ValueError("knowledge identity does not match planner identity")
    steps = tuple(sorted(research_steps, key=lambda step: (
        _RANK.get(step.capability, 999), step.capability.value, step.channel,
        step.value, step.step_id, step.label)))
    if len({step.step_id for step in steps}) != len(steps):
        raise ValueError("research step IDs must be unique")
    safe: dict[Capability, list[ResearchStep]] = {}
    step_capabilities: set[Capability] = set()
    skipped: list[PlanRecord] = []
    for step in steps:
        step_capabilities.add(step.capability)
        reason = _unsafe(identity, step)
        if reason:
            skipped.append(PlanRecord("step", reason, step.capability.value, step.step_id))
        else:
            safe.setdefault(step.capability, []).append(step)

    facts_by_capability = _facts_by_capability(knowledge)
    capabilities = sorted(step_capabilities.union(facts_by_capability),
                          key=lambda cap: (_RANK.get(cap, 999), cap.value))
    candidates: list[tuple[tuple[Any, ...], PlannedProbe]] = []
    gaps: list[PlanRecord] = []
    for capability in capabilities:
        facts = facts_by_capability.get(capability, ())
        # Location-bearing facts are independent targets.  This prevents a
        # confirmed channel from masking (or consuming the budget for) another
        # unresolved channel with the same capability.
        targets: list[tuple[Any | None, tuple[KnowledgeFact, ...], tuple[ResearchStep, ...] | None]] = []
        locations = sorted({fact.location for fact in facts if fact.location}, key=lambda location: (
            location.channel, location.minimum, location.maximum,
            location.fine_channel if location.fine_channel is not None else -1))
        targets.extend((location, tuple(fact for fact in facts
                                         if fact.location == location), None)
                       for location in locations)
        unlocated = tuple(fact for fact in facts if fact.location is None)
        if unlocated or not facts:
            targets.append((None, unlocated, None))
        elif locations:
            # A known location is not evidence about another channel or
            # uncovered values on that channel. Group those unknown points
            # by channel so the sparse budget does not hide another emitter.
            uncovered: dict[int, list[ResearchStep]] = {}
            for step in safe.get(capability, ()):
                if not any(loc.channel == step.channel and loc.minimum <= step.value <= loc.maximum
                           for loc in locations):
                    uncovered.setdefault(step.channel, []).append(step)
            targets.extend((None, (), tuple(group)) for _, group in sorted(uncovered.items()))
        for target_location, target_facts, explicit_steps in targets:
            need = _need(target_facts, policy)
            keys = tuple(fact.semantic_key for fact in target_facts)
            if need is None:
                skipped.append(PlanRecord("capability", "confirmed_with_adequate_coverage",
                                          capability.value, semantic_keys=keys))
                continue
            tier, reason = need
            available = explicit_steps if explicit_steps is not None else tuple(
                step for step in safe.get(capability, ())
                if target_location is None
                or (step.channel == target_location.channel
                    and target_location.minimum <= step.value <= target_location.maximum))
            if not available:
                gaps.append(PlanRecord("capability", "no_safe_research_step", capability.value,
                                       semantic_keys=keys))
                continue
            ordered = _informative(available)
            if reason in ("unknown_capability", "targeted_confirmation"):
                ordered = tuple(step for step in ordered if not _is_covered(target_facts, step.value)) + tuple(
                    step for step in ordered if _is_covered(target_facts, step.value))
            selected = ordered[:policy.max_points_per_capability]
            for detail_rank, step in enumerate(selected):
                priority = tier * 10_000 + _RANK.get(capability, 999) * 100 + detail_rank
                probe = PlannedProbe(step, priority, reason, keys)
                candidates.append(((tier, _RANK.get(capability, 999), detail_rank,
                                    step.channel, step.value, step.step_id), probe))
            for step in ordered[policy.max_points_per_capability:]:
                skipped.append(PlanRecord("step", "sparse_selection_limit", capability.value,
                                          step.step_id, keys))

    candidates.sort(key=lambda item: item[0])
    # Overlapping knowledge ranges may need the same physical-semantic point.
    # Retain the best priority and all target keys, counting it once in the budget.
    unique: dict[str, PlannedProbe] = {}
    for _, probe in candidates:
        previous = unique.get(probe.step.step_id)
        if previous is None:
            unique[probe.step.step_id] = probe
        else:
            unique[probe.step.step_id] = PlannedProbe(
                previous.step, previous.priority, previous.reason,
                tuple(sorted(set(previous.semantic_keys).union(probe.semantic_keys))),
            )
    probes = tuple(unique.values())[:policy.max_steps]
    truncated = len(unique) > policy.max_steps
    early_stop = None
    if not probes:
        early_stop = "all_relevant_knowledge_confirmed" if not gaps else "no_safe_executable_research_step"
        if policy.max_steps == 0 and candidates:
            early_stop = "zero_step_budget"
    return LearningPlan(identity, policy, PlannerProvenance(),
                        knowledge.profile_fingerprint if knowledge else None,
                        knowledge.algorithm_fingerprint if knowledge else None,
                        probes,
                        tuple(sorted(skipped, key=lambda item: (item.capability or "", item.step_id or "",
                                                                item.kind, item.reason, item.semantic_keys))),
                        tuple(sorted(gaps, key=lambda item: (item.capability or "", item.semantic_keys))),
                        early_stop, "max_step_budget" if truncated else None)
