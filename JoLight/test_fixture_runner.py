"""Offline port of JoLight's original fixture sanity and retry evaluation.

Consumes a caller-supplied sequence of synthetic observation pairs. It has no
engine, camera provider, output adapter, network, or filesystem operations.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from .active_verification import select_next_probe, _MOVEMENT
from .fixture_knowledge import Capability
from .fixture_research_integration import ResearchStep, semantic_steps
from .fixtures import FixturePatch, PROFILES
from .learning_metadata import learning_fixture_identity
from .test_models import FixtureResultStatus, TestProfile
from .vision_fusion import VisionDecision, VisionOutcome, fuse_fixture_observations

_ROLES={"calcam","kicam_left","kicam_right"}


@dataclass(frozen=True, slots=True)
class FixtureReplayResult:
    fixture_id: str
    status: FixtureResultStatus
    decisions: tuple[VisionDecision,...]
    used_step_ids: tuple[str,...]
    errors: tuple[str,...]
    probe_count: int
    retry_count: int
    hardware_verified: bool = False
    output_enabled: bool = False
    execution_authorized: bool = False


def build_fixture_sanity_steps(patch, *, safe_dimmer_percent: int,
                               allow_movement: bool, tests=None) -> tuple[ResearchStep, ...]:
    if patch.profile == "hz200_2":
        raise ValueError("HZ-200 is excluded from automated fixture tests")
    if type(safe_dimmer_percent) is not int or not 0 <= safe_dimmer_percent <= 10:
        raise ValueError("virtual dimmer bound must be 0..10 percent")
    if type(allow_movement) is not bool:
        raise ValueError("explicit virtual movement flag required")
    maximum = min(26, round(255 * safe_dimmer_percent / 100))
    identity = learning_fixture_identity(patch.profile, patch.stable_instance_id)
    steps = semantic_steps(identity, values=(0, maximum))
    def enabled(step):
        if tests is None:
            return True
        cap = step.capability
        if cap in _MOVEMENT:
            return tests.movement
        if cap is Capability.DIMMER or cap is Capability.EMITTER:
            return tests.dimmer
        if cap in {Capability.RGB, Capability.RGBW, Capability.UV, Capability.COLOR_WHEEL}:
            return tests.colors
        return tests.effects
    return tuple(step for step in steps if step.executable and step.restriction is None and enabled(step)
                 and (allow_movement or step.capability not in _MOVEMENT))



def _identifier(value):
    return type(value) is str and 0<len(value)<=200 and value==value.strip() and value.isprintable()


def _fraction(value):
    return type(value) in (int,float) and 0<=value<=1 and math.isfinite(value)


def _observations(values, session_id, measurement_id, seen_frames, identities):
    if type(values) not in (list,tuple) or len(values)>3:
        raise ValueError("bounded observation list required")
    current_roles=set()
    current_ids=set()
    rows=[]
    for row in values:
        if type(row) is not dict:
            raise ValueError("invalid observation")
        camera_id=row.get("camera_device_id")
        role=row.get("camera_role")
        frame=row.get("frame_id")
        if (not _identifier(camera_id) or type(role) is not str or role not in _ROLES
                or not _identifier(frame) or row.get("session_id")!=session_id
                or row.get("measurement_id")!=measurement_id
                or camera_id in current_ids or role in current_roles
                or (camera_id,frame) in seen_frames):
            raise ValueError("foreign, duplicate or unbound observation")
        if (role in identities and identities[role]!=camera_id
                or camera_id in identities.values() and identities.get(role)!=camera_id):
            raise ValueError("camera identity changed")
        identities[role]=camera_id
        current_ids.add(camera_id);current_roles.add(role)
        seen_frames.add((camera_id,frame))
        state=row.get("result_state")
        valid=row.get("frame_valid")
        quality=row.get("quality")
        features=row.get("features")
        if (type(valid) is not bool or not _fraction(quality) or type(features) is not dict
                or type(state) is not str or state not in ("valid","camera_error")
                or (state=="valid" and (not valid or not _fraction(features.get("brightness")) or row.get("error")))
                or (state=="camera_error" and valid)):
            raise ValueError("invalid observation state or quality")
        # Forward exactly the known fields, not arbitrary supplied data. Errors
        # are retained as unavailable, never as a made-up intensity measurement.
        normalized={"session_id":session_id,"measurement_id":measurement_id,"frame_id":frame,
                    "camera_device_id":camera_id,"camera_role":role,"result_state":state,
                    "frame_valid":valid,"quality":quality,
                    "features":{"brightness":features["brightness"]} if state=="valid" else {}}
        if state=="camera_error":
            normalized["error"]="camera_error"
        rows.append(normalized)
    return rows


def replay_fixture(patch: FixturePatch, profile: TestProfile, session_id: str,
                   pairs, *, allow_movement: bool=False) -> FixtureReplayResult:
    """Replay at most four original ordered probes from supplied offline evidence.

    A PASS/FAIL/WARN describes only the collected synthetic response; no real
    fixture, camera identity, physical connection or safe output is verified.
    """
    if type(patch) is not FixturePatch or type(profile) is not TestProfile or not _identifier(session_id):
        raise ValueError("typed patch, test profile and explicit session required")
    if type(allow_movement) is not bool or type(pairs) not in (list,tuple) or len(pairs)>4:
        raise ValueError("at most four supplied probe pairs and virtual movement flag required")
    if patch.profile not in PROFILES:
        raise ValueError("unknown fixture profile")
    required=set(profile.cameras.required_roles)
    if not required or not required<=_ROLES or type(profile.cameras.allow_degraded) is not bool:
        raise ValueError("invalid required camera roles")
    decisions=[];used=[];errors=[]
    def finish(status):
        return FixtureReplayResult(patch.stable_instance_id,status,tuple(decisions),tuple(used),
                                   tuple(errors),len(used),max(0,len(used)-1))
    if not patch.enabled or patch.profile=="hz200_2" or patch.profile in profile.fixtures.exclude_profiles:
        if pairs:
            raise ValueError("excluded fixture cannot have probe pairs")
        return finish(FixtureResultStatus.SKIPPED)
    steps=build_fixture_sanity_steps(patch,safe_dimmer_percent=profile.safety.safe_dimmer_percent,
                                     allow_movement=allow_movement,tests=profile.tests)
    seen_frames=set();identities={}
    for index,pair in enumerate(pairs):
        step=select_next_probe(steps,used,allow_movement=allow_movement)
        if (step is None or type(pair) is not dict or set(pair)!={"step_id","before","after"}
                or pair["step_id"]!=step.step_id):
            raise ValueError("pair does not match the next original probe")
        before=_observations(pair["before"],session_id,f"{step.step_id}:reference",seen_frames,identities)
        after=_observations(pair["after"],session_id,f"{step.step_id}:sample",seen_frames,identities)
        decision=fuse_fixture_observations(before,after)
        decisions.append(decision);used.append(step.step_id);errors.extend(decision.errors)
        usable={e.camera_role for e in decision.evidence if e.quality>0 and not e.errors}
        degraded=not required<=usable or bool(decision.errors)
        if degraded:
            errors.append("REQUIRED_CAMERA_EVIDENCE_INCOMPLETE")
        if decision.outcome is VisionOutcome.UNRESOLVED:
            continue
        if degraded and not profile.cameras.allow_degraded:
            continue
        if index+1!=len(pairs):
            raise ValueError("extra pairs after terminal synthetic result")
        if decision.outcome is VisionOutcome.CONTRADICTED:
            return finish(FixtureResultStatus.FAIL)
        return finish(FixtureResultStatus.WARN if degraded else FixtureResultStatus.PASS)
    return finish(FixtureResultStatus.INCONCLUSIVE)
