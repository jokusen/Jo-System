"""End-to-end simulation of the current original local orchestrator."""
import tempfile
import unittest
from pathlib import Path

from JoLight.engine import LightingEngine
from JoLight.fixtures import load_patch
from JoLight.outputs import NullOutput
from JoLight.test_profiles import load_test_profile, resolve_profile_fixtures
from JoLight.test_reporting import TestReportStore
from JoLight.test_models import BuildIdentity, TestAuthorizationScope, TestState, TestResultLevel
from JoLight.test_runtime_services import TestRuntimeServices
from JoLight.test_fixture_runner import FixtureTestRunner
from JoLight.test_orchestrator import TestOrchestrator
from JoLight.test_dry_runtime import DryRunCameraService, _dry_run_group_runner, _dry_run_learning_runner
from JoLight.lab_control import report_session, compare_sessions

ROOT=Path(__file__).parents[1]/"JoLight"/"examples"/"lab_dry_run"

class DryRuntimeTests(unittest.TestCase):
    def execute(self,store,profile,patches,control=None):
        output=NullOutput()
        engine=LightingEngine(patches,output)
        engine.enable_output_safely()
        cameras=DryRunCameraService()
        services=TestRuntimeServices(engine,cameras,None,None,"null",BuildIdentity("synthetic-test","a"*40))
        runner=FixtureTestRunner(engine,cameras)
        orchestrator=TestOrchestrator(profile,patches,services,store,runner,
            group_runner=_dry_run_group_runner,learning_runner=_dry_run_learning_runner,
            control_poll=control)
        self.assertEqual(orchestrator.preflight().state,TestState.WAIT_FOR_SESSION_AUTH)
        selected=resolve_profile_fixtures(profile,patches)
        orchestrator.authorize(TestAuthorizationScope(orchestrator.session_id,tuple(p.stable_instance_id for p in selected)))
        result=orchestrator.run()
        cameras.close()
        self.assertFalse(result.authorized)
        self.assertFalse(engine.state.output_enabled)
        self.assertEqual(output.last,bytes(512))
        self.assertFalse(engine.has_transmitted_frame)
        return result

    def test_synthetic_reference_discards_first_frame_but_stays_dark(self):
        import numpy as np
        camera=DryRunCameraService()
        camera.connect()
        camera.calcam.lock_measurement()
        frames=[]
        for _ in range(3):
            ok,frame,_=camera.calcam.read_fresh(after_frame_id=camera.calcam.frame_id,timeout=.1)
            self.assertTrue(ok)
            frames.append(frame)
        self.assertFalse(np.any(frames[0]))
        self.assertFalse(np.any(frames[1]))
        self.assertTrue(np.any(frames[2]))

    def test_watchdog_abort_during_learning_never_starts_an_extra_probe_or_fixture(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        class Executor:
            plan=SimpleNamespace(probes=(1,))
            next_probe=1
            state="prepared"
            calls=0
            def start(self):self.state="running"
            def abort(self):self.state="aborted"
            def run_next(self):
                self.calls+=1
                self.next_probe=None
                return None
        profile=load_test_profile(ROOT/"test_profile.json")
        patches=load_patch(str(ROOT/"patch.json"))
        executor=Executor()
        with tempfile.TemporaryDirectory() as td:
            state=[TestState.AUTONOMOUS_LEARNING]
            orchestrator=SimpleNamespace(profile=profile,patches=patches,reports=TestReportStore(td),
                session_id="synthetic",services=SimpleNamespace(cameras=DryRunCameraService(),
                    build_identity=BuildIdentity("synthetic-test","a"*40)),
                snapshot=lambda:SimpleNamespace(state=state[0]),
                watchdog_tick=lambda:state.__setitem__(0,TestState.ABORTED))
            with patch("JoLight.test_dry_runtime.build_autonomous_learning_executor",return_value=executor) as factory:
                _dry_run_learning_runner(orchestrator)
            self.assertEqual(factory.call_count,1)
            self.assertEqual(executor.calls,0)
            self.assertEqual(executor.state,"aborted")

    def test_reused_fixture_runner_is_bound_to_each_new_session(self):
        profile=load_test_profile(ROOT/"test_profile.json")
        patches=load_patch(str(ROOT/"patch.json"))
        engine=LightingEngine(patches,NullOutput())
        cameras=DryRunCameraService()
        runner=FixtureTestRunner(engine,cameras)
        services=TestRuntimeServices(engine,cameras,None,None,"null",BuildIdentity("synthetic-test","a"*40))
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            for _ in range(2):
                engine.enable_output_safely()
                orches=TestOrchestrator(profile,patches,services,store,runner,
                    group_runner=_dry_run_group_runner,learning_runner=_dry_run_learning_runner)
                orches.preflight()
                orches.authorize(TestAuthorizationScope(orches.session_id,
                    tuple(p.stable_instance_id for p in resolve_profile_fixtures(profile,patches))))
                result=orches.run()
                self.assertEqual(result.result,TestResultLevel.PASS)
            self.assertIsNone(runner.authorization_check)

    def test_caller_authorization_check_is_preserved_and_consulted(self):
        profile=load_test_profile(ROOT/"test_profile.json")
        patches=load_patch(str(ROOT/"patch.json"))
        engine=LightingEngine(patches,NullOutput());engine.enable_output_safely()
        cameras=DryRunCameraService()
        consulted=[]
        def check(scope):
            consulted.append(scope.session_id)
            return True
        runner=FixtureTestRunner(engine,cameras,authorization_check=check)
        services=TestRuntimeServices(engine,cameras,None,None,"null",BuildIdentity("synthetic-test","a"*40))
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            orches=TestOrchestrator(profile,patches,services,store,runner,
                group_runner=_dry_run_group_runner,learning_runner=_dry_run_learning_runner)
            orches.preflight()
            orches.authorize(TestAuthorizationScope(orches.session_id,
                tuple(p.stable_instance_id for p in resolve_profile_fixtures(profile,patches))))
            self.assertEqual(orches.run().result,TestResultLevel.PASS)
            self.assertTrue(consulted)
            self.assertEqual(set(consulted),{orches.session_id})
            self.assertIs(runner.authorization_check,check)

    def test_two_full_synthetic_runs_have_manifested_comparable_learning_artifacts(self):
        profile=load_test_profile(ROOT/"test_profile.json")
        patches=load_patch(str(ROOT/"patch.json"))
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            first=self.execute(store,profile,patches)
            second=self.execute(store,profile,patches)
            self.assertEqual(first.state,TestState.COMPLETE)
            self.assertEqual(first.result,TestResultLevel.PASS)
            self.assertEqual(len(first.fixture_results),2)
            result=report_session(store,first.session_id)
            self.assertTrue(any("latest-audit.json" in item["path"] for item in result["artifacts"]))
            self.assertTrue(compare_sessions(store,[first.session_id,second.session_id])["consistent"])

if __name__=="__main__":
    unittest.main()
