import tempfile
import unittest
from pathlib import Path

import numpy as np

from JoLight.autonomous_learning import AutonomousLearningExecutor
from JoLight.autonomous_learning_planner import plan_learning
from JoLight.camera_observation import CameraObservation
from JoLight.fixture_knowledge import Capability, FixtureIdentity, FixtureKnowledgeStore
from JoLight.fixture_research_integration import ResearchStep
from JoLight.kicam_transport import UnifiedFrame
from JoLight.outputs import NullOutput
import JoLight.passive_learning_research as passive_learning
from JoLight.passive_learning_research import PassiveLearningResearchBridge
from JoLight.vision_observations import CameraMetadata, FrameSample


class Cameras:
    def capture(self, *, measurement_id, session_id):
        for role, device in (("calcam", "synthetic-calcam"), ("kicam_left", "synthetic-kicam-left"),
                             ("kicam_right", "synthetic-kicam-right")):
            frame = UnifiedFrame(device, role, "2020-01-01T12:00:00Z", 1, 2,
                                 b"frame", 8, 8, transport="test", backend="fake")
            yield CameraObservation.from_frame(
                frame, observation_id=f"{measurement_id}:{role}",
                measurement_id=measurement_id, session_id=session_id,
                software_provenance="test", features={"brightness": .2})


class PassiveLearningResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "knowledge.json"
        self.identity = FixtureIdentity("Purelight", "MUVY SpotOne", "11ch", 11,
                                        "spotone_11")
        self.step = ResearchStep("dimmer-128", 8, 128, Capability.DIMMER,
                                 "Dimmer", True, None)
        self.plan = plan_learning(self.identity, None, (self.step,))

    def sample_provider(self, phase, probe, session):
        pixels = np.zeros((16, 16, 3), dtype=np.uint8)
        if phase == "sample": pixels[4:12, 4:12] = 180
        return FrameSample(pixels, phase, "2020-01-01T12:00:00Z", "synthetic-calcam", "gen-1",
                           CameraMetadata(120, 2, (1.2, 1.0, 1.1), "locked"))

    def executor(self, bridge):
        return AutonomousLearningExecutor(
            self.plan, NullOutput(), bridge, bridge.research,
            bridge.persist_candidate, Path(self.tmp.name) / "audit.json",
            software_provenance="test")

    def test_cleanup_targets_only_the_stream_whose_lock_was_attempted(self):
        class Stream:
            frame_id = 1
            def __init__(self):
                self.locks = self.restores = 0
            def lock_measurement(self):
                self.locks += 1
            def device_status(self):
                return {}  # absent metadata: reference cannot be accepted
            def enable_auto(self):
                self.restores += 1
        class Provider:
            def __init__(self):
                self.calcam = Stream()
            def _calcam_identity(self):
                return "synthetic-calcam"
        provider = Provider()
        original = provider.calcam
        sampler = passive_learning.CalCamResearchSampleProvider(provider)
        sampler.restore_auto()
        self.assertEqual(original.restores, 0)
        self.assertIsNone(sampler("reference", self.plan.probes[0], "synthetic"))
        self.assertEqual(original.locks, 1)
        provider.calcam = Stream()
        sampler.restore_auto()
        sampler.restore_auto()
        self.assertEqual(original.restores, 1)
        self.assertEqual(provider.calcam.restores, 0)

    def test_sample_provider_discards_transition_and_rejects_changed_controls(self):
        class Stream:
            frame_id = 10
            def __init__(self):
                self.status = dict(camera_ready=True, fresh_lock_required=False,
                    aec=False, agc=False, awb=False, awb_gain=False, exposure=120,
                    gain=2, mode="synthetic", width=16, height=16)
                self.boundaries = []
                self.restores = 0
            def lock_measurement(self):
                self.frame_id += 1
            def device_status(self):
                return dict(self.status)
            def read_fresh(self, *, after_frame_id, timeout):
                self.boundaries.append(after_frame_id)
                self.frame_id += 1
                bgr = np.zeros((16,16,3), dtype=np.uint8)
                bgr[..., 0] = 255
                return True, bgr, self.frame_id
            def enable_auto(self):
                self.restores += 1
        class Provider:
            calcam = Stream()
            def _calcam_identity(self):
                return "synthetic-calcam"
        provider = Provider()
        sampler = passive_learning.CalCamResearchSampleProvider(provider)
        probe = self.plan.probes[0]
        reference = sampler("reference", probe, "synthetic")
        self.assertIsNotNone(reference)
        self.assertEqual(provider.calcam.boundaries, [11,12])
        self.assertEqual(tuple(reference.pixels[0,0]), (0.,0.,1.))
        sample = sampler("sample", probe, "synthetic")
        self.assertEqual(sample.generation_id, reference.generation_id)
        self.assertEqual(sample.metadata.control_fingerprint, reference.metadata.control_fingerprint)
        provider.calcam.status["gain"] = 3
        self.assertIsNone(sampler("sample", probe, "synthetic"))
        sampler.restore_auto()
        self.assertEqual(provider.calcam.restores, 1)

    def test_synthetic_dry_run_audits_candidate_without_productive_knowledge(self):
        bridge = PassiveLearningResearchBridge(
            self.identity, Cameras(), self.sample_provider, self.path,
            profile_fingerprint="profile-1", run_id="run-1")
        run = self.executor(bridge); run.start(); audit = run.run_next()
        self.assertTrue(audit.knowledge_candidate)
        self.assertFalse(bridge.persisted)
        self.assertFalse(self.path.exists())
        self.assertTrue(audit.simulation_output)

    def test_absolute_kicam_features_are_per_camera_and_do_not_block_calcam(self):
        class Conflicting(Cameras):
            def capture(self, **kwargs):
                values = list(super().capture(**kwargs))
                object.__setattr__(values[0], "features", {"brightness": .1})
                object.__setattr__(values[1], "features", {"brightness": .8})
                object.__setattr__(values[2], "features", {"brightness": .4})
                return values
        bridge = PassiveLearningResearchBridge(
            self.identity, Conflicting(), self.sample_provider, self.path,
            profile_fingerprint="profile-1", run_id="run-conflict")
        run = self.executor(bridge); run.start(); audit = run.run_next()
        self.assertEqual(audit.corroboration_state, "unclear")
        self.assertEqual(audit.evidence["features"]["camera_metrics"]
                         ["kicam_left"]["brightness"], .8)
        self.assertTrue(audit.knowledge_candidate)

    def test_primary_calcam_error_blocks_candidate(self):
        class Broken(Cameras):
            def capture(self, **kwargs):
                values = list(super().capture(**kwargs))
                values[0] = CameraObservation.camera_error(
                    observation_id=f"{kwargs['measurement_id']}:calcam",
                    measurement_id=kwargs["measurement_id"], camera_role="calcam",
                    camera_device_id="synthetic-calcam", source_type="calcam", transport="network",
                    session_id=kwargs["session_id"], software_provenance="test", error="timeout")
                return values
        bridge = PassiveLearningResearchBridge(
            self.identity, Broken(), self.sample_provider, self.path,
            profile_fingerprint="profile-1", run_id="run-primary-error")
        run = self.executor(bridge); run.start(); audit = run.run_next()
        self.assertEqual(audit.knowledge_candidate, {})
        self.assertFalse(self.path.exists())

    def test_executor_replans_from_saved_store_and_skips_completed_probe(self):
        second = ResearchStep("color-64", 5, 64, Capability.COLOR_WHEEL,
                              "Color", True, None)
        steps = (self.step, second)
        bridge = PassiveLearningResearchBridge(
            self.identity, Cameras(), self.sample_provider, self.path,
            profile_fingerprint="profile-1", run_id="run-replan")
        initial = plan_learning(self.identity, bridge.knowledge, steps)
        run = AutonomousLearningExecutor(
            initial, NullOutput(), bridge, bridge.research, bridge.persist_candidate,
            Path(self.tmp.name) / "replan-audit.json", replan_provider=lambda: bridge.replan(steps),
            max_total_probes=2)
        first_id = run.next_probe.step.step_id
        run.start(); audit = run.run_next()
        self.assertFalse(audit.replanned_after_probe)
        self.assertEqual(run.next_probe.step.step_id, second.step_id)
        self.assertFalse(self.path.exists())

    def test_real_style_missing_metadata_is_reference_required_and_writes_nothing(self):
        bridge = PassiveLearningResearchBridge(
            self.identity, Cameras(), lambda phase, probe, session: None, self.path,
            profile_fingerprint="profile-1", run_id="run-passive")
        run = self.executor(bridge); run.start(); audit = run.run_next()
        self.assertEqual(audit.research_result["status"], "reference_required")
        self.assertEqual(audit.knowledge_candidate, {})
        self.assertFalse(bridge.persisted)
        self.assertFalse(self.path.exists())

    def test_locked_no_stimulus_frames_do_not_persist_false_candidate(self):
        def unchanged(phase, probe, session):
            pixels = np.zeros((16, 16, 3), dtype=np.uint8)
            return FrameSample(pixels, phase, "2020-01-01T12:00:00Z", "synthetic-calcam", "gen-1",
                               CameraMetadata(120, 2, None, "locked", True, "lock-1"))
        bridge = PassiveLearningResearchBridge(
            self.identity, Cameras(), unchanged, self.path,
            profile_fingerprint="profile-1", run_id="run-no-stimulus")
        run = self.executor(bridge); run.start(); audit = run.run_next()
        self.assertFalse(audit.knowledge_candidate)
        self.assertFalse(self.path.exists())

    def test_zero_dimmer_rejects_candidate_that_still_claims_emitter_on(self):
        zero=ResearchStep("dimmer-0",8,0,Capability.DIMMER,"Dimmer",True,None)
        observed=({"kind":"emitter_on_off","value":"on"},
                  {"kind":"relative_brightness","value":{"delta":-0.001}})
        matcher=getattr(passive_learning,"_candidate_matches_probe",None)
        self.assertIsNotNone(matcher)
        self.assertFalse(matcher(zero,observed))

    def test_zero_dimmer_accepts_explicit_emitter_off_evidence(self):
        zero=ResearchStep("dimmer-0",8,0,Capability.DIMMER,"Dimmer",True,None)
        matcher=getattr(passive_learning,"_candidate_matches_probe",None)
        self.assertIsNotNone(matcher)
        self.assertTrue(matcher(zero,({"kind":"emitter_on_off","value":"off"},)))

    def test_kicam_error_is_degraded_audit_but_does_not_block_primary(self):
        class Broken(Cameras):
            def capture(self, **kwargs):
                values = list(super().capture(**kwargs))
                values[1] = CameraObservation.camera_error(
                    observation_id=f"{kwargs['measurement_id']}:kicam_left",
                    measurement_id=kwargs["measurement_id"], camera_role="kicam_left",
                    camera_device_id="synthetic-kicam-left", source_type="kicam", transport="serial",
                    session_id=kwargs["session_id"], software_provenance="test", error="timeout")
                return values
        bridge = PassiveLearningResearchBridge(
            self.identity, Broken(), self.sample_provider, self.path,
            profile_fingerprint="profile-1", run_id="run-error")
        run = self.executor(bridge); run.start(); audit = run.run_next()
        self.assertTrue(audit.knowledge_candidate)
        self.assertTrue(audit.corroboration_degraded)
        self.assertIn("kicam_left", audit.evidence["camera_errors"])
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
