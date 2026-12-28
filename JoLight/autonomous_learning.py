"""Safety envelope for an Autonomous Learning v1 probe loop.

The established planner and research evaluator remain authoritative.  This
module sequences their probes, captures transport-neutral camera evidence and
writes an audit record before allowing another probe.  Real output is disabled
until a local operator grants authority for the complete prepared session.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Callable, Mapping, Protocol
import uuid

from .autonomous_learning_planner import LearningPlan, PlannedProbe, _unsafe
from .camera_observation import (CameraObservation, FusedEvidence, ResultState,
                                 fuse_observations)
from .fixture_knowledge import Capability
from .fixture_research_integration import (ResearchReport, ResearchResult, ResultStatus,
                                           is_validated_report_result)
from .outputs import NullOutput
from .research_hints import research_baseline, research_hints


class ProbeOutput(Protocol):
    def apply_probe(self, state: Mapping[int, int]) -> None: ...
    def safe_dark(self, state: Mapping[int, int]) -> None: ...


class _RetryPaused(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ProbeAudit:
    session_id: str
    probe_id: str
    fixture: Mapping[str, Any]
    profile: str | None
    dmx_state_before: Mapping[int, int]
    dmx_test_state: Mapping[int, int]
    dmx_safe_state_after: Mapping[int, int]
    planner_reason: str
    camera_observations: tuple[Mapping[str, Any], ...]
    evidence: Mapping[str, Any]
    research_result: Mapping[str, Any]
    knowledge_candidate: Mapping[str, Any]
    confidence: int
    started_at: str
    finished_at: str
    software_provenance: str
    candidate_only: bool = True
    simulation_output: bool = True
    # An injected observation or adapter cannot attest that a real camera ran.
    real_camera_observation: bool = False
    primary_research_camera: str = "calcam"
    primary_research_state: str = "unknown"
    corroboration_state: str = "unknown"
    corroboration_degraded: bool = False
    measurement_lock_state: str = "unknown"
    replanned_after_probe: bool = False
    next_probe_after_replan: str | None = None
    dmx_reference_state: Mapping[int, int] | None = None
    visibility_retry: Mapping[str, Any] | None = None


class AutonomousLearningExecutor:
    """One finite plan, with an irreversible blackout latch.

    ``NullOutput`` dry runs need no physical authority.  Any other output needs
    an explicit call to :meth:`authorize_real_output`; camera activity never
    grants that authority.  Persist failure terminates the run before a next
    probe can be selected.
    """
    def __init__(self, plan: LearningPlan, output: Any, observation_provider: Callable | None,
                 research: Callable[[PlannedProbe, FusedEvidence], Mapping[str, Any]],
                 candidate_sink: Callable[[Mapping[str, Any]], None], audit_path: str | Path,
                 *, software_provenance: str = "unknown", replan_provider=None,
                 max_total_probes: int | None = None, cleanup: Callable[[], None] | None = None,
                 dependency_overrides: Mapping[int, int] | None = None):
        self._output_lock = threading.RLock()
        # This lock is the publication/cancellation linearization point.  It is
        # deliberately separate from the probe transaction lock so emergency
        # darkening never waits for camera or research work.
        self._publication_lock = threading.RLock()
        self._transaction_lock = threading.Lock()
        self._output: Any = output
        self._active_output: Any | None = None
        self._authorized_output: Any | None = None
        self._authorized_scope: tuple | None = None
        self._authorized_steps: frozenset[str] = frozenset()
        self.plan = plan
        self.observation_provider, self.research = observation_provider, research
        self.candidate_sink, self.audit_path = candidate_sink, Path(audit_path)
        self.software_provenance = software_provenance
        self.replan_provider = replan_provider
        if max_total_probes is not None and (type(max_total_probes) is not int
                                               or not 0 <= max_total_probes <= 1024):
            raise ValueError("max_total_probes must be an integer between 0 and 1024")
        self.max_total_probes = max(1, len(plan.probes)) if max_total_probes is None else max_total_probes
        self.cleanup = cleanup
        self.dependency_overrides = {
            int(channel): max(0, min(255, int(value)))
            for channel, value in dict(dependency_overrides or {}).items()
        }
        self.executed_probe_ids: set[str] = set()
        self.session_id = str(uuid.uuid4()); self.index = 0
        self.state = "prepared"; self.real_output_authorized = False
        self.mechanical_clearance_confirmed = False
        self.blackout_latched = False; self.abort_latched = False
        # Requests stop new physical work immediately, even when the durable
        # candidate commit currently owns the publication boundary.
        self._blackout_requested = threading.Event()
        self._abort_requested = threading.Event()
        self._pause_requested = threading.Event()
        self.audits: list[ProbeAudit] = []

    @property
    def output(self) -> Any:
        with self._output_lock:
            return self._output

    @output.setter
    def output(self, output: Any) -> None:
        with self._output_lock:
            if self._active_output is not None:
                raise RuntimeError("output adapter cannot be replaced during an active probe")
            self._output = output
            self._authorized_output = None
            self._authorized_scope = None
            self._authorized_steps = frozenset()
            if hasattr(self, "real_output_authorized"):
                self.real_output_authorized = False

    @property
    def dry_run(self) -> bool: return type(self.output) is NullOutput
    @property
    def next_probe(self) -> PlannedProbe | None:
        return self.plan.probes[self.index] if (self.index < len(self.plan.probes)
                                                and len(self.executed_probe_ids) < self.max_total_probes) else None

    @property
    def observations_available(self) -> bool:
        return callable(self.observation_provider)

    @property
    def requires_mechanical_clearance(self) -> bool:
        return any(self._probe_requires_mechanical_clearance(probe)
                   for probe in self.plan.probes)

    def authorize_real_output(self, *, local_operator_confirmed: bool,
                              mechanical_clearance_confirmed: bool = False) -> None:
        if local_operator_confirmed is not True:
            raise PermissionError("local operator approval required")
        if type(mechanical_clearance_confirmed) is not bool:
            raise PermissionError("mechanical clearance confirmation must be explicit")
        with self._output_lock:
            if self.blackout_latched: raise RuntimeError("blackout requires a new session")
            if self.state not in {"prepared", "paused"} or self.abort_latched:
                raise RuntimeError("only a prepared or paused session can be authorized")
            output = self._validated_output()
            if (type(output) is not NullOutput and self.requires_mechanical_clearance
                    and not mechanical_clearance_confirmed):
                raise PermissionError(
                    "confirmed mechanical clearance required for Pan/Tilt probes")
            self.real_output_authorized = True
            self.mechanical_clearance_confirmed = bool(mechanical_clearance_confirmed)
            self._authorized_output = output
            self._authorized_scope = self._scope()
            self._authorized_steps = frozenset(self._step_key(item) for item in self.plan.probes)

    @staticmethod
    def _step_key(probe: PlannedProbe) -> str:
        return json.dumps(probe.step.to_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False)

    def _scope(self) -> tuple:
        return (self.plan.to_json(), self.max_total_probes,
                tuple(sorted(self.dependency_overrides.items())))

    def _revoke_authority(self) -> None:
        self.real_output_authorized = False
        self._authorized_output = None
        self._authorized_scope = None
        self._authorized_steps = frozenset()

    def start(self) -> None:
        with self._output_lock:
            if self.blackout_latched: raise RuntimeError("blackout requires a new session")
            if not self.observations_available:
                raise RuntimeError("camera observation provider is not configured")
            output = self._validated_output()
            self._require_output_authority(output)
            if self.state not in {"prepared", "paused"}:
                raise RuntimeError("session cannot start")
            if self.state == "paused" and self._transaction_lock.locked():
                raise RuntimeError("cannot resume while a probe transaction is in progress")
            self._pause_requested.clear()
            self.state = "running"

    def pause(self) -> None:
        self._pause_requested.set()
        with self._output_lock:
            if self.state == "running":
                self.state = "paused"

    def resume(self) -> None:
        if self.state != "paused": raise RuntimeError("only paused sessions can resume")
        self.start()

    def abort(self) -> None:
        error = None
        self._abort_requested.set()
        # Emergency darkening must never wait for candidate-store I/O.  The
        # publication lock below orders only the durable knowledge commit and
        # the terminal cancellation latch.
        with self._output_lock:
            try: self._safe_dark({}, self._active_output)
            except Exception as exc: error = exc
        with self._publication_lock:
            self.abort_latched = True
            self.real_output_authorized = False
            self.state = "error" if error is not None else "aborted"
        try: self._cleanup()
        finally:
            if error is not None: raise error

    def blackout(self) -> None:
        error = None
        self._blackout_requested.set()
        # Physical BLACKOUT has priority over slow knowledge-store work.  It
        # runs before waiting to linearize the terminal latch with publication.
        with self._output_lock:
            try: self._safe_dark({}, self._active_output)
            except Exception as exc: error = exc
        with self._publication_lock:
            self.blackout_latched = True
            self.real_output_authorized = False
            self.state = "error" if error is not None else "blackout"
        try: self._cleanup()
        finally:
            if error is not None: raise error

    def _safe_dark(self, state: Mapping[int, int], output: Any | None = None) -> None:
        with self._output_lock:
            output = output if output is not None else self._validated_output()
            if type(output) is not NullOutput:
                output.safe_dark(state)

    def _validated_output(self) -> Any:
        output = self._output
        if type(output) is not NullOutput:
            if not callable(getattr(output, "apply_probe", None)):
                raise TypeError("real output adapter must implement apply_probe")
            if not callable(getattr(output, "safe_dark", None)):
                raise TypeError("real output adapter must implement safe_dark")
        return output

    def _require_output_authority(self, output: Any) -> None:
        if (type(output) is not NullOutput
                and (not self.real_output_authorized
                     or output is not self._authorized_output
                     or self._scope() != self._authorized_scope)):
            self._revoke_authority()
            raise PermissionError("REAL FIXTURE CONTROL is OFF or prepared scope changed")

    def _apply_probe(self, state: Mapping[int, int], output: Any, *,
                     require_running: bool = False) -> None:
        # Keep the final latch/authority checks and physical send in the same
        # critical section as BLACKOUT's latch-and-dark operation.  Thus either
        # BLACKOUT wins before this section (and no probe is sent), or its dark
        # frame is necessarily transmitted after an already-running send.
        with self._output_lock:
            self._require_not_blackout()
            if (require_running
                    and (self._pause_requested.is_set() or self.state != "running")):
                raise _RetryPaused("retry cancelled by pause")
            if output is not self._validated_output():
                raise RuntimeError("output adapter changed before probe transmission")
            self._require_output_authority(output)
            if (type(output) is not NullOutput
                    and self._probe_requires_mechanical_clearance(self.next_probe)
                    and not self.mechanical_clearance_confirmed):
                self.real_output_authorized = False
                self._authorized_output = None
                raise PermissionError(
                    "confirmed mechanical clearance required for Pan/Tilt probe")
            if type(output) is not NullOutput:
                output.apply_probe(state)
                self._active_output = output

    def _probe_requires_mechanical_clearance(self, probe: PlannedProbe | None) -> bool:
        if probe is None:
            return False
        if probe.step.capability in {Capability.PAN, Capability.PAN_FINE, Capability.TILT,
                                    Capability.TILT_FINE, Capability.MOVEMENT, Capability.MOVEMENT_SPEED}:
            return True
        # The caller's capability label cannot turn a known axis channel (or
        # its dependent axis helper) into a non-moving command.
        hints = {item.number: item for item in research_hints(
            self.plan.identity.profile_id or "", self.plan.identity.channel_count)}
        hint = hints.get(probe.step.channel)
        motion_kinds = {"pan", "pan_fine", "tilt", "tilt_fine", "movement_speed"}
        return bool(hint and (hint.kind in motion_kinds or any(
            channel in hints and hints[channel].kind in motion_kinds
            for channel, _ in hint.dependencies)))

    def run_next(self) -> ProbeAudit | None:
        if not self._transaction_lock.acquire(blocking=False):
            raise RuntimeError("another probe transaction is already in progress")
        try:
            return self._run_next_transaction()
        except Exception:
            # Early preparation failures occur before the transaction's
            # cleanup boundary. Do not retain authority for another probe.
            if self.state == "running" and not self.blackout_latched and not self.abort_latched:
                self._revoke_authority()
                self.state = "error"
                try:
                    self._cleanup()
                except Exception:
                    pass
            raise
        finally:
            self._transaction_lock.release()

    def _run_next_transaction(self) -> ProbeAudit | None:
        if self.state != "running": raise RuntimeError("session is not running")
        probe = self.next_probe
        if probe is None:
            self._revoke_authority()
            self.state = "finished"; self._cleanup(); return None
        # These failures occur before the transaction's cleanup scope.
        # Leave state running until run_next's exception boundary revokes
        # authority and releases caller-owned resources exactly once.
        if probe.step.capability is Capability.MOVEMENT_SPEED:
            raise ValueError("movement-speed probe requires a bounded timed motion procedure")
        unsafe = _unsafe(self.plan.identity, probe.step)
        if unsafe:
            raise ValueError("unsafe probe rejected: " + unsafe)
        output = self._validated_output()
        self._require_output_authority(output)
        before = self._fixture_state(output)
        test = self._probe_state(probe)
        reference = self._reference_probe_state(probe)
        safe = {}  # concrete output adapters preserve transmitted pan/tilt here
        started = _now()
        audit = None
        visibility_retry = None
        audit_persisted = False
        try:
            def run_attempt(attempt_reference, attempt_test, *, pause_guard=False):
                nonlocal safe
                # Dependent probes need a stable visible baseline before reference capture.
                if type(output) is not NullOutput and attempt_reference:
                    self._apply_probe(
                        attempt_reference, output, require_running=pause_guard)
                prepare = getattr(self.observation_provider, "prepare_probe", None)
                if callable(prepare):
                    prepare(probe, self.session_id)
                self._require_not_blackout()
                if type(output) is not NullOutput:
                    reference_ready = getattr(self.observation_provider, "reference_ready", None)
                    if not callable(reference_ready) or not reference_ready(probe, self.session_id):
                        raise RuntimeError("valid locked CalCam pre-probe reference required")
                self._apply_probe(
                    attempt_test, output, require_running=pause_guard)
                self._require_not_blackout()
                attempt_observations = tuple(self.observation_provider(probe, self.session_id))
                self._require_not_blackout()
                capture_sample = getattr(self.observation_provider, "capture_probe_sample", None)
                if callable(capture_sample):
                    capture_sample(probe, self.session_id)
                self._require_not_blackout()
                # No test frame may remain active while research or persistence runs.
                self._safe_dark(safe, output)
                with self._output_lock:
                    if self._active_output is output:
                        self._active_output = None
                safe = self._fixture_state(output)
                self._require_not_blackout()
                attempt_evidence = fuse_observations(list(attempt_observations))
                if attempt_evidence.session_id != self.session_id:
                    raise ValueError("camera evidence does not belong to executor session")
                if attempt_evidence.measurement_id != probe.step.step_id:
                    raise ValueError("camera evidence does not belong to probe measurement")
                self._require_not_blackout()
                attempt_result = dict(self.research(probe, attempt_evidence))
                self._require_not_blackout()
                return attempt_observations, attempt_evidence, attempt_result

            def prepare_result(attempt_evidence, attempt_raw_result):
                attempt_candidate = self._validated_candidate(
                    probe, attempt_evidence, attempt_raw_result)
                attempt_result = {
                    key: value for key, value in attempt_raw_result.items()
                    if key not in {"report", "report_result"}
                }
                attempt_result["candidate"] = attempt_candidate
                return attempt_candidate, attempt_result

            def build_audit(attempt_observations, attempt_evidence, attempt_result,
                            attempt_candidate, attempt_test, attempt_reference,
                            retry_metadata):
                return ProbeAudit(
                    self.session_id, probe.step.step_id,
                    self.plan.identity.to_dict(), self.plan.identity.profile_id,
                    before, attempt_test, safe, probe.reason,
                    tuple(item.to_dict() for item in attempt_observations),
                    attempt_evidence.to_dict(), attempt_result, attempt_candidate,
                    attempt_evidence.confidence, started, _now(),
                    self.software_provenance,
                    simulation_output=type(output) is NullOutput,
                    primary_research_camera="calcam",
                    primary_research_state=attempt_result.get(
                        "primary_research_state", "unknown"),
                    corroboration_state=attempt_result.get(
                        "corroboration_state", attempt_evidence.state.value),
                    corroboration_degraded=bool(attempt_result.get(
                        "corroboration_degraded", False)),
                    measurement_lock_state=attempt_result.get(
                        "reference_status", "unknown"),
                    replanned_after_probe=False, next_probe_after_replan=None,
                    dmx_reference_state=attempt_reference,
                    visibility_retry=retry_metadata,
                )

            def retry_stop_status():
                if self.blackout_latched or self._blackout_requested.is_set():
                    return "cancelled_blackout"
                if self.abort_latched or self._abort_requested.is_set():
                    return "cancelled_abort"
                if self._pause_requested.is_set() or self.state == "paused":
                    return "skipped_paused"
                return None

            def finalize_retry_status(status, error=None):
                nonlocal audit, visibility_retry
                metadata = dict(visibility_retry or {}, retry_status=status)
                if error is not None:
                    metadata["retry_error"] = f"{type(error).__name__}: {error}"
                visibility_retry = metadata
                audit = replace(
                    audit, visibility_retry=visibility_retry, finished_at=_now())
                self.audits[-1] = audit
                self._persist()

            observations, evidence, raw_result = run_attempt(reference, test)
            candidate, result = prepare_result(evidence, raw_result)
            if (type(output) is not NullOutput
                    and self.plan.identity.profile_id == "spotone_11"
                    and probe.step.capability in {Capability.PAN, Capability.TILT}
                    and raw_result.get("status") == ResultStatus.NO_RESPONSE.value
                    and test.get(8) == 128 and reference.get(8) == 128):
                retry_overrides = {8: 191}
                retry_test = self._probe_state(probe, retry_overrides)
                retry_reference = self._reference_probe_state(probe, retry_overrides)
                if retry_test.get(8) == 191 and retry_reference.get(8) == 191:
                    visibility_retry = {
                        "helper_channel": 8,
                        "helper_from": 128,
                        "helper_to": 191,
                        "initial_status": result.get("status"),
                        "retry_status": "pending",
                        "initial_dmx_reference_state": dict(reference),
                        "initial_dmx_test_state": dict(test),
                        "initial_camera_observations": tuple(
                            item.to_dict() for item in observations),
                        "initial_evidence": evidence.to_dict(),
                        "initial_research_result": dict(result),
                    }
                    # The completed 128 attempt is durable before any brighter
                    # retry can start. A retry failure can therefore never erase
                    # already-observed physical evidence.
                    audit = build_audit(
                        observations, evidence, result, candidate,
                        test, reference, visibility_retry)
                    self._require_not_blackout()
                    self.audits.append(audit)
                    self._require_not_blackout()
                    self._persist()
                    audit_persisted = True
                    stop_status = retry_stop_status()
                    if stop_status is not None:
                        finalize_retry_status(stop_status)
                        if stop_status.startswith("cancelled_"):
                            self._require_not_blackout()
                    else:
                        try:
                            retry_observations, retry_evidence, retry_raw_result = run_attempt(
                                retry_reference, retry_test, pause_guard=True)
                            retry_candidate, retry_result = prepare_result(
                                retry_evidence, retry_raw_result)
                            self._require_not_blackout()
                        except _RetryPaused:
                            try:
                                self._safe_dark(safe, output)
                                with self._output_lock:
                                    if self._active_output is output:
                                        self._active_output = None
                                safe = self._fixture_state(output)
                            except Exception as exc:
                                finalize_retry_status("error", exc)
                                raise
                            finalize_retry_status("skipped_paused")
                        except Exception as exc:
                            finalize_retry_status(
                                retry_stop_status() or "error", exc)
                            raise
                        else:
                            observations = retry_observations
                            evidence = retry_evidence
                            raw_result = retry_raw_result
                            candidate, result = retry_candidate, retry_result
                            visibility_retry = dict(
                                visibility_retry,
                                retry_status=result.get("status"),
                            )
                            test, reference = retry_test, retry_reference
            self._require_not_blackout()
            replanned = False
            next_after = None
            audit = build_audit(
                observations, evidence, result, candidate,
                test, reference, visibility_retry)
            self._require_not_blackout()
            if audit_persisted:
                self.audits[-1] = audit
            else:
                self.audits.append(audit)
            self._require_not_blackout()
            self._persist()
            # Simulation is audit-only.  For real probes the permanent audit is
            # committed first, so a knowledge fact can never exist without it.
            if candidate and type(output) is not NullOutput:
                # The durable candidate commit and cancellation latch share a
                # single linearization point: cancellation either wins before
                # this section, or the already-audited commit wins first.
                with self._publication_lock:
                    self._require_not_blackout()
                    self.candidate_sink(candidate)
                self._require_not_blackout()
                if callable(self.replan_provider):
                    approved_scope = self._authorized_scope
                    prior_scope_unchanged = approved_scope is not None and self._scope() == approved_scope
                    approved_identity = self.plan.identity
                    new_plan = self.replan_provider()
                    prior_scope_unchanged = (prior_scope_unchanged
                                             and self._authorized_scope == approved_scope
                                             and self._scope() == approved_scope)
                    if new_plan.identity != approved_identity:
                        raise ValueError("replanned fixture identity changed")
                    remaining = [item for item in new_plan.probes
                                 if item.step.step_id not in self.executed_probe_ids
                                 and item.step.step_id != probe.step.step_id]
                    # A dependent replan may reorder or remove pre-authorized
                    # points, but it does not grant authority for new points.
                    within_scope = prior_scope_unchanged and all(
                        self._step_key(item) in self._authorized_steps for item in remaining)
                    replanned_plan = replace(new_plan, probes=tuple(remaining))
                    self.plan = replanned_plan
                    self.index = 0; replanned = True
                    if type(output) is not NullOutput:
                        if not within_scope or (
                                any(self._probe_requires_mechanical_clearance(item)
                                    for item in remaining)
                                and not self.mechanical_clearance_confirmed):
                            self._revoke_authority()
                            self.state = "paused"
                        else:
                            # Carry the previously approved immutable budget
                            # and helpers forward, never resnapshot mutable
                            # fields that another callback could have changed.
                            self._authorized_scope = (replanned_plan.to_json(),
                                                      approved_scope[1], approved_scope[2])
                    next_after = remaining[0].step.step_id if remaining else None
                    audit = replace(audit, replanned_after_probe=True,
                                    next_probe_after_replan=next_after)
                    self.audits[-1] = audit
                    self._persist()
        except Exception:
            if not self.blackout_latched and not self.abort_latched:
                self.real_output_authorized = False
                self.state = "error"
            try:
                self._safe_dark(safe, output)
                with self._output_lock:
                    if self._active_output is output:
                        self._active_output = None
            except Exception:
                pass
            try:
                self._cleanup()
            except Exception:
                pass
            raise
        self._require_not_blackout()
        self.executed_probe_ids.add(probe.step.step_id)
        if not replanned: self.index += 1
        if self.next_probe is None and self.state == "running":
            self._revoke_authority()
            self.state = "finished"; self._cleanup()
        return audit

    def _fixture_state(self, output: Any) -> dict[int, int]:
        snapshot = getattr(output, "fixture_state", None)
        return dict(snapshot()) if callable(snapshot) else {}

    def _reference_probe_state(self, probe: PlannedProbe,
                               dependency_overrides: Mapping[int, int] | None = None) -> dict[int, int]:
        hint = next((item for item in research_hints(
            self.plan.identity.profile_id or "", self.plan.identity.channel_count)
            if item.number == probe.step.channel), None)
        if hint is None or not hint.dependencies:
            return {}
        state = self._probe_state(probe, dependency_overrides)
        baseline = research_baseline(
            self.plan.identity.profile_id or "", self.plan.identity.channel_count)
        if 1 <= probe.step.channel <= len(baseline):
            state[probe.step.channel] = baseline[probe.step.channel - 1]
        if self.plan.identity.profile_id == "spotone_11":
            separated_reference = None
            if probe.step.capability is Capability.TILT:
                separated_reference = {64: 192, 128: 0}.get(int(probe.step.value))
            elif (probe.step.capability is Capability.PAN
                  and int(probe.step.value) == 128):
                separated_reference = 0
            if separated_reference is not None:
                state[probe.step.channel] = separated_reference
        if state.get(probe.step.channel) == probe.step.value:
            # At a normal endpoint the static baseline may equal the requested
            # sample. Choose a distinct profile-safe reference or refuse to
            # perform a dependent comparison that cannot measure a change.
            for value in (0, 64, 128, 192, 255):
                if value != probe.step.value and not _unsafe(
                        self.plan.identity, replace(probe.step, value=value)):
                    state[probe.step.channel] = value
                    break
            else:
                raise ValueError("no distinct safe reference for probe")
        return state

    def _probe_state(self, probe: PlannedProbe,
                     dependency_overrides: Mapping[int, int] | None = None) -> dict[int, int]:
        state = {probe.step.channel: probe.step.value}
        hint = next((item for item in research_hints(
            self.plan.identity.profile_id or "", self.plan.identity.channel_count)
            if item.number == probe.step.channel), None)
        if hint is None:
            return state
        overrides = dict(self.dependency_overrides)
        overrides.update({
            int(channel): max(0, min(255, int(value)))
            for channel, value in dict(dependency_overrides or {}).items()
        })
        hints = {item.number: item for item in research_hints(
            self.plan.identity.profile_id or "", self.plan.identity.channel_count)}
        for channel, value in hint.dependencies:
            dependency = hints.get(channel)
            if dependency is None or dependency.physical_output:
                continue
            effective_value = overrides.get(channel, value)
            matching = tuple(item for item in dependency.ranges
                             if item.start <= effective_value <= item.end)
            unsafe_words = ("auto", "sound", "musik", "reset", "service",
                            "strobe", "hz", "haze", "nebel", "fan")
            if matching:
                if any(item.command or any(word in item.label.casefold()
                                            for word in unsafe_words)
                       for item in matching):
                    continue
            elif dependency.ranges or dependency.kind in {
                    "unknown", "program", "reset", "haze", "fan", "strobe",
                    "strobe_program"}:
                continue
            state[channel] = effective_value
        return state

    def _cleanup(self) -> None:
        with self._output_lock:
            output = self._active_output or self._output
        release = getattr(output, "release", None)
        try:
            if callable(release):
                release()
        finally:
            with self._output_lock:
                if self._active_output is output:
                    self._active_output = None
            if self.cleanup is not None:
                callback, self.cleanup = self.cleanup, None
                callback()

    def _require_not_blackout(self) -> None:
        if self.blackout_latched or self._blackout_requested.is_set():
            raise RuntimeError("probe cancelled by blackout")
        if self.abort_latched or self._abort_requested.is_set():
            raise RuntimeError("probe cancelled by operator abort")

    def _validated_candidate(self, probe: PlannedProbe, evidence: FusedEvidence,
                             result: Mapping[str, Any]) -> dict[str, Any]:
        raw_candidate = result.get("candidate")
        if not isinstance(raw_candidate, Mapping) or not raw_candidate:
            return {}
        candidate = dict(raw_candidate)
        report, report_result = result.get("report"), result.get("report_result")
        primary_id = evidence.primary_observation_id
        source_provider = getattr(self.observation_provider,
                                  "expected_research_sources", None)
        expected_sources = (set(source_provider(probe, self.session_id))
                            if callable(source_provider) else
                            ({evidence.primary_observation_id} if evidence.primary_observation_id else set()))
        accepted = (isinstance(report, ResearchReport)
                    and isinstance(report_result, ResearchResult)
                    and is_validated_report_result(report, report_result)
                    and report.identity == self.plan.identity
                    and report.provenance.run_id == self.session_id
                    and (self.plan.knowledge_profile_fingerprint is None
                         or report.provenance.profile_fingerprint == self.plan.knowledge_profile_fingerprint)
                    and any(step.to_dict() == probe.step.to_dict()
                            for step in report.steps)
                    and evidence.measurement_id == probe.step.step_id
                    and evidence.session_id == self.session_id
                    and report_result.step_id == probe.step.step_id
                    and bool(primary_id)
                    and primary_id in evidence.observation_ids
                    and "calcam" not in evidence.camera_errors
                    and "calcam" in evidence.features.get("camera_metrics", {})
                    # Fixture Research is intentionally single-camera.  The
                    # CalCam sources must be real members of the three-camera
                    # measurement, while KiCams remain corroboration/audit and
                    # cannot weaken the primary-camera provenance boundary.
                    and bool(report_result.source_ids)
                    # Research samples are a second, freshly captured CalCam
                    # frame.  Keep their genuine source/frame identity rather
                    # than rewriting it to the fused observation ID.
                    and all(str(source).strip() for source in report_result.source_ids)
                    and set(report_result.source_ids) == expected_sources
                    and report_result.status in {ResultStatus.CANDIDATE,
                                                 ResultStatus.SUSPECTED}
                    and (candidate == report_result.value
                         or candidate == {"research_value": report_result.to_dict()["value"]}))
        if not accepted:
            return {}
        plain = report_result.to_dict()["value"]
        # Never retain nested MappingProxyType from a sealed ResearchResult
        # in the audit or callback payload; emit the evaluator's JSON value.
        if candidate == report_result.value:
            return plain if isinstance(plain, dict) else {}
        return {"research_value": plain}

    def _persist(self) -> None:
        payload = {"schema_version": 1, "session_id": self.session_id,
                   "candidate_only": True, "hardware_synchronized": False,
                   "probes": [asdict(item) for item in self.audits]}
        session_path = (self.audit_path.parent / "autonomous-learning-audits" /
                        f"{self.session_id}.json")
        self._atomic_json(session_path, payload)
        self._atomic_json(self.audit_path, payload)  # latest-session mirror

    @staticmethod
    def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".learning-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
                stream.flush(); os.fsync(stream.fileno())
            for attempt in range(7):
                try:
                    os.replace(temporary, path)
                    return
                except PermissionError:
                    if attempt == 6:
                        raise
                    time.sleep(0.01 * (2 ** attempt))
            raise RuntimeError("unreachable atomic replace state")
        finally:
            try:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            except OSError:
                pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
