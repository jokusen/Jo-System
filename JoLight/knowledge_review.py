"""JoLight fixture knowledge gap prioritization, independent of research execution.

Uses the existing autonomous-learning planner's capability order and evidence
tiers. This diagnostic never creates probe steps, channel commands, or output
authority, and never modifies a fixture knowledge record.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Iterable

from .fixture_knowledge import (
    CONFIRMATION_THRESHOLD, SCHEMA_VERSION, Capability, FixtureKnowledge,
    KnowledgeFact, KnowledgeState, _canonical,
)

MAX_BYTES = 4 * 1024 * 1024
MAX_FACTS = 512
MAX_EVIDENCE_PER_FACT = 256

# Original autonomous-learning planner capability order.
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


def _text(value):
    if not isinstance(value,str) or not value.strip() or len(value)>1024:
        raise ValueError("Invalid fingerprint")
    return value


def _facts_by_capability(knowledge: FixtureKnowledge):
    grouped = {}
    unknown = 0
    for fact in knowledge.capabilities():
        try:
            capability = Capability(fact.capability)
        except ValueError:
            unknown += 1
            continue
        grouped.setdefault(capability,[]).append(fact)
    return {cap:tuple(sorted(facts,key=lambda fact:fact.semantic_key)) for cap,facts in grouped.items()}, unknown


def _matching(fact):
    return [item for item in fact.active_evidence
            if _canonical(item.observed_result) == _canonical(fact.asserted_result)]


def _need(facts: tuple[KnowledgeFact,...], threshold: int,
          knowledge: FixtureKnowledge, fingerprint_match: bool | None):
    if not facts:
        return 3,"unknown_capability"
    states = {fact.state for fact in facts}
    if (fingerprint_match is False or KnowledgeState.STALE in states or any(
        fact.profile_fingerprint != knowledge.profile_fingerprint
        or fact.algorithm_fingerprint != knowledge.algorithm_fingerprint
        or fact.schema_identity != SCHEMA_VERSION for fact in facts)):
        return 0,"stale_revalidation"
    if KnowledgeState.CONFLICTING in states or any(fact.safe_range_disputes for fact in facts):
        return 1,"conflict_retest"
    if KnowledgeState.SUSPECTED in states or KnowledgeState.UNKNOWN in states:
        return 2,"targeted_confirmation"
    if any(not any(item.strong_confirmation for item in _matching(fact)) for fact in facts):
        return 2,"targeted_confirmation"
    if any(fact.confidence < threshold for fact in facts):
        return 2,"low_confidence_retest"
    # Coverage must support the asserted result, not a disjoint observation
    # reporting some other response. Mere recorded coverage is insufficient.
    if any(not any(item.strong_confirmation and item.confidence >= threshold and
                   (item.coverage.tested_points or item.coverage.tested_ranges)
                   for item in _matching(fact)) for fact in facts):
        return 4,"coverage_confirmation"
    return None


def _target_groups(facts):
    locations = sorted({fact.location for fact in facts if fact.location is not None},
                       key=lambda loc:(loc.channel,loc.minimum,loc.maximum,
                                       loc.fine_channel if loc.fine_channel is not None else -1))
    groups = [(loc,tuple(fact for fact in facts if fact.location==loc)) for loc in locations]
    unlocated = tuple(fact for fact in facts if fact.location is None)
    if unlocated or not facts:
        groups.append((None,unlocated))
    return groups


def audit_knowledge(knowledge: FixtureKnowledge, *, expected: Iterable[Capability|str]=(),
                    confirmation_threshold: int=CONFIRMATION_THRESHOLD,
                    current_profile_fingerprint: str|None=None,
                    current_algorithm_fingerprint: str|None=None):
    """Review recorded capability targets. No channel/step details are returned."""
    if type(confirmation_threshold) is not int or not 0<=confirmation_threshold<=10000:
        raise ValueError("Invalid confirmation threshold")
    if not isinstance(knowledge,FixtureKnowledge) or len(knowledge.facts)>MAX_FACTS:
        raise ValueError("Invalid knowledge record")
    if (current_profile_fingerprint is None)!=(current_algorithm_fingerprint is None):
        raise ValueError("Supply both current fingerprints or neither")
    fingerprint_match = None
    if current_profile_fingerprint is not None:
        fingerprint_match = (_text(current_profile_fingerprint)==knowledge.profile_fingerprint
                             and _text(current_algorithm_fingerprint)==knowledge.algorithm_fingerprint)
    grouped, unclassified = _facts_by_capability(knowledge)
    declared = set(Capability(cap) for cap in expected)
    capabilities = sorted(set(grouped)|declared,key=lambda cap:(_RANK.get(cap,999),cap.value))
    gaps=[];restricted=[];covered=0
    for cap in capabilities:
        facts=grouped.get(cap,())
        for ordinal,(location,target_facts) in enumerate(_target_groups(facts),1):
            # The ordinal distinguishes target groups without leaking raw channel data.
            target={"capability":cap.value,"target_ordinal":ordinal,"located":location is not None,
                    "fact_count":len(target_facts)}
            if cap in _RESTRICTED:
                restricted.append({**target,"reason":"restricted_not_planned"})
                continue
            need=_need(target_facts,confirmation_threshold,knowledge,fingerprint_match)
            if need is None:
                covered+=1
                continue
            tier,reason=need
            gaps.append({**target,"tier":tier,"reason":reason})
    gaps.sort(key=lambda row:(row["tier"],_RANK.get(Capability(row["capability"]),999),
                              row["capability"],row["target_ordinal"]))
    return {"schema":"jolight-knowledge-review-v1","gaps":gaps,"restricted":restricted,
            "covered_target_count":covered,"unclassified_fact_count":unclassified,
            "record_matches_supplied_fingerprints":fingerprint_match,
            "confirmation_threshold":confirmation_threshold,
            "capability_inventory_complete_verified":False,"physical_evidence_verified":False,
            "hardware_execution_authorized":False,"research_steps_generated":False}


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key]=value
    return result


def _invalid_constant(_):
    raise ValueError("Invalid JSON constant")


def _load_record(path: Path):
    if not path.is_file():
        raise ValueError("Not a regular file")
    with path.open("rb") as stream:
        raw=stream.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:
        raise ValueError("Knowledge record too large")
    doc=json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    if not isinstance(doc,dict) or not isinstance(doc.get("facts"),dict) or len(doc["facts"])>MAX_FACTS:
        raise ValueError("Invalid fact collection")
    for fact in doc["facts"].values():
        if not isinstance(fact,dict) or not isinstance(fact.get("evidence"),list) or len(fact["evidence"])>MAX_EVIDENCE_PER_FACT:
            raise ValueError("Invalid evidence collection")
    return FixtureKnowledge.from_dict(doc)


def main(argv: list[str]|None=None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record",type=Path)
    parser.add_argument("--expected",action="append",choices=[cap.value for cap in Capability],default=[])
    parser.add_argument("--confirmation-threshold",type=int,default=CONFIRMATION_THRESHOLD)
    parser.add_argument("--current-profile-fingerprint")
    parser.add_argument("--current-algorithm-fingerprint")
    args=parser.parse_args(argv)
    try:
        report=audit_knowledge(_load_record(args.record),expected=args.expected,
                               confirmation_threshold=args.confirmation_threshold,
                               current_profile_fingerprint=args.current_profile_fingerprint,
                               current_algorithm_fingerprint=args.current_algorithm_fingerprint)
        print(json.dumps(report,allow_nan=False,sort_keys=True))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError):
        print("Invalid or unavailable fixture knowledge record",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
