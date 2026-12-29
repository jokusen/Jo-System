from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from .fixtures import FixturePatch
from .output_ownership import OutputOwner
from .test_fixture_runner import FixtureCheckResult, FixtureTestRunner
from .test_models import (
    FixtureResultStatus, TestAuthorizationScope, TestProfile,
    TestResultLevel, TestSessionSnapshot, TestState,
)
from .test_profiles import resolve_profile_fixtures, validate_profile_against_patch
from .test_reporting import TestReportStore, report_member, read_report_bytes, decode_report_json
from .lab_control import build_run_config, configuration_digest, normalized_run_configuration, RUN_CONFIG_SCHEMA
from .outputs import NullOutput
from .test_runtime_services import TestRuntimeServices, runtime_readiness, static_preflight


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


_WARN_FIXTURE_STATES = {
    FixtureResultStatus.WARN,
    FixtureResultStatus.PATCH_SUSPECT,
    FixtureResultStatus.ISOLATED,
    FixtureResultStatus.INCONCLUSIVE,
}

class TestOrchestrator:
    def __init__(self, profile: TestProfile, patches: Sequence[FixturePatch],
                 services: TestRuntimeServices, reports: TestReportStore,
                 fixture_runner: FixtureTestRunner, *,
                 group_runner: Callable[["TestOrchestrator"], Any] | None = None,
                 learning_runner: Callable[["TestOrchestrator"], Any] | None = None,
                 control_poll: Callable[[], str | None] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 session_id: str | None = None, existing_session: bool = False) -> None:
        if type(services.engine.sender) is not NullOutput:
            raise PermissionError("Public lab runtime requires NullOutput")
        self.profile = profile
        self.patches = tuple(patches)
        self._rig_digest = configuration_digest({"patches":[asdict(patch) for patch in self.patches]})
        self._initial_configuration=normalized_run_configuration(profile,self.patches,dry_run=True)
        self.services = services
        self.reports = reports
        self.fixture_runner = fixture_runner
        self.group_runner = group_runner
        self.learning_runner = learning_runner
        self.control_poll = control_poll
        self.clock = clock
        self.session_id = session_id or f"test-{uuid.uuid4().hex}"
        self._state = TestState.IDLE
        self._history = [TestState.IDLE]
        self._result: TestResultLevel | None = None
        self._fixture_results: list[FixtureCheckResult] = []
        self._errors: list[str] = []
        self._authorization: TestAuthorizationScope | None = None
        self._authorization_audit: dict[str, Any] | None = None
        self._created = bool(existing_session)
        self._started_at = _utc_now()
        self._ended_at: str | None = None
        self._camera_health: tuple[Any, ...] = ()
        self._camera_attempted = False
        self._group_result: Any = None
        self._learning_result: Any = None

    def _retry_authorized(self, scope: TestAuthorizationScope) -> bool:
        """Re-check live session/control state before an adaptive probe."""
        self.watchdog_tick()
        return (self._authorization is scope
                and self._state is TestState.FIXTURE_TESTS
                and self._check_dmx_gate() is None)

    def snapshot(self) -> TestSessionSnapshot:
        return TestSessionSnapshot(
            session_id=self.session_id,
            state=self._state,
            result=self._result,
            fixture_results=tuple(self._fixture_results),
            errors=tuple(self._errors),
            history=tuple(self._history),
            authorized=self._authorization is not None,
        )

    def _session_payload(self) -> dict[str, Any]:
        selected = resolve_profile_fixtures(self.profile, self.patches)
        cameras = []
        for item in self._camera_health:
            role = item.name.split(":", 1)[1] if item.name.startswith("camera:") else item.name
            cameras.append({
                "role": role, "state": item.state, "ready": bool(item.ready),
                "details": dict(item.details),
            })
        return {
            "schema": "jolight.test-session/v1",
            "simulation_only": True, "hardware_verified": False,
            "session_id": self.session_id,
            "profile_id": self.profile.profile_id,
            "profile_version": self.profile.version,
            "started_at": self._started_at,
            "ended_at": self._ended_at,
            "build": {
                "version": self.services.build_identity.version,
                "commit_sha": self.services.build_identity.commit_sha,
                "dirty": bool(self.services.build_identity.dirty),
            },
            "output": {
                "backend": self.services.output_backend_name,
                "universe": self.profile.output.universe,
            },
            "patch_snapshot": list(self._initial_configuration["patch_snapshot"]),
            "camera_roles": list(self.profile.cameras.required_roles),
            "cameras": cameras,
            "safety": {
                "safe_dimmer_percent": self.profile.safety.safe_dimmer_percent,
                "initial_pan_tilt_offset_deg": self.profile.safety.initial_pan_tilt_offset_deg,
            },
            "scope_audit": self._authorization_audit,
            "state": self._state.value,
            "result": self._result.value if self._result else None,
            "errors": list(self._errors),
            "authorized": self._authorization is not None,
            "history": [state.value for state in self._history],
        }

    def _transition(self, state: TestState, **details: Any) -> None:
        self.reports.append_event(self.session_id, {
            "event": "state_transition", "from": self._state.value,
            "to": state.value, "at": self.clock(), **details,
        })
        self._state = state
        self._history.append(state)
        self.reports.write_json(self.session_id, "session.json", self._session_payload())

    def _block(self, code: str) -> TestSessionSnapshot:
        self._errors.append(code)
        self._result = TestResultLevel.FAIL
        self._ended_at = _utc_now()
        try:
            self.safe_dark(f"blocked:{code}")
        except Exception:
            self._authorization = None
        self._transition(TestState.BLOCKED, reason=code)
        self.reports.write_json(self.session_id, "errors.json", {"errors": self._errors})
        self.reports.finalize(self.session_id, self._session_payload())
        return self.snapshot()

    def preflight(self) -> TestSessionSnapshot:
        if self._state is not TestState.IDLE:
            return self.snapshot()
        if not self._created:
            self.reports.create(self.session_id, self._session_payload())
            self._created = True
            run_config=build_run_config(self.profile,self.patches,run_id=self.session_id,
                                        repeat_group_id=None,repeat_index=1,repeat_count=1,dry_run=True)
            run_config["configuration"]=self._initial_configuration
            run_config["configuration_digest"]=configuration_digest(self._initial_configuration)
            self.reports.write_json(self.session_id,"run-config.json",run_config)
        else:
            folder=self.reports._session_dir(self.session_id)
            if (folder/"manifest.json").exists() or (folder/"manifest.json").is_symlink():
                raise RuntimeError("finalized session cannot be reused")
            previous=self.reports.read_session(self.session_id)
            if previous.get("session_id")!=self.session_id or previous.get("state") not in {"pending","idle"}:
                raise RuntimeError("only a fresh pending session may be started")
            config=decode_report_json(read_report_bytes(report_member(folder,"run-config.json")))
            if (not isinstance(config,Mapping) or config.get("schema")!=RUN_CONFIG_SCHEMA
                    or config.get("run_id")!=self.session_id
                    or config.get("configuration_digest")!=configuration_digest(self._initial_configuration)
                    or config.get("configuration")!=self._initial_configuration):
                raise PermissionError("RUN_CONFIGURATION_CHANGED")
        self._transition(TestState.PRECHECK)
        if self._patch_changed():
            return self._block("PATCH_CONFIGURATION_CHANGED")
        health = static_preflight(self.services, self.profile)
        failed = [item.state for item in health if not item.ready]
        if failed:
            return self._block(failed[0])
        self._transition(TestState.WAIT_FOR_SESSION_AUTH)
        return self.snapshot()

    def authorize(self, scope: TestAuthorizationScope) -> TestSessionSnapshot:
        if self._state is not TestState.WAIT_FOR_SESSION_AUTH:
            raise RuntimeError("session is not waiting for authorization")
        if scope.session_id != self.session_id:
            raise PermissionError("authorization belongs to another session")
        if scope.allow_power:
            raise PermissionError("Power switching is unavailable in the public lab runtime")
        self._authorization = scope
        self._authorization_audit = {
            "authorized_at": _utc_now(),
            "session_id": scope.session_id,
            "fixture_ids": list(scope.fixture_ids),
            "allow_real_output": bool(scope.allow_real_output),
            "allow_pan_tilt": bool(scope.allow_pan_tilt),
            "allow_power": bool(scope.allow_power),
        }
        try:
            self.reports.append_event(self.session_id, {
                "event": "session_authorized", "at": self.clock(),
                "allow_real_output": scope.allow_real_output,
                "allow_pan_tilt": scope.allow_pan_tilt,
                "allow_power": scope.allow_power,
                "fixture_ids": list(scope.fixture_ids),
            })
            self.reports.write_json(self.session_id, "session.json", self._session_payload())
        except Exception:
            self._authorization=None
            self._authorization_audit=None
            self._failed_safe("REPORT_PERSISTENCE_FAILED",persist=False)
            raise
        return self.snapshot()

    def _required_fixture_ids(self) -> tuple[str, ...]:
        return tuple(p.stable_instance_id for p in resolve_profile_fixtures(self.profile, self.patches))

    def _check_real_scope(self) -> str | None:
        scope = self._authorization
        if scope is None or not scope.allow_real_output:
            return None
        required = set(self._required_fixture_ids())
        allowed = set(scope.fixture_ids)
        if not required.issubset(allowed):
            return "AUTH_SCOPE_INCOMPLETE"
        return None

    def _patch_changed(self) -> bool:
        return (configuration_digest({"patches":[asdict(p) for p in self.patches]})!=self._rig_digest
                or configuration_digest({"patches":[asdict(p) for p in self.services.engine.patches]})!=self._rig_digest)

    def _check_dmx_gate(self) -> str | None:
        if self._patch_changed():
            return "PATCH_CONFIGURATION_CHANGED"
        if type(self.services.engine.sender) is not NullOutput:
            return "REAL_OUTPUT_UNVERIFIED"
        if self.services.engine.state.blackout:
            return "BLACKOUT_ACTIVE"
        if (self.profile.output.require_central_output
                and not self.services.engine.state.output_enabled):
            return "OUTPUT_DISABLED"
        if (self.services.engine.state.show_active
                or self.services.engine.show_stop_transition_active
                or self.services.engine.output_owner is OutputOwner.NORMAL_SHOW):
            return "NORMAL_SHOW_ACTIVE"
        if self.services.engine.output_owner in {OutputOwner.MANUAL_OPERATOR,OutputOwner.ADMIN_OVERRIDE,OutputOwner.BLACKOUT}:
            return "OUTPUT_OWNERSHIP_CONFLICT"
        return None

    def _fixture_payload(self, result: FixtureCheckResult) -> dict[str, Any]:
        payload = asdict(result)
        payload["status"] = result.status.value
        return payload

    def _aggregate_result(self) -> TestResultLevel:
        if any(result.status is FixtureResultStatus.FAIL for result in self._fixture_results):
            return TestResultLevel.FAIL
        warning=any(result.status in _WARN_FIXTURE_STATES or result.status is FixtureResultStatus.SKIPPED
                    for result in self._fixture_results) or bool(self._errors)
        for enabled,phase in ((self.profile.tests.groups,self._group_result),
                              (self.profile.tests.autonomous_learning,self._learning_result)):
            if not enabled:
                continue
            status=str(phase.get("status","")).lower() if isinstance(phase,Mapping) else ""
            if status in {"fail","failed","error","safety_abort","aborted","failed_safe"}:
                return TestResultLevel.FAIL
            if status not in {"pass","simulated","complete","completed"}:
                warning=True
        return TestResultLevel.WARN if warning else TestResultLevel.PASS

    def _watchdog_ok(self) -> bool:
        self.watchdog_tick()
        return self._state not in {TestState.FAILED_SAFE, TestState.ABORTED}

    def run(self) -> TestSessionSnapshot:
        if self._state is not TestState.WAIT_FOR_SESSION_AUTH or self._authorization is None:
            raise RuntimeError("session is not authorized")
        try:
            return self._run_authorized()
        except (KeyboardInterrupt,SystemExit):
            self._failed_safe("RUN_INTERRUPTED")
            raise
        except Exception as exc:
            self._failed_safe(f"RUN_EXECUTION_FAILED:{type(exc).__name__}")
            return self.snapshot()

    def _run_authorized(self) -> TestSessionSnapshot:
        scope_error = self._check_real_scope()
        if scope_error:
            return self._block(scope_error)
        if self.profile.tests.groups and self.group_runner is None:
            return self._block("GROUP_RUNNER_MISSING")
        if self.profile.tests.autonomous_learning and self.learning_runner is None:
            return self._block("LEARNING_RUNNER_MISSING")

        self._transition(TestState.WAIT_FOR_DEVICES)
        self._camera_attempted = True
        readiness = runtime_readiness(self.services, self.profile)
        self._camera_health = tuple(item for item in readiness if item.name.startswith("camera:"))

        self._transition(TestState.CAMERA_CHECK)
        missing_cameras = [item.state for item in self._camera_health if not item.ready]
        if self._camera_health and not any(item.ready for item in self._camera_health):
            return self._block("NO_USABLE_CAMERA")
        if missing_cameras and not self.profile.cameras.allow_degraded:
            return self._block("REQUIRED_CAMERA_MISSING")

        self._transition(TestState.DMX_CHECK)
        gate_error = self._check_dmx_gate()
        if gate_error:
            return self._block(gate_error)
        if not self._watchdog_ok():
            return self.snapshot()

        self._transition(TestState.PATCH_VERIFY)
        patch_errors = validate_profile_against_patch(self.profile, self.patches)
        if patch_errors:
            return self._block(patch_errors[0])

        self._transition(TestState.FIXTURE_SANITY)
        fixtures = resolve_profile_fixtures(self.profile, self.patches)
        self._transition(TestState.FIXTURE_TESTS)
        for patch in fixtures:
            gate_error = self._check_dmx_gate()
            if gate_error:
                return self._block(gate_error)
            if not self._watchdog_ok():
                return self.snapshot()
            if isinstance(self.fixture_runner,FixtureTestRunner):
                result = self.fixture_runner.run_fixture(patch,self.profile,self._authorization,
                                                         session_check=self._retry_authorized)
            else:
                result = self.fixture_runner.run_fixture(patch, self.profile, self._authorization)
            self._fixture_results.append(result)
            if not self._watchdog_ok():
                return self.snapshot()
            self.reports.append_event(self.session_id, {
                "event": "fixture_result", "fixture_id": result.fixture_id,
                "status": result.status.value, "at": self.clock(),
            })

        self._transition(TestState.GROUP_TESTS)
        if not self._watchdog_ok():
            return self.snapshot()
        if self.profile.tests.groups and self.group_runner is not None:
            self._group_result = self.group_runner(self)
        if not self._watchdog_ok():
            return self.snapshot()

        self._transition(TestState.AUTONOMOUS_LEARNING)
        if not self._watchdog_ok():
            return self.snapshot()
        if self.profile.tests.autonomous_learning and self.learning_runner is not None:
            self._learning_result = self.learning_runner(self)
        if not self._watchdog_ok():
            return self.snapshot()

        self._result = self._aggregate_result()
        self._transition(TestState.SAFE_DARK)
        self.safe_dark("test_complete")
        self._transition(TestState.REPORT)
        self._write_reports()
        self._ended_at = _utc_now()
        self._transition(TestState.COMPLETE)
        self.reports.finalize(self.session_id, self._session_payload())
        return self.snapshot()

    def safe_dark(self, reason: str) -> None:
        scope = self._authorization
        try:
            if scope is not None and type(self.services.engine.sender) is NullOutput:
                if scope.allow_real_output:
                    self.services.engine.force_cancel_test_override(send_dark=True)
                self.services.engine.disable_output_safely()
        finally:
            self._authorization = None
            try:
                if self._camera_attempted:
                    self._camera_attempted = False
                    self.services.cameras.close()
            finally:
                if self._created:
                    try:
                        self.reports.append_event(self.session_id, {
                            "event": "safe_dark", "reason": reason, "at": self.clock(),
                        })
                    except OSError:
                        pass

    def _write_reports(self) -> None:
        fixtures = [self._fixture_payload(item) for item in self._fixture_results]
        cameras = [
            {"name": item.name, "state": item.state, "ready": item.ready,
             "details": dict(item.details)}
            for item in self._camera_health
        ]
        self.reports.write_json(self.session_id, "fixtures.json", {"fixtures": fixtures})
        self.reports.write_json(self.session_id, "cameras.json", {"cameras": cameras})
        self.reports.write_json(self.session_id, "patch_check.json", {
            "fixtures": [{"fixture_id": item.fixture_id, "patch_status": item.patch_status,
                          "confidence": item.confidence} for item in self._fixture_results],
        })
        if isinstance(self._learning_result, Mapping):
            learning_payload = dict(self._learning_result)
        elif self._learning_result is None:
            learning_payload = {"status": "not_run"}
        else:
            learning_payload = {"status": "completed", "result": self._learning_result}
        self.reports.write_json(self.session_id, "learning.json", learning_payload)
        if isinstance(self._group_result, Mapping):
            group_payload = dict(self._group_result)
        elif self._group_result is None:
            group_payload = {"status": "not_run"}
        else:
            group_payload = {"status": "completed", "result": self._group_result}
        self.reports.write_json(self.session_id, "groups.json", group_payload)
        self.reports.write_json(self.session_id, "errors.json", {"errors": self._errors})
        self.reports.write_summary(
            self.session_id,
            f"state={self._state.value} result={self._result.value if self._result else 'none'} "
            f"fixtures={len(self._fixture_results)} errors={len(self._errors)}",
        )

    def abort(self, reason: str = "operator_abort") -> TestSessionSnapshot:
        if self._state in {TestState.COMPLETE, TestState.BLOCKED, TestState.ABORTED}:
            return self.snapshot()
        self._errors.append(reason)
        self._result = TestResultLevel.SAFETY_ABORT
        self._ended_at = _utc_now()
        if self._created:
            # Physical cleanup and authorization invalidation must precede every
            # fallible report operation.
            self._state = TestState.SAFE_DARK
            self._history.append(TestState.SAFE_DARK)
            self.safe_dark(reason)
            self._state = TestState.ABORTED
            self._history.append(TestState.ABORTED)
            try:
                self.reports.append_event(self.session_id, {
                    "event": "state_transition", "from": TestState.SAFE_DARK.value,
                    "to": TestState.ABORTED.value, "reason": reason, "at": self.clock(),
                })
                self.reports.write_json(self.session_id, "errors.json", {"errors": self._errors})
                self.reports.write_json(self.session_id, "session.json", self._session_payload())
                self.reports.finalize(self.session_id, self._session_payload())
            except OSError:
                pass
        else:
            self._state = TestState.ABORTED
            self._history.append(TestState.ABORTED)
        return self.snapshot()

    def _failed_safe(self, code: str, *, persist: bool = True) -> None:
        if code not in self._errors:
            self._errors.append(code)
        self._result = TestResultLevel.SAFETY_ABORT
        self._ended_at = _utc_now()
        try:
            self.safe_dark(code)
            if type(self.services.engine.sender) is NullOutput and self.services.engine.state.output_enabled:
                self.services.engine.disable_output_safely()
        except Exception:
            self._authorization = None
        self._state = TestState.FAILED_SAFE
        if not self._history or self._history[-1] is not TestState.FAILED_SAFE:
            self._history.append(TestState.FAILED_SAFE)
        if not persist or not self._created:
            return
        try:
            self.reports.append_event(self.session_id, {
                "event": "failed_safe", "reason": code, "at": self.clock(),
            })
            self.reports.write_json(self.session_id, "errors.json", {"errors": self._errors})
            self.reports.write_json(self.session_id, "session.json", self._session_payload())
            self.reports.finalize(self.session_id, self._session_payload())
        except OSError:
            pass

    def watchdog_tick(self) -> None:
        if self._state in {
            TestState.IDLE, TestState.PRECHECK, TestState.WAIT_FOR_SESSION_AUTH,
            TestState.COMPLETE, TestState.BLOCKED, TestState.FAILED_SAFE,
            TestState.RECOVERY_REQUIRED, TestState.ABORTED,
        }:
            return
        if self.control_poll is not None:
            try:
                request = self.control_poll()
            except Exception:
                self._failed_safe("CONTROL_POLL_FAILED", persist=False)
                return
            if request:
                self.abort(str(request))
                return
        try:
            self.reports.append_event(self.session_id, {
                "event": "watchdog_tick", "state": self._state.value, "at": self.clock(),
            })
        except OSError:
            self._failed_safe("REPORT_PERSISTENCE_FAILED", persist=False)
            return

        engine = self.services.engine
        if type(engine.sender) is not NullOutput:
            self._authorization=None
            self._failed_safe("REAL_OUTPUT_UNVERIFIED",persist=False)
            return
        if (getattr(engine, "_test_override_owner", None) is not None
                and engine.output_owner is not OutputOwner.AUTONOMOUS_TEST):
            self._failed_safe("OUTPUT_OWNERSHIP_LOST")
            return
        gate_error=self._check_dmx_gate()
        if gate_error:
            self._failed_safe(gate_error)
            return

        try:
            healthy = getattr(engine.sender, "healthy", True)
            if callable(healthy):
                healthy = healthy()
        except Exception:
            self._failed_safe("OUTPUT_BACKEND_HEALTH_UNKNOWN")
            return
        if healthy is False:
            self._failed_safe("OUTPUT_BACKEND_UNHEALTHY")
            return
        try:
            status = self.services.cameras.status()
        except Exception:
            self._failed_safe("CAMERA_HEARTBEAT_FAILED")
            return
        if not isinstance(status, Mapping):
            status = {}
        ready_count = 0
        missing = []
        for role in self.profile.cameras.required_roles:
            detail = status.get(role, {})
            connected = detail.get("connected") is True if isinstance(detail, Mapping) else False
            if connected:
                ready_count += 1
            else:
                missing.append(role)
        if ready_count == 0:
            self._failed_safe("CAMERA_HEARTBEAT_LOST")
            return
        if missing and not self.profile.cameras.allow_degraded:
            self._failed_safe("REQUIRED_CAMERA_LOST")
            return
        if missing and "CAMERA_DEGRADED" not in self._errors:
            self._errors.append("CAMERA_DEGRADED")


def _history_from_payload(payload: Mapping[str, Any]) -> tuple[TestState, ...]:
    result: list[TestState] = []
    for value in payload.get("history", ()):
        try:
            result.append(TestState(str(value)))
        except ValueError:
            continue
    if not result:
        result.append(TestState.IDLE)
    return tuple(result)

def recover_unfinished_session(session_id: str, services: TestRuntimeServices,
                               reports: TestReportStore) -> TestSessionSnapshot:
    if type(services.engine.sender) is not NullOutput:
        raise PermissionError("Public lab recovery requires NullOutput")
    folder=reports._session_dir(session_id)
    if (folder/"manifest.json").exists() or (folder/"manifest.json").is_symlink():
        raise RuntimeError("finalized session cannot be recovered or overwritten")
    payload = reports.read_session(session_id)
    if payload.get("state") in {"complete","blocked","failed_safe","recovery_required","aborted"}:
        raise RuntimeError("terminal session cannot be recovered or overwritten")
    errors = list(payload.get("errors", ()))
    if "RECOVERY_REQUIRED" not in errors:
        errors.append("RECOVERY_REQUIRED")
    history = list(_history_from_payload(payload))
    if not history or history[-1] is not TestState.RECOVERY_REQUIRED:
        history.append(TestState.RECOVERY_REQUIRED)

    try:
        if services.engine.state.output_enabled:
            services.engine.disable_output_safely()
    finally:
        try:
            services.cameras.close()
        except Exception:
            pass

    terminal = dict(payload)
    terminal.update({
        "session_id": session_id,
        "ended_at": _utc_now(),
        "state": TestState.RECOVERY_REQUIRED.value,
        "result": TestResultLevel.SAFETY_ABORT.value,
        "authorized": False,
        "errors": errors,
        "history": [state.value for state in history],
    })
    try:
        reports.append_event(session_id, {
            "event": "recovery_required",
            "from": payload.get("state"),
            "to": TestState.RECOVERY_REQUIRED.value,
        })
        reports.write_json(session_id, "errors.json", {"errors": errors})
        reports.write_json(session_id, "session.json", terminal)
        reports.finalize(session_id, terminal)
    except OSError:
        pass

    return TestSessionSnapshot(
        session_id=session_id,
        state=TestState.RECOVERY_REQUIRED,
        result=TestResultLevel.SAFETY_ABORT,
        fixture_results=(),
        errors=tuple(errors),
        history=tuple(history),
        authorized=False,
    )
