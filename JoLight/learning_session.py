"""Hardware-free orchestration and presentation for VisionLab learning plans.

The session never executes a probe. It records results supplied by the
controlled research layer and accepts only an exact :class:`NullOutput`.
Findings remain candidates for later explicit review.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

LEARNING_SOURCE_VERSION = "1.16.0"  # version of the original detached learning session source
__version__ = LEARNING_SOURCE_VERSION
from .autonomous_learning_planner import (
    ALGORITHM_ID as PLANNER_ALGORITHM_ID,
    LearningPlan,
    _unsafe as _planner_unsafe,
)
from .fixture_knowledge import FixtureKnowledge, KnowledgeState, confidence_basis_points
from .fixture_research_integration import (
    ResearchReport,
    ResearchResult,
    ResultStatus,
    is_validated_report_result,
)
from .outputs import NullOutput


SCHEMA_VERSION = 3
ALGORITHM_ID = "jolight.learning-session.p0/v1"
_SUCCESSFUL_OUTCOMES = frozenset({"accepted"})
_RESEARCH_CONTEXT_KEYS = frozenset({
    "run_id",
    "profile_fingerprint",
    "reference_id",
    "generation_id",
    "camera_id",
    "research_algorithm_id",
    "vision_algorithm_id",
})


class SessionStoreError(ValueError):
    """A checkpoint cannot safely be used."""


class SessionState(str, Enum):
    READY = "ready"
    RUNNING = "running"
    STOPPED = "stopped"
    ABORTED = "aborted"
    BLACKOUT = "blackout"
    ERROR = "error"
    INTERRUPTED = "interrupted"
    FINISHED = "finished"


_TERMINAL = {
    SessionState.ABORTED,
    SessionState.BLACKOUT,
    SessionState.ERROR,
    SessionState.INTERRUPTED,
    SessionState.FINISHED,
}


def _canonical(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("session data must be finite JSON data") from exc


def _snapshot(value: Any) -> Any:
    """Return detached, finite JSON data."""
    return json.loads(_canonical(value))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _fsync_directory(path: Path) -> None:
    """Best-effort directory fsync after an atomic checkpoint replacement."""
    try:
        directory_fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError:
        # Not every platform permits directory fsync; atomic replacement already completed.
        pass


def _knowledge_snapshot(
    knowledge: FixtureKnowledge | None,
    plan: LearningPlan,
) -> dict[str, Any]:
    facts = list(knowledge.capabilities()) if knowledge else []
    return {
        "fixture": plan.identity.to_dict(),
        "profile_fingerprint": plan.knowledge_profile_fingerprint,
        "algorithm_fingerprint": plan.knowledge_algorithm_fingerprint,
        "states": {
            state.value: sorted(
                fact.semantic_key for fact in facts if fact.state is state
            )
            for state in KnowledgeState
        },
        "confidence": {
            fact.semantic_key: fact.confidence
            for fact in sorted(facts, key=lambda item: item.semantic_key)
        },
    }


def _validate_knowledge_snapshot(value: Any, plan: LearningPlan) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {
        "fixture",
        "profile_fingerprint",
        "algorithm_fingerprint",
        "states",
        "confidence",
    }:
        raise SessionStoreError("invalid starting-knowledge snapshot")
    if value["fixture"] != plan.identity.to_dict():
        raise SessionStoreError("starting knowledge does not match plan identity")
    if (
        value["profile_fingerprint"] != plan.knowledge_profile_fingerprint
        or value["algorithm_fingerprint"] != plan.knowledge_algorithm_fingerprint
    ):
        raise SessionStoreError("starting knowledge does not match plan fingerprints")
    states = value["states"]
    if not isinstance(states, dict) or set(states) != {
        state.value for state in KnowledgeState
    }:
        raise SessionStoreError("invalid starting-knowledge states")
    keys: list[str] = []
    for entries in states.values():
        if (
            not isinstance(entries, list)
            or any(not isinstance(key, str) or not key for key in entries)
            or entries != sorted(set(entries))
        ):
            raise SessionStoreError("invalid starting-knowledge states")
        keys.extend(entries)
    confidence = value["confidence"]
    if not isinstance(confidence, dict) or set(confidence) != set(keys):
        raise SessionStoreError("invalid starting-knowledge confidence")
    if any(
        isinstance(score, bool)
        or not isinstance(score, int)
        or not 0 <= score <= 10_000
        for score in confidence.values()
    ):
        raise SessionStoreError("invalid starting-knowledge confidence")
    return _snapshot(value)


def _validated_refs(values: Any, name: str) -> list[str]:
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{name} must be a sequence")
    result = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must contain nonempty strings")
        result.append(value.strip())
    return result


def _research_context_from_report(report: ResearchReport) -> dict[str, str]:
    provenance = report.provenance
    return {
        "run_id": provenance.run_id,
        "profile_fingerprint": provenance.profile_fingerprint,
        "reference_id": provenance.expected_reference_id,
        "generation_id": provenance.expected_generation_id,
        "camera_id": provenance.expected_camera_id,
        "research_algorithm_id": provenance.algorithm_id,
        "vision_algorithm_id": provenance.vision_algorithm_id,
    }


def _validate_research_context(value: Any) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != _RESEARCH_CONTEXT_KEYS:
        raise SessionStoreError("invalid research provenance context")
    if any(not isinstance(item, str) or not item.strip() for item in value.values()):
        raise SessionStoreError("invalid research provenance context")
    return _snapshot(value)


def _camera_identity_id(value: Mapping[str, Any] | None) -> str | None:
    if not isinstance(value, Mapping):
        return None
    for key in ("camera_id", "id"):
        candidate = value.get(key)
        if candidate is not None and str(candidate).strip():
            return str(candidate).strip()
    return None


def _report_has_exact_step(report: ResearchReport, expected: Any) -> bool:
    expected_dict = expected.to_dict()
    return any(step.to_dict() == expected_dict for step in report.steps)


def _sealed_result_match(
    reports: tuple[ResearchReport, ...],
    *,
    plan: LearningPlan,
    planned_step: Any,
    provenance: dict[str, Any],
    context: dict[str, str],
    observations: tuple[str, ...],
) -> ResearchResult | None:
    for report in reports:
        if not isinstance(report, ResearchReport):
            continue
        if report.identity != plan.identity:
            continue
        if _research_context_from_report(report) != context:
            continue
        if not _report_has_exact_step(report, planned_step):
            continue
        for result in report.results:
            if (
                is_validated_report_result(report, result)
                and result.to_dict() == provenance
                and result.step_id == planned_step.step_id
                and result.source_ids == observations
            ):
                return result
    return None


@dataclass(slots=True)
class LearningSession:
    """Fail-closed state for one immutable planner result."""

    plan: LearningPlan
    output: NullOutput
    camera_identity: Mapping[str, Any] | None = None
    starting_knowledge: FixtureKnowledge | None = None
    state: SessionState = SessionState.READY
    results: list[dict[str, Any]] = field(default_factory=list)
    failure: str | None = None
    restored: bool = False
    resume_count: int = 0
    restored_from_state: str | None = None
    _starting_snapshot: dict[str, Any] | None = field(default=None, repr=False)
    _restored_reports: tuple[ResearchReport, ...] = field(default_factory=tuple, repr=False)
    _research_context: dict[str, str] | None = field(default=None, repr=False)
    _authority: bool = field(default=False, init=False, repr=False)
    _blackout_latched: bool = field(default=False, repr=False)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in {"output", "plan"} and hasattr(self, name):
            raise AttributeError(f"learning-session {name} is immutable")
        object.__setattr__(self, name, value)

    def __post_init__(self) -> None:
        self._require_null_output()
        if not isinstance(self.state, SessionState):
            raise ValueError("state must be a SessionState")

        step_ids = [probe.step.step_id for probe in self.plan.probes]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("learning plans require unique step IDs")
        for probe in self.plan.probes:
            reason = _planner_unsafe(self.plan.identity, probe.step)
            if reason:
                raise ValueError(
                    f"unsafe learning plan probe {probe.step.step_id}: {reason}"
                )

        self.camera_identity = _snapshot(self.camera_identity or {})
        if (
            self.plan.knowledge_profile_fingerprint
            or self.plan.knowledge_algorithm_fingerprint
        ) and self.starting_knowledge is None:
            raise ValueError("starting knowledge is required by plan fingerprints")
        if self.starting_knowledge is not None:
            if self.starting_knowledge.identity != self.plan.identity:
                raise ValueError("starting knowledge does not match plan identity")
            if (
                self.starting_knowledge.profile_fingerprint
                != self.plan.knowledge_profile_fingerprint
                or self.starting_knowledge.algorithm_fingerprint
                != self.plan.knowledge_algorithm_fingerprint
            ):
                raise ValueError("starting knowledge does not match plan fingerprints")

        current = _knowledge_snapshot(self.starting_knowledge, self.plan)
        if self._starting_snapshot is None:
            self._starting_snapshot = current
        else:
            self._starting_snapshot = _validate_knowledge_snapshot(
                self._starting_snapshot, self.plan
            )
            if (
                self.starting_knowledge is not None
                and current != self._starting_snapshot
            ):
                raise ValueError("starting knowledge differs from checkpoint snapshot")

        if not isinstance(self._restored_reports, tuple) or any(
            not isinstance(report, ResearchReport) for report in self._restored_reports
        ):
            raise ValueError("restored research reports must be evaluator reports")
        self._research_context = _validate_research_context(self._research_context)
        camera_id = _camera_identity_id(self.camera_identity)
        if (
            camera_id is not None
            and self._research_context is not None
            and self._research_context["camera_id"] != camera_id
        ):
            raise ValueError("research provenance camera does not match session camera")

        self.results = self._validate_results(
            self.results,
            self.plan,
            research_reports=self._restored_reports,
            camera_identity=self.camera_identity,
            research_context=self._research_context,
        )
        self._validate_progress_state(self.state, self.results, self.failure, self.plan)
        if self.state is SessionState.BLACKOUT:
            self._blackout_latched = True
        elif self._blackout_latched:
            raise SessionStoreError("blackout latch conflicts with session state")

    @staticmethod
    def _validate_progress_state(
        state: SessionState,
        results: list[dict[str, Any]],
        failure: str | None,
        plan: LearningPlan,
    ) -> None:
        if failure is not None and not isinstance(failure, str):
            raise SessionStoreError("invalid session failure")
        failed = {
            SessionState.ABORTED,
            SessionState.BLACKOUT,
            SessionState.ERROR,
            SessionState.INTERRUPTED,
        }
        if state in failed and failure is None:
            raise SessionStoreError("terminal session lacks failure reason")
        if state not in failed and failure is not None:
            raise SessionStoreError("non-failed session has a failure reason")
        if state is SessionState.FINISHED and len(results) != len(plan.probes):
            raise SessionStoreError("finished session has incomplete results")
        if state is SessionState.READY and results:
            raise SessionStoreError("ready session cannot contain results")
        if (
            plan.probes
            and state not in {SessionState.FINISHED, SessionState.BLACKOUT,
                              SessionState.ABORTED, SessionState.ERROR}
            and len(results) == len(plan.probes)
        ):
            raise SessionStoreError("session state conflicts with progress")

    def _require_null_output(self) -> None:
        if type(self.output) is not NullOutput:
            raise TypeError("learning sessions require an exact NullOutput backend")

    @property
    def has_authority(self) -> bool:
        self._require_null_output()
        return self._authority and self.state is SessionState.RUNNING

    @property
    def progress(self) -> tuple[int, int]:
        return len(self.results), len(self.plan.probes)

    def start(self) -> None:
        self._require_null_output()
        if self._blackout_latched:
            raise RuntimeError("blackout sessions cannot be resumed")
        if self.state is SessionState.RUNNING:
            raise RuntimeError("session is already running")
        if self.state in _TERMINAL:
            raise RuntimeError("terminal sessions cannot be resumed")
        if not self.plan.probes:
            self.state = SessionState.FINISHED
            self._authority = False
            return
        if self.restored:
            self.resume_count += 1
        self.state = SessionState.RUNNING
        self._authority = True

    def stop(self) -> None:
        self._authority = False
        if self.state not in _TERMINAL:
            self.state = SessionState.STOPPED

    def abort(self, reason: str = "manual_abort") -> None:
        self._terminate(SessionState.ABORTED, reason)

    def blackout(self) -> None:
        self._terminate(SessionState.BLACKOUT, "blackout")

    def fail(self, reason: str) -> None:
        self._terminate(SessionState.ERROR, reason)

    def _terminate(self, state: SessionState, reason: str) -> None:
        self._authority = False
        if self._blackout_latched:
            self.state = SessionState.BLACKOUT
            self.failure = "blackout"
            return
        if state is SessionState.BLACKOUT:
            self._blackout_latched = True
        self.state = state
        self.failure = str(reason)

    def record_result(
        self,
        step_id: str,
        *,
        outcome: str,
        observation_refs: tuple[str, ...] = (),
        evidence_refs: tuple[str, ...] = (),
        confidence: int | None = None,
        metrics: Mapping[str, Any] | None = None,
        discarded_samples: tuple[Any, ...] = (),
        candidate: Mapping[str, Any] | None = None,
        research_result: ResearchResult | None = None,
        research_report: ResearchReport | None = None,
    ) -> None:
        """Record the next planner result without promoting fixture knowledge."""
        if not self.has_authority:
            raise RuntimeError("session has no active authority")
        index = len(self.results)
        if (
            index >= len(self.plan.probes)
            or self.plan.probes[index].step.step_id != step_id
        ):
            raise ValueError("results must follow the immutable planner order")
        planned_step = self.plan.probes[index].step
        normalized_outcome = str(outcome).strip().lower()
        if not normalized_outcome:
            raise ValueError("outcome must not be empty")
        observations = _validated_refs(observation_refs, "observation_refs")
        evidence = _validated_refs(evidence_refs, "evidence_refs")

        report_context = None
        validated_research = False
        if (
            isinstance(research_report, ResearchReport)
            and research_report.identity == self.plan.identity
            and isinstance(research_result, ResearchResult)
            and is_validated_report_result(research_report, research_result)
            and _report_has_exact_step(research_report, planned_step)
            and research_result.step_id == step_id
            and tuple(observations) == research_result.source_ids
        ):
            report_context = _research_context_from_report(research_report)
            session_camera = _camera_identity_id(self.camera_identity)
            validated_research = (
                (session_camera is None or report_context["camera_id"] == session_camera)
                and (self.plan.knowledge_profile_fingerprint is None
                     or report_context["profile_fingerprint"] == self.plan.knowledge_profile_fingerprint)
                and (
                    self._research_context is None
                    or report_context == self._research_context
                )
            )

        accepted = normalized_outcome in _SUCCESSFUL_OUTCOMES
        if accepted:
            if (
                not validated_research
                or research_result is None
                or research_result.status is not ResultStatus.CANDIDATE
                or not observations
                or report_context is None
            ):
                raise ValueError(
                    "accepted outcomes require a validated research report result"
                )

        if confidence is not None:
            if isinstance(confidence, bool) or not isinstance(confidence, int):
                raise ValueError("confidence must be integer basis points")
            confidence = confidence_basis_points(confidence)
        if accepted:
            evaluator_confidence = research_result.confidence
            if (
                isinstance(evaluator_confidence, bool)
                or not isinstance(evaluator_confidence, int)
                or not 0 <= evaluator_confidence <= 10_000
            ):
                raise ValueError("evaluator confidence is invalid")
            if confidence is not None and confidence != evaluator_confidence:
                raise ValueError("accepted confidence must match evaluator confidence")
            confidence = evaluator_confidence

        accepted_candidate: dict[str, Any] = {}
        candidate_provenance = research_result.to_dict() if accepted else None
        research_provenance = report_context if accepted else None
        if candidate:
            if (
                not validated_research
                or not accepted
                or research_result is None
                or research_result.status is not ResultStatus.CANDIDATE
                or not isinstance(research_result.value, Mapping)
                or _snapshot(candidate) != research_result.to_dict()["value"]
            ):
                raise ValueError("candidate research provenance does not match the result")
            accepted_candidate = dict(candidate)

        if accepted:
            if self._research_context is None:
                self._research_context = _snapshot(report_context)
            if not any(report is research_report for report in self._restored_reports):
                self._restored_reports = self._restored_reports + (research_report,)

        result = {
            "step_id": step_id,
            "outcome": normalized_outcome,
            "observation_refs": observations,
            "evidence_refs": evidence,
            "confidence": confidence,
            "metrics": dict(metrics or {}),
            "discarded_samples": list(discarded_samples),
            "candidate": accepted_candidate,
            "candidate_only": True,
            "candidate_provenance": candidate_provenance,
            "research_provenance": research_provenance,
        }
        self.results.append(_snapshot(result))
        if len(self.results) == len(self.plan.probes):
            self._authority = False
            self.state = SessionState.FINISHED

    def _resume_provenance(self) -> dict[str, Any]:
        return {
            "restored": self.restored,
            "restored_from_state": self.restored_from_state,
            "resume_count": self.resume_count,
            "resume_requires_explicit_start": True,
        }

    def _payload(self) -> dict[str, Any]:
        state = SessionState.BLACKOUT if self._blackout_latched else self.state
        failure = "blackout" if self._blackout_latched else self.failure
        validated_results = self._validate_results(
            self.results,
            self.plan,
            research_reports=self._restored_reports,
            camera_identity=self.camera_identity,
            research_context=self._research_context,
        )
        self._validate_progress_state(state, validated_results, failure, self.plan)
        return _snapshot({
            "schema_version": SCHEMA_VERSION,
            "algorithm_id": ALGORITHM_ID,
            "planner_algorithm_id": PLANNER_ALGORITHM_ID,
            "plan_digest": _digest(self.plan.to_dict()),
            "plan": self.plan.to_dict(),
            "state": state.value,
            "results": validated_results,
            "failure": failure,
            "blackout_latched": self._blackout_latched,
            "camera_identity": self.camera_identity,
            "starting_knowledge": self._starting_snapshot,
            "research_context": self._research_context,
            "resume": self._resume_provenance(),
        })

    def save(self, path: str | os.PathLike[str]) -> None:
        body = self._payload()
        envelope = {"payload": body, "checksum": _digest(body)}
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(_canonical(envelope) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            _fsync_directory(target.parent)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _validate_results(
        results: Any,
        plan: LearningPlan,
        *,
        research_reports: tuple[ResearchReport, ...] = (),
        camera_identity: Mapping[str, Any] | None = None,
        research_context: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        if not isinstance(results, list) or len(results) > len(plan.probes):
            raise SessionStoreError("invalid checkpoint result count")
        validated = []
        required = {
            "step_id",
            "outcome",
            "observation_refs",
            "evidence_refs",
            "confidence",
            "metrics",
            "discarded_samples",
            "candidate",
            "candidate_only",
            "candidate_provenance",
            "research_provenance",
        }
        camera_id = _camera_identity_id(camera_identity)
        context = _validate_research_context(research_context)
        for index, result in enumerate(results):
            if not isinstance(result, dict) or set(result) != required:
                raise SessionStoreError("invalid checkpoint result")
            planned_step = plan.probes[index].step
            if result["step_id"] != planned_step.step_id:
                raise SessionStoreError(
                    "checkpoint results do not follow planner order"
                )
            outcome = result["outcome"]
            if (
                not isinstance(outcome, str)
                or not outcome
                or outcome != outcome.strip().lower()
            ):
                raise SessionStoreError("invalid checkpoint outcome")
            try:
                observations = _validated_refs(
                    result["observation_refs"], "observation_refs"
                )
                _validated_refs(result["evidence_refs"], "evidence_refs")
            except ValueError as exc:
                raise SessionStoreError("invalid checkpoint references") from exc
            score = result["confidence"]
            if score is not None and (
                isinstance(score, bool)
                or not isinstance(score, int)
                or not 0 <= score <= 10_000
            ):
                raise SessionStoreError("invalid checkpoint confidence")
            if (
                result["candidate_only"] is not True
                or not isinstance(result["candidate"], dict)
            ):
                raise SessionStoreError("invalid checkpoint candidate")

            provenance = result["candidate_provenance"]
            result_context = result["research_provenance"]
            if outcome in _SUCCESSFUL_OUTCOMES:
                if (
                    not observations
                    or not isinstance(provenance, dict)
                    or context is None
                    or result_context != context
                ):
                    raise SessionStoreError(
                        "accepted result lacks sealed research provenance"
                    )
                if (plan.knowledge_profile_fingerprint is not None
                        and context["profile_fingerprint"] != plan.knowledge_profile_fingerprint):
                    raise SessionStoreError("accepted provenance does not match plan profile fingerprint")
                if camera_id is not None and context["camera_id"] != camera_id:
                    raise SessionStoreError(
                        "accepted provenance does not match session camera"
                    )
                sealed = _sealed_result_match(
                    research_reports,
                    plan=plan,
                    planned_step=planned_step,
                    provenance=provenance,
                    context=context,
                    observations=tuple(observations),
                )
                if sealed is None or sealed.status is not ResultStatus.CANDIDATE:
                    raise SessionStoreError(
                        "accepted result is not backed by the original evaluator seal"
                    )
                if score != sealed.confidence:
                    raise SessionStoreError(
                        "accepted confidence does not match evaluator confidence"
                    )
                if result["candidate"] and result["candidate"] != sealed.to_dict()["value"]:
                    raise SessionStoreError(
                        "accepted candidate does not match evaluator result"
                    )
            elif (
                provenance is not None
                or result_context is not None
                or result["candidate"]
            ):
                raise SessionStoreError(
                    "unsuccessful result has candidate provenance"
                )
            if (
                not isinstance(result["metrics"], dict)
                or not isinstance(result["discarded_samples"], list)
            ):
                raise SessionStoreError("invalid checkpoint result details")
            validated.append(_snapshot(result))
        return validated

    @classmethod
    def load(
        cls,
        path: str | os.PathLike[str],
        plan: LearningPlan,
        output: NullOutput,
        *,
        starting_knowledge: FixtureKnowledge | None = None,
        research_reports: tuple[ResearchReport, ...] = (),
    ) -> "LearningSession":
        try:
            envelope = json.loads(Path(path).read_text(encoding="utf-8"))
            payload = envelope["payload"]
            if envelope["checksum"] != _digest(payload):
                raise SessionStoreError("checkpoint checksum mismatch")
            if (
                payload["schema_version"] != SCHEMA_VERSION
                or payload["algorithm_id"] != ALGORITHM_ID
            ):
                raise SessionStoreError("unsupported session checkpoint")
            if payload["planner_algorithm_id"] != PLANNER_ALGORITHM_ID:
                raise SessionStoreError("stale planner checkpoint")
            if (
                payload["plan_digest"] != _digest(plan.to_dict())
                or payload["plan"] != plan.to_dict()
            ):
                raise SessionStoreError("checkpoint does not match current plan")

            knowledge_snapshot = _validate_knowledge_snapshot(
                payload["starting_knowledge"], plan
            )
            research_context = _validate_research_context(
                payload["research_context"]
            )
            blackout_latched = payload["blackout_latched"]
            if not isinstance(blackout_latched, bool):
                raise SessionStoreError("invalid blackout latch")
            stored_state = SessionState(payload["state"])
            failure = payload["failure"]
            if blackout_latched != (stored_state is SessionState.BLACKOUT):
                raise SessionStoreError("blackout latch conflicts with session state")
            if blackout_latched and failure != "blackout":
                raise SessionStoreError("blackout checkpoint lost termination reason")

            results = cls._validate_results(
                payload["results"],
                plan,
                research_reports=tuple(research_reports),
                camera_identity=payload["camera_identity"],
                research_context=research_context,
            )
            cls._validate_progress_state(stored_state, results, failure, plan)
            resume = payload["resume"]
            if (
                not isinstance(resume, dict)
                or set(resume)
                != {
                    "restored",
                    "restored_from_state",
                    "resume_count",
                    "resume_requires_explicit_start",
                }
                or not isinstance(resume["restored"], bool)
                or resume["resume_requires_explicit_start"] is not True
                or isinstance(resume["resume_count"], bool)
                or not isinstance(resume["resume_count"], int)
                or resume["resume_count"] < 0
                or (
                    resume["restored_from_state"] is not None
                    and resume["restored_from_state"]
                    not in {state.value for state in SessionState}
                )
            ):
                raise SessionStoreError("invalid checkpoint resume provenance")

            session = cls(
                plan=plan,
                output=output,
                camera_identity=payload["camera_identity"],
                starting_knowledge=starting_knowledge,
                state=stored_state,
                results=results,
                failure=failure,
                restored=True,
                resume_count=resume["resume_count"],
                restored_from_state=stored_state.value,
                _starting_snapshot=knowledge_snapshot,
                _restored_reports=tuple(research_reports),
                _research_context=research_context,
                _blackout_latched=blackout_latched,
            )
        except SessionStoreError:
            raise
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise SessionStoreError("corrupt session checkpoint") from exc

        session._authority = False
        if stored_state is SessionState.RUNNING:
            session.state = SessionState.INTERRUPTED
            session.failure = "unclean_running_checkpoint"
        return session

    def report(self) -> dict[str, Any]:
        successful = [
            result
            for result in self.results
            if result["outcome"] in _SUCCESSFUL_OUTCOMES
        ]
        successful_ids = {result["step_id"] for result in successful}
        unresolved = [
            {
                "kind": "result",
                "reason": f"outcome_{result['outcome']}",
                "step_id": result["step_id"],
            }
            for result in self.results
            if result["outcome"] not in _SUCCESSFUL_OUTCOMES
        ]
        unresolved.extend(
            probe.to_dict()
            for probe in self.plan.probes
            if probe.step.step_id not in successful_ids
        )
        unresolved.extend(gap.to_dict() for gap in self.plan.gaps)
        report = {
            "provenance": {
                "schema_version": SCHEMA_VERSION,
                "algorithm_id": ALGORITHM_ID,
                "jolight_version": __version__,
                "planner": self.plan.provenance.to_dict(),
                "research_context": self._research_context,
                "resume": self._resume_provenance(),
            },
            "fixture": self.plan.identity.to_dict(),
            "camera": self.camera_identity,
            "starting_knowledge": self._starting_snapshot,
            "plan": self.plan.to_dict(),
            "results": self.results,
            "progress": {
                "completed": len(self.results),
                "total": len(self.plan.probes),
                "successful": len(successful),
            },
            "coverage": {
                "completed_step_ids": [item["step_id"] for item in successful]
            },
            "remaining_gaps": unresolved,
            "state": (
                SessionState.BLACKOUT.value
                if self._blackout_latched
                else self.state.value
            ),
            "failure": "blackout" if self._blackout_latched else self.failure,
            "candidate_only": True,
        }
        return _snapshot(report)

    def report_json(self) -> str:
        return _canonical(self.report())


def basic_view(session: LearningSession) -> dict[str, Any]:
    report = session.report()
    states = report["starting_knowledge"]["states"]
    uncertain = {
        name: values
        for name, values in states.items()
        if name != KnowledgeState.CONFIRMED.value
    }
    return {
        "fixture": report["fixture"],
        "camera_status": report["camera"],
        "coverage": report["coverage"],
        "plan": report["plan"]["probes"],
        "activity": report["state"],
        "progress": report["progress"],
        "confidence": report["starting_knowledge"]["confidence"],
        "uncertain_findings": uncertain,
        "open_capabilities": report["remaining_gaps"],
        "new_findings": [
            result["candidate"] for result in report["results"] if result["candidate"]
        ],
        "controls": {
            "start": (
                session.state in {SessionState.READY, SessionState.STOPPED}
                and not session._blackout_latched
                and bool(session.plan.probes)
            ),
            "stop": session.has_authority,
            "abort": session.state not in _TERMINAL,
        },
    }


def expert_view(session: LearningSession) -> dict[str, Any]:
    report = session.report()
    return {
        **basic_view(session),
        "raw_metrics": [result["metrics"] for result in report["results"]],
        "channel_ranges": [
            {"channel": probe.step.channel, "value": probe.step.value}
            for probe in session.plan.probes
        ],
        "references": [
            {
                "observations": result["observation_refs"],
                "evidence": result["evidence_refs"],
            }
            for result in report["results"]
        ],
        "camera_state": report["camera"],
        "test_reasons": [probe.reason for probe in session.plan.probes],
        "discarded_samples": [
            result["discarded_samples"] for result in report["results"]
        ],
        "conflicts": report["starting_knowledge"]["states"]["conflicting"],
        "stale": report["starting_knowledge"]["states"]["stale"],
    }