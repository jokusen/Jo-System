"""Offline port of JoLight's original fixture sanity and retry evaluation.

The pure replay remains independent. The original fixture runner additionally
accepts caller-injected synthetic camera and NullOutput test adapters; this public
runtime never configures a physical sender or a camera.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any,Callable,Mapping
import math

from .active_verification import select_next_probe, _MOVEMENT
from .fixture_knowledge import Capability
from .fixture_research_integration import ResearchStep, semantic_steps
from .fixtures import FixturePatch, PROFILES
from .learning_metadata import learning_fixture_identity
from .test_models import FixtureResultStatus, TestProfile, TestAuthorizationScope
from .autonomous_learning_factory import build_autonomous_learning_executor
from .research_output import EngineResearchProbeOutput
from .outputs import NullOutput
from .vision_fusion import VisionDecision, VisionOutcome, fuse_fixture_observations, _quality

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
        for key in ("health_state","source_type"):
            if _identifier(row.get(key)):
                normalized[key]=row[key]
        if type(row.get("recovered")) is bool:
            normalized["recovered"]=row["recovered"]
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


@dataclass(frozen=True, slots=True)
class FixtureCheckResult:
    fixture_id: str
    status: FixtureResultStatus
    patch_status: str
    confidence: float | None
    observations: tuple[Mapping[str, Any], ...]
    errors: tuple[str, ...]
    evidence: tuple[Mapping[str, Any], ...] = ()
    contributor_ids: tuple[str, ...] = ()
    contributor_roles: tuple[str, ...] = ()
    probe_count: int = 0
    retry_count: int = 0
    simulation_output: bool = True
    hardware_verified: bool = False



def _observation_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        result = to_dict()
        if not isinstance(result,Mapping):
            return {}
        row=dict(result)
        # CameraObservation carries the content hash as its immutable frame
        # identity. Failed captures have only their explicitly bound error ID.
        if "frame_id" not in row:
            row["frame_id"]=(row.get("content_hash") if row.get("frame_valid") is True
                             else row.get("observation_id"))
        if "quality" not in row:
            row["quality"]=_quality(row)
        return row
    return {}


def _state_text(observation: Mapping[str, Any]) -> str:
    value = observation.get("result_state", "")
    return str(getattr(value, "value", value)).lower()


def _brightness(observation: Mapping[str, Any]) -> float | None:
    features = observation.get("features") or {}
    if not isinstance(features, Mapping):
        return None
    value = features.get("brightness")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class FixtureTestRunner:
    def __init__(self, engine, cameras, *, executor_factory=build_autonomous_learning_executor,
                 authorization_check: Callable[[TestAuthorizationScope], bool] | None = None):
        self.engine = engine
        self.cameras = cameras
        self.executor_factory = executor_factory
        self.authorization_check = authorization_check

    def _authorized(self, authorization: TestAuthorizationScope,
                    session_check: Callable[[TestAuthorizationScope],bool] | None = None) -> bool:
        if session_check is not None and not session_check(authorization):
            return False
        if self.authorization_check is not None and not self.authorization_check(authorization):
            return False
        state = getattr(self.engine, "state", None)
        return not bool(getattr(state, "blackout", False))

    def run_fixture(self, patch, profile: TestProfile,
                    authorization: TestAuthorizationScope, *,
                    session_check: Callable[[TestAuthorizationScope],bool] | None = None) -> FixtureCheckResult:
        fixture_id = patch.stable_instance_id
        if type(self.engine.sender) is not NullOutput:
            raise PermissionError("Public lab runtime requires NullOutput")
        if not patch.enabled or patch.profile in profile.fixtures.exclude_profiles or patch.profile == "hz200_2":
            return FixtureCheckResult(fixture_id, FixtureResultStatus.SKIPPED,
                                      "excluded", None, (), ("HZ200_AUTOMATION_EXCLUDED",))
        steps = build_fixture_sanity_steps(
            patch, safe_dimmer_percent=profile.safety.safe_dimmer_percent,
            allow_movement=authorization.allow_pan_tilt, tests=profile.tests)
        if not steps:
            return FixtureCheckResult(fixture_id, FixtureResultStatus.FAIL,
                                      "unsupported", 0.0, (), ("NO_SAFE_SANITY_STEP",))
        adapter = None
        collected: list[dict[str, Any]] = []
        errors: list[str] = []
        used: set[str] = set()
        decision = None
        seen_frames=set(); identities={}
        required=set(profile.cameras.required_roles)
        accepted_degraded=False
        failed=False
        probe_count = 0
        step = select_next_probe(steps, used, allow_movement=authorization.allow_pan_tilt)
        if step is None:
            return FixtureCheckResult(fixture_id, FixtureResultStatus.INCONCLUSIVE,
                                      "unsupported", 0.0, (), ("NO_SAFE_SANITY_STEP",))
        try:
            if not self._authorized(authorization,session_check):
                raise PermissionError("fixture verification authorization is not active")
            if authorization.allow_real_output:
                if fixture_id not in authorization.fixture_ids:
                    raise PermissionError("fixture outside authorized session scope")
                adapter = EngineResearchProbeOutput(
                    self.engine, patch,
                    mechanical_clearance_confirmed=authorization.allow_pan_tilt,
                )
            while step is not None and probe_count < 4:
                if probe_count and not self._authorized(authorization,session_check):
                    raise PermissionError("active verification authorization was revoked")
                # A retry must never use the preceding live probe as its
                # reference.  safe_dark() includes the output adapter's normal
                # settling boundary, so complete it before asking cameras for
                # the reference frame.
                if adapter is not None:
                    adapter.safe_dark({})
                before = _observations(tuple(_observation_dict(item) for item in self.cameras.capture(
                    measurement_id=f"{step.step_id}:reference", session_id=authorization.session_id)),
                    authorization.session_id,f"{step.step_id}:reference",seen_frames,identities)
                collected.extend(before)
                if not self._authorized(authorization,session_check):
                    raise PermissionError("verification authorization revoked before probe")
                if adapter is not None:
                    probe = {step.channel: step.value}
                    dimmer = next((item for item in steps
                                   if item.capability is Capability.DIMMER and item.value > 0), None)
                    if dimmer is not None:
                        probe[dimmer.channel] = dimmer.value
                    adapter.apply_probe(probe)
                after = _observations(tuple(_observation_dict(item) for item in self.cameras.capture(
                    measurement_id=f"{step.step_id}:sample", session_id=authorization.session_id)),
                    authorization.session_id,f"{step.step_id}:sample",seen_frames,identities)
                collected.extend(after)
                if not self._authorized(authorization,session_check):
                    raise PermissionError("verification authorization revoked before result")
                probe_count += 1
                used.add(step.step_id)
                decision = fuse_fixture_observations(before, after)
                errors.extend(error for error in decision.errors if error not in errors)
                usable={e.camera_role for e in decision.evidence if e.quality>0 and not e.errors}
                accepted_degraded=not required<=usable or bool(decision.errors)
                if accepted_degraded and "REQUIRED_CAMERA_EVIDENCE_INCOMPLETE" not in errors:
                    errors.append("REQUIRED_CAMERA_EVIDENCE_INCOMPLETE")
                if decision.outcome is not VisionOutcome.UNRESOLVED and (not accepted_degraded or profile.cameras.allow_degraded):
                    break
                step = select_next_probe(steps, used, allow_movement=authorization.allow_pan_tilt)
        except Exception as exc:
            errors.append(str(exc))
            if adapter is not None:
                try:
                    adapter.safe_dark({})
                except Exception as dark_exc:
                    errors.append(f"safe_dark:{dark_exc}")
            failed=True
        finally:
            if adapter is not None:
                try:
                    adapter.release()
                except Exception as exc:
                    errors.append(f"release:{exc}")
                    failed=True

        if failed:
            return FixtureCheckResult(fixture_id, FixtureResultStatus.ISOLATED,
                                      "not_verified", 0.0, tuple(collected), tuple(errors),
                                      probe_count=probe_count,retry_count=max(0,probe_count-1))
        assert decision is not None
        common = dict(
            confidence=decision.confidence, observations=tuple(collected), errors=tuple(errors),
            evidence=tuple(asdict(item) for item in decision.evidence),
            contributor_ids=decision.contributor_ids,
            contributor_roles=decision.contributor_roles,
            probe_count=probe_count, retry_count=max(0, probe_count - 1),
        )
        if any(error.startswith("release:") for error in errors):
            return FixtureCheckResult(fixture_id,FixtureResultStatus.ISOLATED,"not_verified",**common)
        if accepted_degraded and not profile.cameras.allow_degraded:
            return FixtureCheckResult(fixture_id, FixtureResultStatus.INCONCLUSIVE, "inconclusive", **common)
        if decision.outcome is VisionOutcome.SUPPORTED:
            status = FixtureResultStatus.WARN if accepted_degraded else FixtureResultStatus.PASS
            return FixtureCheckResult(fixture_id, status,
                                      "simulated_degraded" if accepted_degraded else "simulated", **common)
        if decision.outcome is VisionOutcome.CONTRADICTED:
            return FixtureCheckResult(fixture_id, FixtureResultStatus.FAIL,
                                      "suspect", **common)
        return FixtureCheckResult(fixture_id, FixtureResultStatus.INCONCLUSIVE,
                                  "inconclusive", **common)
