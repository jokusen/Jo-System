import tempfile
import unittest
from pathlib import Path

from JoLight.engine import LightingEngine
from JoLight.fixtures import FixturePatch
from JoLight.outputs import NullOutput
from JoLight.test_fixture_runner import FixtureCheckResult
from JoLight.test_models import (
    BuildIdentity, FixtureResultStatus, TestAuthorizationScope,
    TestResultLevel, TestState,
)
from JoLight.test_profiles import load_test_profile
from JoLight.test_reporting import TestReportStore
from JoLight.test_runtime_services import TestRuntimeServices
from JoLight.test_orchestrator import TestOrchestrator


ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "JoLight" / "examples" / "lab_dry_run" / "test_profile.json"

class FakeCameras:
    def connect(self):
        return {
            "calcam": {"connected": True},
            "kicam_left": {"connected": True},
            "kicam_right": {"connected": True},
        }

    def status(self):
        return self.connect()

    def capture(self, **kwargs):
        return ()

    def close(self):
        pass


class FakeFixtureRunner:
    def __init__(self, statuses=None, order=None):
        self.statuses = statuses or {}
        self.calls = []
        self.order = order

    def run_fixture(self, patch, profile, authorization):
        self.calls.append(patch.name)
        if self.order is not None:
            self.order.append(f"fixture:{patch.name}")
        status = self.statuses.get(patch.name, FixtureResultStatus.PASS)
        patch_status = "verified" if status is FixtureResultStatus.PASS else "suspect"
        return FixtureCheckResult(
            patch.stable_instance_id, status, patch_status,
            1.0 if status is FixtureResultStatus.PASS else 0.0,
            (), () if status is FixtureResultStatus.PASS else ("simulated",),
        )


class TestOrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.profile = load_test_profile(PROFILE)
        self.patches = [
            FixturePatch("SpotOne-A", "spotone_11", 1, device_instance_id="synthetic-spot"),
            FixturePatch("WashQ-A", "washq_14", 20, device_instance_id="synthetic-wash"),
        ]
        self.engine = LightingEngine(self.patches, NullOutput())
        self.engine.enable_output_safely()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = TestReportStore(Path(self.temp.name))

    def services(self):
        return TestRuntimeServices(
            engine=self.engine, cameras=FakeCameras(), power_switch=None,
            power_channel_id=None, output_backend_name="null",
            build_identity=BuildIdentity("test", "a" * 40),
        )
    def make_orchestrator(self, runner=None, *, group_runner=None, learning_runner=None):
        if group_runner is None:
            group_runner = lambda _orchestrator: {"status": "pass"}
        if learning_runner is None:
            learning_runner = lambda _orchestrator: {"status": "pass"}
        return TestOrchestrator(
            self.profile, self.patches, self.services(), self.store,
            runner or FakeFixtureRunner(), group_runner=group_runner,
            learning_runner=learning_runner,
        )

    def authorize_all(self, orchestrator, *, real=False):
        orchestrator.preflight()
        scope = TestAuthorizationScope(
            orchestrator.session_id,
            tuple(p.stable_instance_id for p in self.patches),
            allow_real_output=real,
            allow_pan_tilt=False,
        )
        return orchestrator.authorize(scope)

    def test_normal_dry_run_follows_exact_state_path(self):
        runner = FakeFixtureRunner()
        orchestrator = self.make_orchestrator(runner)
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.COMPLETE)
        self.assertEqual(snapshot.result, TestResultLevel.PASS)
        self.assertEqual(snapshot.history, (
            TestState.IDLE, TestState.PRECHECK, TestState.WAIT_FOR_SESSION_AUTH,
            TestState.WAIT_FOR_DEVICES, TestState.CAMERA_CHECK, TestState.DMX_CHECK,
            TestState.PATCH_VERIFY, TestState.FIXTURE_SANITY, TestState.FIXTURE_TESTS,
            TestState.GROUP_TESTS, TestState.AUTONOMOUS_LEARNING,
            TestState.SAFE_DARK, TestState.REPORT, TestState.COMPLETE,
        ))
        self.assertEqual(runner.calls, ["SpotOne-A", "WashQ-A"])
        self.assertFalse(snapshot.authorized)
        session = self.store.read_session(orchestrator.session_id)
        self.assertEqual(session["build"], {"version": "test", "commit_sha": "a" * 40, "dirty": False})
        self.assertEqual(session["output"], {"backend": "null", "universe": 1})
        self.assertEqual({item["fixture_id"] for item in session["patch_snapshot"]}, {"synthetic-spot", "synthetic-wash"})
        self.assertEqual(tuple(session["camera_roles"]), ("calcam", "kicam_left", "kicam_right"))
        self.assertEqual(session["scope_audit"]["session_id"], orchestrator.session_id)
        self.assertFalse(session["authorized"])
        self.assertTrue(session["started_at"])
        self.assertTrue(session["ended_at"])
    def test_output_disabled_after_authorization_blocks_without_fixture_calls(self):
        runner = FakeFixtureRunner()
        orchestrator = self.make_orchestrator(runner)
        self.authorize_all(orchestrator, real=True)
        self.engine.disable_output_safely()
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.BLOCKED)
        self.assertEqual(runner.calls, [])
        self.assertIn("OUTPUT_DISABLED", snapshot.errors)
        self.assertFalse(snapshot.authorized)
        self.assertFalse(self.store.read_session(orchestrator.session_id)["authorized"])

    def test_blackout_after_authorization_blocks_without_fixture_calls(self):
        runner = FakeFixtureRunner()
        orchestrator = self.make_orchestrator(runner)
        self.authorize_all(orchestrator, real=True)
        self.engine.set_blackout(True)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.BLOCKED)
        self.assertEqual(runner.calls, [])
        self.assertIn("BLACKOUT_ACTIVE", snapshot.errors)
        self.assertFalse(snapshot.authorized)
        self.assertFalse(self.store.read_session(orchestrator.session_id)["authorized"])

    def test_wrong_session_authorization_is_rejected_and_state_does_not_move(self):
        orchestrator = self.make_orchestrator()
        waiting = orchestrator.preflight()
        self.assertEqual(waiting.state, TestState.WAIT_FOR_SESSION_AUTH)
        with self.assertRaises(PermissionError):
            orchestrator.authorize(TestAuthorizationScope("wrong", ("synthetic-spot",), True))
        self.assertEqual(orchestrator.snapshot().state, TestState.WAIT_FOR_SESSION_AUTH)

    def test_real_scope_missing_selected_fixture_blocks_before_fixture_calls(self):
        runner = FakeFixtureRunner()
        orchestrator = self.make_orchestrator(runner)
        orchestrator.preflight()
        orchestrator.authorize(TestAuthorizationScope(
            orchestrator.session_id, ("synthetic-spot",), allow_real_output=True,
        ))
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.BLOCKED)
        self.assertEqual(runner.calls, [])
        self.assertIn("AUTH_SCOPE_INCOMPLETE", snapshot.errors)
        self.assertFalse(snapshot.authorized)
        self.assertFalse(self.store.read_session(orchestrator.session_id)["authorized"])
    def test_local_fixture_failure_isolated_and_remaining_fixture_continues(self):
        runner = FakeFixtureRunner({"SpotOne-A": FixtureResultStatus.PATCH_SUSPECT})
        orchestrator = self.make_orchestrator(runner)
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(runner.calls, ["SpotOne-A", "WashQ-A"])
        self.assertEqual(snapshot.state, TestState.COMPLETE)
        self.assertEqual(snapshot.result, TestResultLevel.WARN)
        self.assertEqual(len(snapshot.fixture_results), 2)

    def test_explicit_fixture_fail_is_overall_failure(self):
        orchestrator = self.make_orchestrator(
            FakeFixtureRunner({"SpotOne-A": FixtureResultStatus.FAIL}))
        self.authorize_all(orchestrator)
        self.assertEqual(orchestrator.run().result, TestResultLevel.FAIL)

    def test_group_failure_is_persisted_and_aggregated(self):
        orchestrator = self.make_orchestrator(
            group_runner=lambda _orchestrator: {"status": "fail", "reason": "simulated"})
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.result, TestResultLevel.FAIL)
        import json
        payload = json.loads((self.store.root / orchestrator.session_id / "groups.json").read_text())
        self.assertEqual(payload["status"], "fail")


    def test_run_invokes_watchdog_before_fixture_execution(self):
        runner = FakeFixtureRunner()
        orchestrator = self.make_orchestrator(runner)
        self.authorize_all(orchestrator)
        self.engine.sender.healthy = False
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.FAILED_SAFE)
        self.assertEqual(runner.calls, [])
        self.assertIn("OUTPUT_BACKEND_UNHEALTHY", snapshot.errors)

    def test_enabled_group_phase_without_runner_blocks_before_fixture_execution(self):
        runner = FakeFixtureRunner()
        orchestrator = TestOrchestrator(
            self.profile, self.patches, self.services(), self.store, runner,
            group_runner=None, learning_runner=lambda _orchestrator: {"status": "pass"},
        )
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.BLOCKED)
        self.assertEqual(runner.calls, [])
        self.assertIn("GROUP_RUNNER_MISSING", snapshot.errors)

    def test_enabled_learning_phase_without_runner_blocks_before_fixture_execution(self):
        runner = FakeFixtureRunner()
        orchestrator = TestOrchestrator(
            self.profile, self.patches, self.services(), self.store, runner,
            group_runner=lambda _orchestrator: {"status": "pass"}, learning_runner=None,
        )
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.BLOCKED)
        self.assertEqual(runner.calls, [])
        self.assertIn("LEARNING_RUNNER_MISSING", snapshot.errors)

    def test_group_and_learning_run_only_after_all_fixture_tests(self):
        order = []
        runner = FakeFixtureRunner(order=order)

        def group_runner(orchestrator):
            order.append("group")
            return {"status": "pass"}

        def learning_runner(orchestrator):
            order.append("learning")
            return {"status": "pass"}

        orchestrator = self.make_orchestrator(
            runner, group_runner=group_runner, learning_runner=learning_runner,
        )
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.COMPLETE)
        self.assertEqual(order, ["fixture:SpotOne-A", "fixture:WashQ-A", "group", "learning"])

    def test_control_poll_aborts_at_learning_watchdog_boundary(self):
        for request in ("abort_request", "safe_dark_request"):
            with self.subTest(request=request):
                self.engine.enable_output_safely()
                calls = []
                def poll():
                    calls.append("poll")
                    return request if len(calls) == 7 else None
                def learning(orchestrator):
                    completed = 0
                    for _ in range(10):
                        orchestrator.watchdog_tick()
                        if orchestrator.snapshot().state is TestState.ABORTED:
                            break
                        completed += 1
                    return {"status": "pass", "completed": completed}
                orchestrator = TestOrchestrator(
                    self.profile, self.patches, self.services(), self.store, FakeFixtureRunner(),
                    group_runner=lambda _: {"status": "pass"}, learning_runner=learning,
                    control_poll=poll,
                )
                self.authorize_all(orchestrator)
                snapshot = orchestrator.run()
                self.assertEqual(snapshot.state, TestState.ABORTED)
                self.assertFalse(snapshot.authorized)
                self.assertIn(request, snapshot.errors)

    def test_normal_show_blocks_session_before_fixture_execution(self):
        runner = FakeFixtureRunner()
        orchestrator = self.make_orchestrator(runner)
        self.authorize_all(orchestrator)
        self.engine.state.show_active = True
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.BLOCKED)
        self.assertIn("NORMAL_SHOW_ACTIVE", snapshot.errors)
        self.assertEqual(runner.calls, [])

    def test_calcam_is_optional_when_other_cameras_are_healthy(self):
        from dataclasses import replace
        profile = replace(self.profile, cameras=replace(self.profile.cameras, allow_degraded=True))
        services = self.services()
        services.cameras.connect = lambda: {
            "calcam": {"connected": False}, "kicam_left": {"connected": True},
            "kicam_right": {"connected": True}}
        services.cameras.status = services.cameras.connect
        orchestrator = TestOrchestrator(
            profile, self.patches, services, self.store, FakeFixtureRunner(),
            group_runner=lambda _: {"status": "pass"}, learning_runner=lambda _: {"status": "pass"})
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.COMPLETE)

    def test_single_healthy_kicam_is_sufficient_for_camera_gate(self):
        services = self.services()
        services.cameras.connect = lambda: {
            "calcam": {"connected": False},
            "kicam_left": {"connected": True, "route_state": "network_primary"},
            "kicam_right": {"connected": False},
        }
        services.cameras.status = services.cameras.connect
        orchestrator = TestOrchestrator(
            self.profile, self.patches, services, self.store, FakeFixtureRunner(),
            group_runner=lambda _: {"status": "pass"},
            learning_runner=lambda _: {"status": "pass"})
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.COMPLETE)

    def test_zero_usable_cameras_still_blocks_fail_safe(self):
        services = self.services()
        services.cameras.connect = lambda: {
            "calcam": {"connected": False},
            "kicam_left": {"connected": False},
            "kicam_right": {"connected": False},
        }
        services.cameras.status = services.cameras.connect
        orchestrator = TestOrchestrator(
            self.profile, self.patches, services, self.store, FakeFixtureRunner(),
            group_runner=lambda _: {"status": "pass"},
            learning_runner=lambda _: {"status": "pass"})
        self.authorize_all(orchestrator)
        snapshot = orchestrator.run()
        self.assertEqual(snapshot.state, TestState.BLOCKED)
        self.assertIn("NO_USABLE_CAMERA", snapshot.errors)

    def test_required_camera_missing_without_degraded_permission_blocks(self):
        from dataclasses import replace
        profile=replace(self.profile,cameras=replace(self.profile.cameras,allow_degraded=False))
        services=self.services()
        services.cameras.connect=lambda: {"calcam":{"connected":True}}
        services.cameras.status=services.cameras.connect
        runner=FakeFixtureRunner()
        orchestrator=TestOrchestrator(profile,self.patches,services,self.store,runner,
            group_runner=lambda _:{"status":"pass"},learning_runner=lambda _:{"status":"pass"})
        self.authorize_all(orchestrator)
        result=orchestrator.run()
        self.assertEqual(result.state,TestState.BLOCKED)
        self.assertEqual(runner.calls,[])

    def test_learning_failure_cannot_be_reported_as_pass(self):
        orchestrator=self.make_orchestrator(learning_runner=lambda _:{"status":"failed"})
        self.authorize_all(orchestrator)
        self.assertEqual(orchestrator.run().result,TestResultLevel.FAIL)

    def test_direct_orchestrator_manifest_contains_bound_run_configuration(self):
        from JoLight.lab_control import report_session
        orchestrator=self.make_orchestrator()
        self.authorize_all(orchestrator)
        self.assertEqual(orchestrator.run().state,TestState.COMPLETE)
        report=report_session(self.store,orchestrator.session_id)
        self.assertEqual(report["run_config"]["run_id"],orchestrator.session_id)

    def test_manual_output_owner_blocks_autonomous_test_before_capture(self):
        from JoLight.output_ownership import OutputOwner
        runner=FakeFixtureRunner()
        orchestrator=self.make_orchestrator(runner)
        self.authorize_all(orchestrator)
        self.engine.claim_output_owner(OutputOwner.MANUAL_OPERATOR)
        self.assertEqual(orchestrator.run().state,TestState.BLOCKED)
        self.assertEqual(runner.calls,[])

    def test_engine_patch_drift_after_authorization_blocks_before_fixture_calls(self):
        runner=FakeFixtureRunner()
        orchestrator=self.make_orchestrator(runner)
        self.authorize_all(orchestrator)
        self.engine.reload_setup([FixturePatch("Replacement","spotone_11",100)],None)
        self.engine.enable_output_safely()
        self.assertEqual(orchestrator.run().state,TestState.BLOCKED)
        self.assertEqual(runner.calls,[])
        self.assertIn("PATCH_CONFIGURATION_CHANGED",orchestrator.snapshot().errors)

    def test_group_exception_cannot_leave_live_authorization_or_pass_result(self):
        def broken(_):
            raise OSError("synthetic group failure")
        orchestrator=self.make_orchestrator(group_runner=broken)
        self.authorize_all(orchestrator)
        result=orchestrator.run()
        self.assertEqual(result.state,TestState.FAILED_SAFE)
        self.assertFalse(result.authorized)
        self.assertFalse(self.engine.state.output_enabled)

    def test_authorization_report_failure_revokes_scope(self):
        from unittest.mock import patch
        orchestrator=self.make_orchestrator()
        orchestrator.preflight()
        with patch.object(orchestrator.reports,"append_event",side_effect=OSError("synthetic disk failure")):
            with self.assertRaises(OSError):
                orchestrator.authorize(TestAuthorizationScope(orchestrator.session_id))
        self.assertFalse(orchestrator.snapshot().authorized)

    def test_direct_runtime_closes_camera_after_attempted_connection(self):
        for fail in (False,True):
            with self.subTest(fail=fail):
                services=self.services()
                closed=[]
                services.cameras.close=lambda:closed.append(True)
                if fail:
                    def failing():raise OSError("synthetic connection failure")
                    services.cameras.connect=failing
                orchestrator=TestOrchestrator(self.profile,self.patches,services,self.store,FakeFixtureRunner(),
                    group_runner=lambda _:{"status":"pass"},learning_runner=lambda _:{"status":"pass"})
                self.authorize_all(orchestrator)
                result=orchestrator.run()
                self.assertEqual(closed,[True])
                self.assertFalse(result.authorized)
                self.assertEqual(result.state,TestState.FAILED_SAFE if fail else TestState.COMPLETE)

    def test_keyboard_interrupt_revokes_scope_before_propagating(self):
        def interrupted(_):
            raise KeyboardInterrupt()
        orchestrator=self.make_orchestrator(group_runner=interrupted)
        self.authorize_all(orchestrator)
        with self.assertRaises(KeyboardInterrupt):
            orchestrator.run()
        self.assertFalse(orchestrator.snapshot().authorized)
        self.assertFalse(self.engine.state.output_enabled)

    def test_terminal_existing_session_without_manifest_is_not_restarted(self):
        from JoLight.lab_control import build_run_config
        sid="synthetic-failed"
        folder=self.store.create(sid,{"state":"failed_safe","errors":["synthetic failure"]})
        self.store.write_json(sid,"run-config.json",build_run_config(
            self.profile,self.patches,run_id=sid,repeat_group_id=None,repeat_index=1,repeat_count=1))
        before=(folder/"session.json").read_bytes()
        new=TestOrchestrator(self.profile,self.patches,self.services(),self.store,FakeFixtureRunner(),
            session_id=sid,existing_session=True,group_runner=lambda _:{"status":"pass"},
            learning_runner=lambda _:{"status":"pass"})
        with self.assertRaises(RuntimeError):
            new.preflight()
        self.assertEqual((folder/"session.json").read_bytes(),before)

    def test_valid_existing_pending_session_keeps_repeat_configuration(self):
        from JoLight.lab_control import build_run_config,report_session
        sid="synthetic-pending"
        self.store.create(sid,{"state":"pending"})
        self.store.write_json(sid,"run-config.json",build_run_config(
            self.profile,self.patches,run_id=sid,repeat_group_id="synthetic-repeat",repeat_index=2,repeat_count=3))
        orches=TestOrchestrator(self.profile,self.patches,self.services(),self.store,FakeFixtureRunner(),
            session_id=sid,existing_session=True,group_runner=lambda _:{"status":"pass"},
            learning_runner=lambda _:{"status":"pass"})
        self.authorize_all(orches)
        self.assertEqual(orches.run().state,TestState.COMPLETE)
        self.assertEqual(report_session(self.store,sid)["run_config"]["repeat"]["index"],2)

    def test_abort_revokes_authorization_before_report_failure(self):
        orchestrator = self.make_orchestrator()
        self.authorize_all(orchestrator, real=True)
        orchestrator.reports.append_event = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("full"))
        snapshot = orchestrator.abort("operator_abort")
        self.assertEqual(snapshot.state, TestState.ABORTED)
        self.assertFalse(snapshot.authorized)


if __name__ == "__main__":
    unittest.main()
