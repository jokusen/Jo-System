import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from JoLight.engine import LightingEngine
from JoLight.fixtures import FixturePatch
from JoLight.outputs import NullOutput
from JoLight.output_ownership import OutputOwner
from JoLight.test_fixture_runner import FixtureCheckResult
from JoLight.test_models import (
    BuildIdentity, FixtureResultStatus, TestAuthorizationScope, TestState,
)
from JoLight.test_orchestrator import TestOrchestrator, recover_unfinished_session
from JoLight.test_profiles import load_test_profile
from JoLight.test_reporting import TestReportStore
from JoLight.test_runtime_services import TestRuntimeServices


ROOT = Path(__file__).resolve().parents[1]
PROFILE = load_test_profile(ROOT / "JoLight" / "examples" / "lab_dry_run" / "test_profile.json")

def RecordingOutput():
    output=NullOutput()
    output.frames=[]
    output.healthy=True
    original=output.send
    def send(dmx):
        original(dmx)
        output.frames.append(bytes(dmx))
    output.send=send
    return output


class CameraSpy:
    def __init__(self):
        self.closed = 0
        self.connected = True

    def connect(self):
        return self.status()

    def status(self):
        flag = self.connected
        return {
            "calcam": {"connected": flag},
            "kicam_left": {"connected": flag},
            "kicam_right": {"connected": flag},
        }

    def capture(self, **kwargs):
        return ()

    def close(self):
        self.closed += 1


class PowerSpy:
    def __init__(self):
        self.calls = []

    def set_power(self, channel_id, enabled):
        self.calls.append((channel_id, enabled))


class PassRunner:
    def run_fixture(self, patch, profile, authorization):
        return FixtureCheckResult(
            patch.stable_instance_id, FixtureResultStatus.PASS,
            "verified", 1.0, (), (),
        )


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = TestReportStore(Path(self.tmp.name))
        self.patch = FixturePatch(
            "SpotOne-A", "spotone_11", 1, device_instance_id="synthetic-spot",
        )

    def services(self, *, output=None, cameras=None, power=None):
        output = output or RecordingOutput()
        engine = LightingEngine([self.patch], output)
        return TestRuntimeServices(
            engine=engine, cameras=cameras or CameraSpy(), power_switch=power,
            power_channel_id="rig", output_backend_name="null",
            build_identity=BuildIdentity("test", "b" * 40),
        )

    def test_unfinished_active_states_require_recovery_without_live_authorization(self):
        for state in ("fixture_tests", "autonomous_learning", "safe_dark"):
            with self.subTest(state=state):
                session = f"session-{state}"
                self.store.create(session, {
                    "schema": "jolight.test-session/v1",
                    "session_id": session,
                    "state": state,
                    "authorized": True,
                    "history": ["idle", state],
                })
                power = PowerSpy()
                cameras = CameraSpy()
                services = self.services(cameras=cameras, power=power)
                snapshot = recover_unfinished_session(session, services, self.store)
                self.assertEqual(snapshot.state, TestState.RECOVERY_REQUIRED)
                self.assertFalse(snapshot.authorized)
                self.assertFalse(services.engine.state.output_enabled)
                self.assertEqual(power.calls, [])
                self.assertEqual(cameras.closed, 1)
                self.assertTrue((self.store.root / session / "manifest.json").exists())

    def test_completed_session_cannot_be_recovered_or_overwritten(self):
        session="synthetic-finished"
        self.store.create(session,{"state":"complete","result":"pass"})
        manifest=self.store.finalize(session,{"state":"complete"})
        before=manifest.read_bytes()
        with self.assertRaises(RuntimeError):
            recover_unfinished_session(session,self.services(),self.store)
        self.assertEqual(manifest.read_bytes(),before)
        self.assertEqual(self.store.read_session(session)["state"],"complete")

    def test_existing_manifest_prevents_recovery_even_if_session_file_is_changed(self):
        session="synthetic-finished"
        folder=self.store.create(session,{"state":"complete","result":"pass"})
        manifest=self.store.finalize(session,{"state":"complete"})
        before=manifest.read_bytes()
        (folder/"session.json").write_text('{"session_id":"synthetic-finished","state":"fixture_tests"}')
        with self.assertRaises(RuntimeError):
            recover_unfinished_session(session,self.services(),self.store)
        self.assertEqual(manifest.read_bytes(),before)

    def test_recovery_only_darkens_already_controllable_output_and_never_enables_it(self):
        output = RecordingOutput()
        services = self.services(output=output)
        services.engine.enable_output_safely()
        bright = bytearray(512); bright[0:4] = bytes([100, 10, 120, 20]); bright[7] = 200
        services.engine._last_transmitted_dmx = bytes(bright)
        services.engine._has_transmitted_frame = True
        session = "session-dark"
        self.store.create(session, {"session_id": session, "state": "fixture_tests", "authorized": True})
        recover_unfinished_session(session, services, self.store)
        self.assertFalse(services.engine.state.output_enabled)
        self.assertGreaterEqual(len(output.frames), 1)
        self.assertEqual(output.frames[-1][7], 0)
        self.assertEqual(output.frames[-1][0:4], bytes([100, 10, 120, 20]))

    def make_orchestrator(self, *, output=None, cameras=None):
        services = self.services(output=output, cameras=cameras)
        services.engine.enable_output_safely()
        orchestrator = TestOrchestrator(
            PROFILE, [self.patch], services, self.store, PassRunner(),
        )
        orchestrator.preflight()
        orchestrator.authorize(TestAuthorizationScope(
            orchestrator.session_id, (self.patch.stable_instance_id,),
            allow_real_output=True,
        ))
        orchestrator._state = TestState.FIXTURE_TESTS
        orchestrator._history.append(TestState.FIXTURE_TESTS)
        return orchestrator

    def test_watchdog_detects_lost_autonomous_output_ownership(self):
        orchestrator = self.make_orchestrator()
        token = object()
        orchestrator.services.engine.acquire_test_override(token)
        with orchestrator.services.engine._lock:
            orchestrator.services.engine._output_owner = OutputOwner.NONE
        orchestrator.watchdog_tick()
        self.assertEqual(orchestrator.snapshot().state, TestState.FAILED_SAFE)
        self.assertIn("OUTPUT_OWNERSHIP_LOST", orchestrator.snapshot().errors)

    def test_watchdog_detects_unhealthy_backend(self):
        output = RecordingOutput(); output.healthy = False
        orchestrator = self.make_orchestrator(output=output)
        orchestrator.watchdog_tick()
        self.assertEqual(orchestrator.snapshot().state, TestState.FAILED_SAFE)
        self.assertIn("OUTPUT_BACKEND_UNHEALTHY", orchestrator.snapshot().errors)

    def test_watchdog_required_camera_loss_fails_safe(self):
        cameras = CameraSpy(); cameras.connected = False
        orchestrator = self.make_orchestrator(cameras=cameras)
        orchestrator.watchdog_tick()
        self.assertEqual(orchestrator.snapshot().state, TestState.FAILED_SAFE)
        self.assertIn("CAMERA_HEARTBEAT_LOST", orchestrator.snapshot().errors)

    def test_watchdog_degraded_camera_loss_records_warning_without_stopping(self):
        cameras = CameraSpy()
        cameras.status = lambda: {
            "calcam": {"connected": False},
            "kicam_left": {"connected": True, "route_state": "network_primary"},
            "kicam_right": {"connected": False},
        }
        services = self.services(cameras=cameras)
        services.engine.enable_output_safely()
        orchestrator = TestOrchestrator(PROFILE, [self.patch], services, self.store, PassRunner())
        orchestrator.preflight()
        orchestrator.authorize(TestAuthorizationScope(
            orchestrator.session_id, (self.patch.stable_instance_id,), allow_real_output=True,
        ))
        orchestrator._state = TestState.FIXTURE_TESTS
        orchestrator._history.append(TestState.FIXTURE_TESTS)
        orchestrator.watchdog_tick()
        self.assertEqual(orchestrator.snapshot().state, TestState.FIXTURE_TESTS)
        self.assertIn("CAMERA_DEGRADED", orchestrator.snapshot().errors)

    def test_watchdog_camera_provider_error_revokes_scope(self):
        cameras=CameraSpy()
        orchestrator=self.make_orchestrator(cameras=cameras)
        def unavailable():raise OSError("synthetic camera failure")
        cameras.status=unavailable
        orchestrator.watchdog_tick()
        self.assertEqual(orchestrator.snapshot().state,TestState.FAILED_SAFE)
        self.assertFalse(orchestrator.snapshot().authorized)

    def test_watchdog_report_failure_fails_safe_without_success_manifest(self):
        orchestrator = self.make_orchestrator()
        with patch.object(orchestrator.reports, "append_event", side_effect=OSError("disk full")):
            orchestrator.watchdog_tick()
        self.assertEqual(orchestrator.snapshot().state, TestState.FAILED_SAFE)
        self.assertIn("REPORT_PERSISTENCE_FAILED", orchestrator.snapshot().errors)
        self.assertFalse((self.store.root / orchestrator.session_id / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
