import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import JoLight.learning_session as learning_session_module
from JoLight.autonomous_learning_planner import plan_learning
from JoLight.fixture_knowledge import Capability, FixtureIdentity
from JoLight.fixture_research_integration import (
    Acceptance,
    ResearchProvenance,
    ResearchSample,
    ResearchStep,
    evaluate_research,
)
from JoLight.learning_session import (
    LearningSession, SessionState, SessionStoreError, basic_view,
)
from JoLight.outputs import NullOutput
from JoLight.vision_observations import Observation, ObservationKind, ObservationStatus


class LearningSessionFinalGateTests(unittest.TestCase):
    def setUp(self):
        self.identity = FixtureIdentity(
            "Purelight", "MUVY SpotOne", "11ch", 11, "spotone_11",
        )
        steps = (
            ResearchStep("dimmer", 8, 128, Capability.DIMMER, "Dimmer", True, None),
            ResearchStep("gobo", 6, 64, Capability.GOBO, "Gobo", True, None),
        )
        self.plan = plan_learning(self.identity, None, steps)

    def _validated_report(
        self, step, *, camera="camera-1", profile="profile-1",
        generation="gen-1", run="run-1", sample="sample-1",
    ):
        if step.capability is Capability.GOBO:
            kind = ObservationKind.TEXTURE
            value = {"texture_delta": 0.5}
        else:
            kind = ObservationKind.BRIGHTNESS
            value = {"delta": 0.5}
        observation = Observation(
            kind, ObservationStatus.OBSERVED, 9000,
            value, {}, (), (f"frame:{sample}",), camera, "ref-1", generation,
            "2026-09-26T06:00:00Z",
            {"exposure": 1, "gain": 1, "white_balance": [1, 1, 1], "mode": "fixed"},
        )
        report = evaluate_research(
            self.identity,
            ResearchProvenance(run, profile, "ref-1", generation, camera),
            (step,),
            (ResearchSample(sample, step.step_id, 1, Acceptance.ACCEPTED,
                            (observation,)),),
        )
        return report, report.results[0]

    @staticmethod
    def _record_accepted(session, report, result):
        session.record_result(
            result.step_id,
            outcome="accepted",
            observation_refs=tuple(result.source_ids),
            candidate=result.to_dict()["value"],
            research_result=result,
            research_report=report,
        )

    def test_directly_constructed_unsafe_plan_is_rejected(self):
        unsafe = ResearchStep(
            "reset", 11, 255, Capability.RESET_SERVICE, "Reset", True, None,
        )
        unsafe_probe = replace(self.plan.probes[0], step=unsafe)
        unsafe_plan = replace(self.plan, probes=(unsafe_probe,))
        with self.assertRaises(ValueError):
            LearningSession(unsafe_plan, NullOutput())

    def test_accepted_evidence_must_match_the_complete_planned_step(self):
        planned = self.plan.probes[0].step
        mismatched = ResearchStep(
            planned.step_id, planned.channel, planned.value, planned.capability,
            "Different semantic label", planned.executable, planned.restriction,
        )
        report, result = self._validated_report(mismatched)
        session = LearningSession(self.plan, NullOutput(), {"camera_id": "camera-1"})
        session.start()
        with self.assertRaises(ValueError):
            self._record_accepted(session, report, result)

    def test_accepted_confidence_is_evaluator_controlled(self):
        report, result = self._validated_report(self.plan.probes[0].step)
        session = LearningSession(self.plan, NullOutput(), {"camera_id": "camera-1"})
        session.start()
        self._record_accepted(session, report, result)
        self.assertEqual(session.results[0]["confidence"], result.confidence)

        other = LearningSession(self.plan, NullOutput(), {"camera_id": "camera-1"})
        other.start()
        with self.assertRaises(ValueError):
            other.record_result(
                result.step_id,
                outcome="accepted",
                observation_refs=tuple(result.source_ids),
                confidence=result.confidence - 1,
                candidate=result.to_dict()["value"],
                research_result=result,
                research_report=report,
            )

    def test_accepted_reports_are_bound_to_session_camera_and_research_context(self):
        first_report, first_result = self._validated_report(self.plan.probes[0].step)
        wrong_camera = LearningSession(
            self.plan, NullOutput(), {"camera_id": "camera-2"},
        )
        wrong_camera.start()
        with self.assertRaises(ValueError):
            self._record_accepted(wrong_camera, first_report, first_result)

        session = LearningSession(self.plan, NullOutput(), {"camera_id": "camera-1"})
        session.start()
        self._record_accepted(session, first_report, first_result)
        second_report, second_result = self._validated_report(
            self.plan.probes[1].step,
            camera="camera-1", profile="other-profile", generation="gen-1",
            run="run-1", sample="sample-2",
        )
        with self.assertRaises(ValueError):
            self._record_accepted(session, second_report, second_result)

    def test_blackout_latch_survives_public_state_tampering_and_persistence(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        session.blackout()
        session.state = SessionState.STOPPED
        session.failure = None
        payload = session._payload()
        self.assertTrue(payload["blackout_latched"])
        self.assertEqual(payload["state"], SessionState.BLACKOUT.value)
        self.assertEqual(payload["failure"], "blackout")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "session.json"
            session.save(path)
            loaded = LearningSession.load(path, self.plan, NullOutput())
        self.assertEqual(loaded.state, SessionState.BLACKOUT)
        self.assertEqual(loaded.failure, "blackout")
        with self.assertRaises(RuntimeError):
            loaded.start()

    def test_restored_accepted_results_require_original_evaluator_seal(self):
        report, result = self._validated_report(self.plan.probes[0].step)
        session = LearningSession(self.plan, NullOutput(), {"camera_id": "camera-1"})
        session.start()
        self._record_accepted(session, report, result)
        session.stop()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "session.json"
            session.save(path)
            with self.assertRaises(SessionStoreError):
                LearningSession.load(path, self.plan, NullOutput())
            loaded = LearningSession.load(
                path, self.plan, NullOutput(), research_reports=(report,),
            )
        self.assertEqual(loaded.results[0]["confidence"], result.confidence)
        context = loaded.report()["provenance"]["research_context"]
        self.assertEqual(context["camera_id"], "camera-1")
        self.assertEqual(context["profile_fingerprint"], "profile-1")

    def test_running_session_cannot_be_started_twice_and_ui_disables_start(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        self.assertFalse(basic_view(session)["controls"]["start"])
        with self.assertRaises(RuntimeError):
            session.start()

    def test_checkpoint_save_fsyncs_parent_directory(self):
        self.assertTrue(hasattr(learning_session_module, "_fsync_directory"))
        calls = []
        original = learning_session_module._fsync_directory
        learning_session_module._fsync_directory = lambda path: calls.append(Path(path))
        try:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "session.json"
                LearningSession(self.plan, NullOutput()).save(path)
                self.assertEqual(calls, [path.parent])
        finally:
            learning_session_module._fsync_directory = original


if __name__ == "__main__":
    unittest.main()
