import unittest
from dataclasses import replace

from JoLight import active_verification as selector
from JoLight import test_fixture_runner as runner
from JoLight.fixtures import FixturePatch
from JoLight.fixture_knowledge import Capability
from JoLight.fixture_research_integration import ResearchStep
from JoLight.test_models import FixtureResultStatus
from JoLight.test_profiles import parse_test_profile


def profile(degraded=False):
    return parse_test_profile({"schema":"jolight.test-profile/v1","profile_id":"synthetic",
      "version":1,"fixtures":{"include":"all","exclude_profiles":["hz200_2"]},
      "cameras":{"required_roles":["calcam","kicam_left"],"allow_degraded":degraded},
      "output":{"backend":"configured"},"safety":{"safe_dimmer_percent":10},
      "power":{"backend":"none"}})


def step(name,capability,**kwargs):
    return ResearchStep(name,1,10,capability,name,**kwargs)


def pair(probe, *, start=0.1, end=0.4, roles=("calcam","kicam_left"), index=0):
    def observation(role,phase,level):
        return {"session_id":"synthetic-session","measurement_id":f"{probe.step_id}:{phase}",
                "frame_id":f"frame-{index}-{role}-{phase}","camera_device_id":f"synthetic-{role}",
                "camera_role":role,"result_state":"valid","frame_valid":True,"quality":1.0,
                "features":{"brightness":level}}
    return {"step_id":probe.step_id, "before":[observation(r,"reference",start) for r in roles],
            "after":[observation(r,"sample",end) for r in roles]}


class SelectionTests(unittest.TestCase):
    def test_preference_and_no_repeats(self):
        steps=(step("move",Capability.PAN),step("fx",Capability.GOBO),
               step("color",Capability.RGB),step("dim",Capability.DIMMER))
        used=set(); selected=[]
        while (item:=selector.select_next_probe(steps,used,allow_movement=True)) is not None:
            selected.append(item.step_id);used.add(item.step_id)
        self.assertEqual(selected,["dim","color","fx","move"])

    def test_movement_default_and_restriction(self):
        self.assertIsNone(selector.select_next_probe([step("move",Capability.TILT)],()))
        self.assertIsNone(selector.select_next_probe([step("restricted",Capability.DIMMER,restriction="unsafe")],()))
        with self.assertRaises(ValueError):
            selector.select_next_probe([step("move",Capability.TILT)],(),allow_movement="yes")


class OfflineRunnerTests(unittest.TestCase):
    def setUp(self):
        self.patch=FixturePatch("synthetic-spot","spotone_11",1)
        self.profile=profile()
        self.steps=runner.build_fixture_sanity_steps(self.patch,safe_dimmer_percent=10,allow_movement=False,
                                                    tests=self.profile.tests)
        self.first=selector.select_next_probe(self.steps,())

    def replay(self,pairs,p=None):
        return runner.replay_fixture(self.patch,p or self.profile,"synthetic-session",pairs)

    def test_original_sanity_excludes_unsafe_and_movement(self):
        self.assertTrue(self.steps)
        self.assertTrue({s.channel for s in self.steps}.isdisjoint({7,10,11}))
        self.assertTrue(all(s.value<=26 for s in self.steps if s.capability is Capability.DIMMER))
        self.assertTrue(all(s.capability not in {Capability.PAN,Capability.TILT,Capability.PAN_FINE,
                                                  Capability.TILT_FINE,Capability.MOVEMENT_SPEED,Capability.MOVEMENT}
                            for s in self.steps))
        with self.assertRaises(ValueError):
            runner.build_fixture_sanity_steps(FixturePatch("synthetic-haze","hz200_2",1),
                                              safe_dimmer_percent=10,allow_movement=False)

    def test_profile_switches_disable_movements_and_colors(self):
        tests=replace(self.profile.tests,movement=False,colors=False,effects=False)
        steps=runner.build_fixture_sanity_steps(self.patch,safe_dimmer_percent=10,allow_movement=True,tests=tests)
        self.assertTrue(steps)
        self.assertTrue(all(s.capability is Capability.DIMMER for s in steps))

    def test_supported_and_contradicted_are_only_simulated(self):
        good=self.replay([pair(self.first)])
        bad=self.replay([pair(self.first,start=0.6,end=0.1)])
        self.assertEqual(good.status,FixtureResultStatus.PASS)
        self.assertEqual(bad.status,FixtureResultStatus.FAIL)
        self.assertEqual(good.probe_count,1)
        self.assertFalse(good.hardware_verified)
        self.assertFalse(good.output_enabled)
        self.assertFalse(good.execution_authorized)

    def test_missing_required_role_not_pass(self):
        only=[pair(self.first,roles=("calcam",))]
        self.assertEqual(self.replay(only).status,FixtureResultStatus.INCONCLUSIVE)
        self.assertEqual(self.replay(only,profile(True)).status,FixtureResultStatus.WARN)

    def test_four_attempt_limit_and_no_repeats(self):
        used=set(); pairs=[]
        steps=runner.build_fixture_sanity_steps(self.patch,safe_dimmer_percent=10,allow_movement=True,tests=self.profile.tests)
        for i in range(4):
            probe=selector.select_next_probe(steps,used,allow_movement=True)
            self.assertIsNotNone(probe)
            used.add(probe.step_id);pairs.append(pair(probe,end=0.1,index=i))
        result=runner.replay_fixture(self.patch,self.profile,'synthetic-session',pairs,allow_movement=True)
        self.assertEqual((result.status,result.probe_count,result.retry_count),
                         (FixtureResultStatus.INCONCLUSIVE,4,3))
        with self.assertRaises(ValueError):
            self.replay(pairs+[pairs[0]])

    def test_one_unresolved_then_distinct_success(self):
        next_probe=selector.select_next_probe(self.steps,{self.first.step_id})
        result=self.replay([pair(self.first,end=0.1),pair(next_probe,index=1)])
        self.assertEqual((result.status,result.probe_count,result.retry_count),(FixtureResultStatus.PASS,2,1))

    def test_stale_foreign_duplicate_or_nonfinite_inputs_do_not_pass(self):
        for key,value in [("session_id","other"),("measurement_id","wrong"),("quality",float("nan")),
                          ("frame_id","frame-0-calcam-reference"),("camera_device_id","synthetic-kicam_left"),
                          ("features",{"brightness":"1"})]:
            with self.subTest(key=key):
                item=pair(self.first);item["after"][0][key]=value
                with self.assertRaises(ValueError):
                    self.replay([item])
        item=pair(self.first);item["step_id"]="other"
        with self.assertRaises(ValueError):
            self.replay([item])

    def test_unavailable_measurements_are_not_synthetic_zero(self):
        item=pair(self.first);item["after"][1].update(result_state="camera_error",frame_valid=False,
                                                   features={},error="offline")
        self.assertEqual(self.replay([item]).status,FixtureResultStatus.INCONCLUSIVE)
        self.assertEqual(self.replay([item],profile(True)).status,FixtureResultStatus.WARN)

    def test_empty_or_excluded_does_not_pass(self):
        self.assertEqual(self.replay([]).status,FixtureResultStatus.INCONCLUSIVE)
        haze=runner.replay_fixture(FixturePatch("synthetic-haze","hz200_2",1),self.profile,"synthetic-session",[])
        self.assertEqual(haze.status,FixtureResultStatus.SKIPPED)
