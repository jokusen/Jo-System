import hashlib
import unittest
from dataclasses import replace
from unittest.mock import patch
from pathlib import Path

from JoLight.engine import LightingEngine
from JoLight.fixture_knowledge import Capability
from JoLight.fixtures import FixturePatch
from JoLight.outputs import NullOutput
from JoLight.test_fixture_runner import FixtureTestRunner, build_fixture_sanity_steps
from JoLight.test_models import FixtureResultStatus, TestAuthorizationScope
from JoLight.test_profiles import load_test_profile


def bind_synthetic(row,kwargs,ordinal):
    result=dict(row)
    role=result.get("camera_role","calcam")
    result.update(camera_role=role,camera_device_id=result.get("camera_device_id",f"synthetic-{role}"),
                  session_id=kwargs["session_id"],measurement_id=kwargs["measurement_id"],
                  frame_id=f"synthetic-frame-{ordinal}-{role}",quality=1.0,
                  frame_valid=result.get("result_state")=="valid")
    if result.get("result_state")=="camera_error":
        result["features"]={}
        result.setdefault("error","synthetic camera error")
    return result

class FakeCameras:
    def __init__(self, observations):
        self.observations = observations
        self.calls = 0

    def capture(self, **kwargs):
        self.calls += 1
        rows=[]
        for item in self.observations:
            copy=dict(item)
            features=dict(copy.get("features") or {})
            if kwargs["measurement_id"].endswith(":reference") and "brightness" in features:
                features["brightness"]=0.0
            copy["features"]=features
            rows.append(bind_synthetic(copy,kwargs,self.calls))
        return tuple(rows)


class FixtureRunnerTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parents[1]
        self.profile = load_test_profile(root / "JoLight" / "examples" / "lab_dry_run" / "test_profile.json")
        self.profile=replace(self.profile,cameras=replace(self.profile.cameras,required_roles=('calcam',),allow_degraded=False))
        self.patch = FixturePatch("Spot", "spotone_11", 1)

    def test_spotone_sanity_excludes_unsafe_channels_and_clamps_visible_probe(self):
        steps = build_fixture_sanity_steps(self.patch, safe_dimmer_percent=10, allow_movement=False)
        self.assertTrue(steps)
        self.assertTrue({s.channel for s in steps}.isdisjoint({7, 10, 11}))
        self.assertTrue(all(s.value <= 26 for s in steps if s.capability is Capability.DIMMER))
        movement = {Capability.PAN, Capability.PAN_FINE, Capability.TILT, Capability.TILT_FINE, Capability.MOVEMENT, Capability.MOVEMENT_SPEED}
        self.assertTrue(all(s.capability not in movement for s in steps))
    def test_hazer_is_refused_before_planning(self):
        with self.assertRaisesRegex(ValueError, "HZ-200"):
            build_fixture_sanity_steps(FixturePatch("Hazer", "hz200_2", 1), safe_dimmer_percent=10, allow_movement=False)

    def test_profile_switches_disable_movement_even_with_clearance(self):
        tests = replace(self.profile.tests, movement=False, colors=False, effects=False)
        steps = build_fixture_sanity_steps(
            self.patch, safe_dimmer_percent=10, allow_movement=True, tests=tests)
        self.assertTrue(steps)
        self.assertTrue(all(step.capability is Capability.DIMMER for step in steps))

    def test_observed_response_passes_and_no_response_is_inconclusive(self):
        engine = LightingEngine([self.patch], NullOutput())
        auth = TestAuthorizationScope("s1")
        good = FixtureTestRunner(engine, FakeCameras([
            {"camera_role": "calcam", "result_state": "valid", "frame_valid": True,
             "features": {"brightness": 1.0}}
        ])).run_fixture(self.patch, self.profile, auth)
        self.assertEqual(good.status, FixtureResultStatus.PASS)
        bad = FixtureTestRunner(engine, FakeCameras([
            {"camera_role": "calcam", "result_state": "valid", "frame_valid": True,
             "features": {"brightness": 0.0}}
        ])).run_fixture(self.patch, self.profile, auth)
        self.assertEqual(bad.status, FixtureResultStatus.INCONCLUSIVE)
        self.assertLessEqual(bad.probe_count, 4)
        self.assertEqual(bad.retry_count, bad.probe_count - 1)

    def test_degraded_camera_error_is_warn_when_profile_allows_it(self):
        cameras = replace(self.profile.cameras, required_roles=("calcam","kicam_left"), allow_degraded=True)
        profile = replace(self.profile, cameras=cameras)
        engine = LightingEngine([self.patch], NullOutput())
        result = FixtureTestRunner(engine, FakeCameras([
            {"camera_role": "calcam", "result_state": "valid", "frame_valid": True, "features": {"brightness": 1.0}},
            {"camera_role": "kicam_left", "result_state": "camera_error", "error": "offline"},
        ])).run_fixture(self.patch, profile, TestAuthorizationScope("s1"))
        self.assertEqual(result.status, FixtureResultStatus.WARN)

    def test_later_healthy_calcam_evidence_can_recover_from_capture_error(self):
        class Cameras:
            calls = 0
            def capture(self, **kwargs):
                self.calls += 1
                state = "camera_error" if self.calls == 1 else "valid"
                return (bind_synthetic({"camera_role":"calcam","result_state":state,
                         "features":{"brightness": .8 if kwargs["measurement_id"].endswith(":sample") else 0.}},kwargs,self.calls),)
        result = FixtureTestRunner(LightingEngine([self.patch], NullOutput()), Cameras()).run_fixture(
            self.patch, self.profile, TestAuthorizationScope("s1"))
        self.assertEqual(result.status, FixtureResultStatus.PASS)

    def test_revoked_scope_prevents_first_camera_capture(self):
        cameras=FakeCameras([])
        runner=FixtureTestRunner(LightingEngine([self.patch],NullOutput()),cameras,
                                 authorization_check=lambda scope:False)
        result=runner.run_fixture(self.patch,self.profile,TestAuthorizationScope("s1"))
        self.assertEqual(result.status,FixtureResultStatus.ISOLATED)
        self.assertEqual(cameras.calls,0)

    def test_release_failure_during_failed_probe_is_reported(self):
        class Adapter:
            def __init__(self,*args,**kwargs):pass
            def safe_dark(self,state):raise OSError("synthetic dark failure")
            def release(self):raise OSError("synthetic release failure")
        engine=LightingEngine([self.patch],NullOutput())
        engine.enable_output_safely()
        with patch("JoLight.test_fixture_runner.EngineResearchProbeOutput",Adapter):
            result=FixtureTestRunner(engine,FakeCameras([])).run_fixture(
                self.patch,self.profile,TestAuthorizationScope("s1",(self.patch.stable_instance_id,),allow_real_output=True))
        self.assertEqual(result.status,FixtureResultStatus.ISOLATED)
        self.assertTrue(any("release failure" in x for x in result.errors))

    def test_real_probe_uses_default_settle_and_visible_dimmer_dependency(self):
        seen = {}
        class Adapter:
            def __init__(self, engine, fixture, **kwargs):
                seen["kwargs"] = kwargs
            def safe_dark(self, state): pass
            def apply_probe(self, state): seen["probe"] = state
            def release(self): pass
        engine = LightingEngine([self.patch], NullOutput())
        engine.enable_output_safely()
        auth = TestAuthorizationScope(
            "s1", (self.patch.stable_instance_id,), allow_real_output=True)
        with patch("JoLight.test_fixture_runner.EngineResearchProbeOutput", Adapter):
            FixtureTestRunner(engine, FakeCameras([
                {"camera_role": "calcam", "result_state": "valid",
                 "features": {"brightness": 1.0}}
            ])).run_fixture(self.patch, self.profile, auth)
        self.assertNotIn("settle_seconds", seen["kwargs"])
        self.assertGreater(seen["probe"].get(8, 0), 0)

    def test_retry_reference_is_captured_only_after_safe_dark(self):
        events = []
        class Cameras:
            calls = 0
            def capture(self, **kwargs):
                events.append(("capture", kwargs["measurement_id"]))
                self.calls += 1
                # First probe is ambiguous; retry succeeds only from the dark
                # reference that the adapter establishes before capture #3.
                brightness = (0.0, 0.0, 0.0, 1.0)[self.calls - 1]
                return (bind_synthetic({"camera_role":"calcam","result_state":"valid",
                         "features":{"brightness":brightness}},kwargs,self.calls),)
        class Adapter:
            def __init__(self, *args, **kwargs): pass
            def safe_dark(self, state): events.append(("output", "safe_dark"))
            def apply_probe(self, state): events.append(("output", "probe"))
            def release(self): events.append(("output", "release"))
        engine = LightingEngine([self.patch], NullOutput())
        engine.enable_output_safely()
        auth = TestAuthorizationScope("s1", (self.patch.stable_instance_id,),
                                      allow_real_output=True)
        with patch("JoLight.test_fixture_runner.EngineResearchProbeOutput", Adapter):
            result = FixtureTestRunner(engine, Cameras()).run_fixture(
                self.patch, self.profile, auth)
        self.assertEqual(result.status, FixtureResultStatus.PASS)
        self.assertEqual(result.retry_count, 1)
        references = [index for index, event in enumerate(events)
                      if event[0] == "capture" and event[1].endswith(":reference")]
        self.assertEqual(len(references), 2)
        self.assertEqual(events[references[1] - 1], ("output", "safe_dark"))
        self.assertLess(references[1], next(index for index in range(references[1] + 1, len(events))
                                            if events[index] == ("output", "probe")))

    def test_persistent_ambiguity_stops_after_primary_plus_three_retries(self):
        profile = replace(self.profile, tests=replace(
            self.profile.tests, dimmer=True, colors=True, effects=True, movement=True))
        result = FixtureTestRunner(
            LightingEngine([self.patch], NullOutput()),
            FakeCameras([{"camera_role": "calcam", "camera_device_id": "synthetic-calcam",
                          "result_state": "valid", "frame_valid": True,
                          "quality": 1.0, "features": {"brightness": 0.0}}]),
        ).run_fixture(self.patch, profile, TestAuthorizationScope("s1", allow_pan_tilt=True))
        self.assertEqual(result.status, FixtureResultStatus.INCONCLUSIVE)
        self.assertEqual(result.probe_count, 4)
        self.assertEqual(result.retry_count, 3)
    def test_real_output_failure_is_isolated_and_safe_dark_attempted(self):
        engine = LightingEngine([self.patch], NullOutput())
        result = FixtureTestRunner(engine, FakeCameras([])).run_fixture(
            self.patch, self.profile,
            TestAuthorizationScope("s1", (self.patch.stable_instance_id,), allow_real_output=True),
        )
        self.assertEqual(result.status, FixtureResultStatus.ISOLATED)
        self.assertIsNone(engine._test_override)

    def test_patch_suspect_never_mutates_productive_patch_file(self):
        patch_path = Path(__file__).parents[1] / "JoLight" / "examples" / "lab_dry_run" / "patch.json"
        before = hashlib.sha256(patch_path.read_bytes()).hexdigest()
        engine = LightingEngine([self.patch], NullOutput())
        FixtureTestRunner(engine, FakeCameras([
            {"camera_role": "calcam", "result_state": "valid", "frame_valid": True, "features": {"brightness": 0.0}}
        ])).run_fixture(self.patch, self.profile, TestAuthorizationScope("s1"))
        after = hashlib.sha256(patch_path.read_bytes()).hexdigest()
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
