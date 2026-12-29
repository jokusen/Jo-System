"""Fail-closed passive bridge from three cameras to Fixture Research/Knowledge.

The CalCam is the only research camera.  KiCam observations are retained in
the executor's fused evidence and audit, but are never converted into Vision
Observations and therefore cannot manufacture a fixture response.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Mapping
from datetime import datetime, timezone
import hashlib
import json
import math
import numbers
import time

from .autonomous_learning_planner import PlannedProbe, PlannerPolicy, plan_learning
from .camera_observation import FusedEvidence, ResultState
from .fixture_knowledge import (Capability, ChannelRange, FixtureIdentity, FixtureKnowledgeStore)
from .fixture_research_integration import (
    Acceptance, ResearchProvenance, ResearchSample, ResultStatus,
    candidate_to_knowledge_evidence, evaluate_research,
    is_validated_report_result,
)


def _candidate_matches_probe(step, value) -> bool:
    if step.capability is not Capability.DIMMER or int(step.value) != 0:
        return True
    if not isinstance(value, (tuple, list)):
        return False
    return any(isinstance(item, Mapping)
               and item.get("kind") == "emitter_on_off"
               and item.get("value") == "off"
               for item in value)


class CalCamResearchSampleProvider:
    """Truthful locked samples from the already-open primary CalCam stream."""
    def __init__(self, camera_provider, *, timeout: float = 3.0):
        self.cameras = camera_provider
        self.timeout = timeout
        self._fingerprint = None
        self._generation = None
        self._locked_stream = None

    @staticmethod
    def _value(status, *names):
        return next((status[name] for name in names if status.get(name) is not None), None)

    @staticmethod
    def _flag_is(value, expected):
        """Accept JSON booleans and firmware's bounded numeric 0/1 flags."""
        return (isinstance(value, (bool, numbers.Integral))
                and int(value) in (0, 1)
                and bool(value) is expected)

    def _metadata(self, status, generation):
        # Reject malformed firmware readings as unavailable evidence, not an
        # exception that can interrupt an autonomous learning session.
        if not isinstance(status, Mapping):
            return None
        required_false = ("aec", "agc", "awb", "awb_gain")
        exposure = self._value(status, "exposure", "aec_value")
        gain = self._value(status, "gain", "agc_gain")
        mode = self._value(status, "mode")
        width, height = status.get("width"), status.get("height")

        def numeric(value):
            if not isinstance(value, numbers.Real) or isinstance(value, bool):
                return False
            try:
                reading = float(value)
            except (ValueError, TypeError, OverflowError):
                return False
            return math.isfinite(reading) and reading >= 0

        valid = (self._flag_is(status.get("camera_ready"), True)
                 and self._flag_is(status.get("fresh_lock_required"), False)
                 and all(self._flag_is(status.get(key), False) for key in required_false)
                 and numeric(exposure) and numeric(gain)
                 and isinstance(mode, str) and bool(mode.strip())
                 and all(isinstance(value, numbers.Integral)
                         and not isinstance(value, bool) and 2 <= value <= 4096
                         for value in (width, height)))
        if not valid:
            return None
        identity = self.cameras._calcam_identity()
        if not isinstance(identity, str) or not identity.strip():
            return None
        controls = {key: status.get(key) for key in (
            "sensor", "mode", "width", "height", "aec", "agc", "awb", "awb_gain",
            "exposure", "aec_value", "gain", "agc_gain", "fresh_lock_required",
            "camera_ready")}
        controls.update(camera_id=identity, lock_generation=generation)
        fingerprint = hashlib.sha256(json.dumps(
            controls, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
        mode = f"{status['mode']}:{status['width']}x{status['height']}"
        try:
            return CameraMetadata(exposure, gain, None, mode, True, fingerprint)
        except (ValueError, TypeError, OverflowError):
            return None

    @staticmethod
    def _fresh_frame_id(frame_id, after_frame_id):
        """Reject stale/replayed IDs even if a stream erroneously returns ok."""
        return (isinstance(frame_id, numbers.Integral)
                and not isinstance(frame_id, bool)
                and frame_id > after_frame_id)

    def __call__(self, phase, probe, session):
        stream = self.cameras.calcam if self.cameras is not None else None
        if phase == "reference":
            # A failed new reference must never leave the previous generation
            # available for subsequent samples.
            self._fingerprint = self._generation = None
        if stream is None or (self._locked_stream is not None and stream is not self._locked_stream):
            self._fingerprint = self._generation = None
            return None
        locked_identity = self.cameras._calcam_identity()
        if phase == "reference":
            # Own cleanup only for the stream on which a lock was attempted.
            # Even a failed command may have changed the camera controls.
            self._locked_stream = stream
            stream.lock_measurement()
            # Establish the freshness boundary only after the device confirms
            # the lock.  A frame published while the HTTP lock operation was
            # in flight still belongs to the pre-confirmation camera state.
            locked_status = stream.device_status()
            generation = f"{session}:{probe.step.step_id}:{stream.frame_id}"
            metadata = self._metadata(locked_status, generation)
            if metadata is None:
                self._fingerprint = self._generation = None
                return None
            expected_fingerprint = metadata.control_fingerprint
        else:
            generation = self._generation
            locked_status = stream.device_status()
            metadata = self._metadata(locked_status, generation)
            if (metadata is None or self._generation is None
                    or metadata.control_fingerprint != self._fingerprint):
                self._fingerprint = self._generation = None
                return None
            expected_fingerprint = self._fingerprint
        deadline = time.monotonic() + self.timeout
        boundary = stream.frame_id
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            self._fingerprint = self._generation = None
            return None
        ok, _, transition_frame_id = stream.read_fresh(
            after_frame_id=boundary, timeout=remaining)
        if not ok or not self._fresh_frame_id(transition_frame_id, boundary):
            self._fingerprint = self._generation = None
            return None
        # The first frame after a camera-control or DMX transition can still
        # contain the previous sensor/fixture state. Discard it, then prove
        # that the measurement lock still matches before selecting a frame.
        transition_status = stream.device_status()
        transition_metadata = self._metadata(transition_status, generation)
        if (transition_metadata is None
                or transition_metadata.control_fingerprint != expected_fingerprint
                or self.cameras._calcam_identity() != locked_identity):
            self._fingerprint = self._generation = None
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            self._fingerprint = self._generation = None
            return None
        ok, bgr, frame_id = stream.read_fresh(
            after_frame_id=transition_frame_id, timeout=remaining)
        if (not ok or bgr is None
                or not self._fresh_frame_id(frame_id, transition_frame_id)):
            self._fingerprint = self._generation = None
            return None
        # The stream can recover or its controls can change during capture.
        # Bind only a frame bracketed by identical, truthful lock states.
        post_status = stream.device_status()
        post_metadata = self._metadata(post_status, generation)
        if (post_metadata is None
                or post_metadata.control_fingerprint != expected_fingerprint
                or self.cameras._calcam_identity() != locked_identity):
            self._fingerprint = self._generation = None
            return None
        # A nominally valid control status cannot authenticate an image with
        # different geometry or a non-8-bit BGR format. Do not publish a new
        # reference (or retain an old one) on malformed/stale frames.
        expected_shape = (post_status["height"], post_status["width"], 3)
        if (getattr(bgr, "shape", None) != expected_shape
                or getattr(getattr(bgr, "dtype", None), "name", None) != "uint8"):
            self._fingerprint = self._generation = None
            return None
        source_id = (f"{session}:{probe.step.step_id}:{phase}:"
                     f"{locked_identity}:{frame_id}")
        try:
            result = FrameSample(
                bgr[..., ::-1].copy(), source_id,
                datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                locked_identity, generation, post_metadata)
        except (ObservationError, TypeError, ValueError):
            self._fingerprint = self._generation = None
            return None
        if phase == "reference":
            self._fingerprint, self._generation = expected_fingerprint, generation
        return result

    def restore_auto(self):
        stream, self._locked_stream = self._locked_stream, None
        self._fingerprint = self._generation = None
        if stream is not None:
            stream.enable_auto()
from .vision_observations import (
    CameraMetadata, FrameSample, ObservationError, Observation, ObservationKind,
    ObservationStatus, compare_frame, prepare_reference,
)


class PassiveLearningResearchBridge:
    """Own one honest CalCam before/after contract and candidate-only sink.

    ``sample_provider`` returns a :class:`FrameSample` containing real CalCam
    metadata, or ``None`` when the hardware API cannot truthfully provide all
    required fields.  Missing metadata is reported as REFERENCE_REQUIRED; this
    class never substitutes defaults.
    """

    def __init__(self, identity: FixtureIdentity, camera_provider,
                 sample_provider: Callable[[str, PlannedProbe, str], FrameSample | None],
                 knowledge_path: str | Path, *, profile_fingerprint: str,
                 run_id: str, policy: PlannerPolicy = PlannerPolicy()):
        self.identity = identity
        self.camera_provider = camera_provider
        self.sample_provider = sample_provider
        self.profile_fingerprint = str(profile_fingerprint)
        self.run_id = str(run_id)
        self.policy = policy
        self.reference = None
        self.reference_error: str | None = None
        self.last_report = self.last_result = None
        self.last_semantic_keys: tuple[str, ...] = ()
        self.current_session_id: str | None = None
        self.current_probe: PlannedProbe | None = None
        self.pending_sample: FrameSample | None = None
        self._expected_sources: tuple[str, ...] = ()
        self.persisted = False
        self.store = FixtureKnowledgeStore(knowledge_path)
        if self.store.path.exists():
            self.store.load()  # corrupt data is an error, never an empty-store fallback
        self.knowledge = self.store.create(
            identity, profile_fingerprint=self.profile_fingerprint,
            algorithm_fingerprint="jolight.fixture-research-integration.p0/v1")

    def prepare_probe(self, probe: PlannedProbe, session_id: str) -> None:
        self.bind_probe(probe)
        self.current_session_id = session_id
        self.reference = None
        self.pending_sample = None
        self._expected_sources = ()
        self.reference_error = None
        sample = self.sample_provider("reference", probe, session_id)
        if sample is None:
            self.reference_error = "required_real_calcam_metadata_missing"
            return
        try:
            source_id = (f"{session_id}:{probe.step.step_id}:reference:"
                         f"{sample.camera_id}:{sample.source_id}")
            sample = FrameSample(sample.pixels, source_id, sample.captured_at,
                                 sample.camera_id, sample.generation_id, sample.metadata)
            self.reference = prepare_reference(sample, f"{session_id}:{probe.step.step_id}:reference")
            self._expected_sources = (sample.source_id,)
        except Exception as exc:
            self.reference_error = str(exc)

    def __call__(self, probe: PlannedProbe, session_id: str):
        return self.camera_provider.capture(measurement_id=probe.step.step_id,
                                            session_id=session_id)

    def research(self, probe: PlannedProbe, evidence: FusedEvidence):
        calcam_id = next((source for source in evidence.observation_ids
                          if source.endswith(":calcam")), None)
        if self.current_session_id is None:
            raise RuntimeError("probe reference was not prepared")
        sample, self.pending_sample = self.pending_sample, None
        if self.reference is not None and sample is not None:
            observations = compare_frame(self.reference, sample)
            provenance = ResearchProvenance(
                self.current_session_id, self.profile_fingerprint, self.reference.reference_id,
                self.reference.generation_id, self.reference.camera_id)
        else:
            # A truthful invalid-reference observation lets the authoritative
            # evaluator produce REFERENCE_REQUIRED without fabricated exposure,
            # gain, white balance, generation, or camera identity.
            camera_id = (sample.camera_id if sample else
                         (self.reference.camera_id if self.reference else "calcam-unavailable"))
            generation = (sample.generation_id if sample else
                          (self.reference.generation_id if self.reference else "generation-unavailable"))
            reference_id = (self.reference.reference_id if self.reference else
                            f"{self.run_id}:{probe.step.step_id}:reference-unavailable")
            source = calcam_id or f"{probe.step.step_id}:calcam"
            observed_at = sample.captured_at if sample else "1970-01-01T00:00:00Z"
            observations = (Observation(
                ObservationKind.BRIGHTNESS, ObservationStatus.INVALID_REFERENCE, 0,
                None, {}, (self.reference_error or "reference_required",), (source,),
                camera_id, reference_id, generation, observed_at,
                CameraMetadata(None, None, None, "unavailable").to_dict()),)
            provenance = ResearchProvenance(self.current_session_id, self.profile_fingerprint,
                                             reference_id, generation, camera_id)
        report = evaluate_research(
            self.identity, provenance, (probe.step,),
            (ResearchSample(f"{self.current_session_id}:{probe.step.step_id}:1", probe.step.step_id,
                            1, Acceptance.ACCEPTED, tuple(observations)),))
        result = report.results[0]
        self.last_report, self.last_result = report, result
        primary_ok = (calcam_id is not None and "calcam" not in evidence.camera_errors
                      and self.reference is not None and sample is not None)
        candidate = ({"research_value": result.to_dict()["value"]}
                     if (primary_ok and result.status in {ResultStatus.CANDIDATE,
                                                          ResultStatus.SUSPECTED}
                         and _candidate_matches_probe(probe.step, result.value)) else {})
        return {"status": result.status.value, "candidate": candidate,
                "report": report, "report_result": result,
                "research_source_ids": list(result.source_ids),
                "reference_status": "valid" if self.reference else "required",
                "primary_research_camera": "calcam",
                "primary_research_state": "valid" if primary_ok else "reference_required",
                "corroboration_state": evidence.state.value,
                "corroboration_degraded": bool(evidence.camera_errors)}

    def capture_probe_sample(self, probe: PlannedProbe, session_id: str) -> None:
        if session_id != self.current_session_id:
            raise RuntimeError("sample session does not match reference session")
        sample = self.sample_provider("sample", probe, session_id)
        if sample is not None:
            source_id = (f"{session_id}:{probe.step.step_id}:sample:"
                         f"{sample.camera_id}:{sample.source_id}")
            sample = FrameSample(sample.pixels, source_id, sample.captured_at,
                                 sample.camera_id, sample.generation_id, sample.metadata)
            self._expected_sources = self._expected_sources[:1] + (source_id,)
        self.pending_sample = sample

    def expected_research_sources(self, probe: PlannedProbe,
                                  session_id: str) -> tuple[str, ...]:
        if probe != self.current_probe or session_id != self.current_session_id:
            return ()
        return self._expected_sources

    def persist_candidate(self, candidate) -> None:
        report, result = self.last_report, self.last_result
        if not (report and result and is_validated_report_result(report, result)
                and result.status in {ResultStatus.CANDIDATE, ResultStatus.SUSPECTED}
                and (candidate == result.value
                     or candidate.get("research_value") == result.to_dict()["value"])):
            return
        evidence = candidate_to_knowledge_evidence(report, result)
        step = next(item for item in report.steps if item.step_id == result.step_id)
        keys = self.last_semantic_keys or (
            f"{step.capability.value}:ch{step.channel:03d}",)
        location = self._stable_location(step)
        for semantic_key in keys:
            self.knowledge.record_observation(
                semantic_key, step.capability, evidence, location=location)
        self.store.save()
        self.persisted = True

    def bind_probe(self, probe: PlannedProbe) -> None:
        self.current_probe = probe
        self.last_semantic_keys = (probe.semantic_keys or
            (f"{probe.step.capability.value}:ch{probe.step.channel:03d}",))

    def reference_ready(self, probe: PlannedProbe, session_id: str) -> bool:
        return (self.current_probe == probe and self.current_session_id == session_id
                and self.reference is not None and self.reference_error is None)

    def _stable_location(self, step) -> ChannelRange:
        """Use stable profile hint ranges; the tested point lives in Evidence coverage."""
        from .fixture_research import research_hints
        hint = next((item for item in research_hints(
            self.identity.profile_id or "", self.identity.channel_count)
            if item.number == step.channel), None)
        safe = [item for item in (hint.ranges if hint else ()) if not item.command
                and item.start <= step.value <= item.end]
        return ChannelRange(step.channel, safe[0].start, safe[0].end) if safe else ChannelRange(step.channel)

    def replan(self, research_steps):
        """Replan from the just-saved/current knowledge without mutating a planner."""
        return plan_learning(self.identity, self.store.get(self.identity), research_steps,
                             self.policy)
