"""Integration and input-contract regressions for the detached learning package."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from JoLight.autonomous_learning_planner import PlannerPolicy, plan_learning
from JoLight.fixture_knowledge import Capability, FixtureKnowledge
from JoLight.fixture_research_integration import (
    Acceptance, ResearchError, ResearchProvenance, ResearchSample, ResearchStep,
    ResearchReport, ResultStatus, candidate_to_knowledge_evidence, evaluate_research, semantic_steps,
)
from JoLight.learning_metadata import learning_fixture_identity, learning_profile_fingerprint
from JoLight.learning_session import LearningSession, SessionState, SessionStoreError
from JoLight.outputs import NullOutput
from JoLight.vision_observations import Observation, ObservationKind, ObservationStatus


def observation(source="synthetic-frame"):
    return Observation(
        ObservationKind.BRIGHTNESS, ObservationStatus.OBSERVED, 9000,
        {"delta": .5}, {}, (), (source,), "test-camera", "test-ref",
        "test-generation", "2026-01-01T10:00:00Z",
        {"exposure": 1, "gain": 1, "white_balance": [1, 1, 1], "mode": "fixed"},
    )


class LearningPublicBundleTests(unittest.TestCase):
    def setUp(self):
        self.identity = learning_fixture_identity("spotone_11")
        self.provenance = ResearchProvenance(
            "test-run", learning_profile_fingerprint("spotone_11"),
            "test-ref", "test-generation", "test-camera",
        )
        self.step = ResearchStep("dimmer", 8, 64, Capability.DIMMER, "Dimmer")

    def test_string_discarded_is_rejected_not_accepted_candidate(self):
        with self.assertRaises(ResearchError):
            ResearchSample("discard", self.step.step_id, 1, "discarded", (observation(),), "blur")

    def test_step_rejects_text_or_fractional_channels_and_non_boolean_flag(self):
        for changes in ({"channel": "8"}, {"channel": 8.5}, {"value": True},
                        {"value": 64.5}, {"executable": "false"}):
            with self.subTest(changes=changes):
                with self.assertRaises(ResearchError):
                    replace(self.step, **changes)

    def test_provenance_rejects_none_instead_of_stringifying_it(self):
        with self.assertRaises(ResearchError):
            replace(self.provenance, expected_camera_id=None)

    def test_invalid_point_and_planner_limit_are_rejected(self):
        for values in ((True,), (64.5,), ("64",)):
            with self.subTest(values=values):
                with self.assertRaises(ResearchError):
                    semantic_steps(self.identity, values)
        for kwargs in ({"max_steps": True}, {"max_points_per_capability": 1.5}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    PlannerPolicy(**kwargs)

    def test_forged_report_cannot_create_candidate_knowledge_evidence(self):
        actual = evaluate_research(
            self.identity, self.provenance, (self.step,),
            (ResearchSample("synthetic-sample", self.step.step_id, 1, Acceptance.ACCEPTED, (observation(),)),),
        )
        forged = ResearchReport(actual.identity, actual.provenance, actual.steps, actual.results)
        self.assertIs(actual.results[0].status, ResultStatus.CANDIDATE)
        with self.assertRaises(ResearchError):
            candidate_to_knowledge_evidence(forged, forged.results[0])

    def test_duplicate_input_step_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            plan_learning(self.identity, None, (self.step, replace(self.step, value=65)))

    def test_washq_identity_matches_registered_profile(self):
        identity = learning_fixture_identity("washq_14")
        self.assertEqual((identity.manufacturer, identity.model),
                         ("Purelight", "MUVY WashQ"))

    def test_full_progress_can_persist_late_terminal_blackout_abort_or_fail(self):
        plan = plan_learning(self.identity, None, (self.step,))
        for action, expected in (("blackout", SessionState.BLACKOUT),
                                 ("abort", SessionState.ABORTED), ("fail", SessionState.ERROR)):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as folder:
                session = LearningSession(plan, NullOutput())
                session.start()
                session.record_result(self.step.step_id, outcome="unclear")
                self.assertIs(session.state, SessionState.FINISHED)
                if action == "fail":
                    session.fail("late failure")
                else:
                    getattr(session, action)()
                checkpoint = Path(folder) / "session.json"
                session.save(checkpoint)
                restored = LearningSession.load(checkpoint, plan, NullOutput())
                self.assertIs(restored.state, expected)
                self.assertEqual(restored.progress, (1, 1))
                self.assertFalse(restored.has_authority)

    def test_current_knowledge_plan_rejects_stale_profile_report_in_session_and_restore(self):
        now = "2026-01-01T10:00:00Z"
        knowledge = FixtureKnowledge(self.identity, "current-profile", "knowledge", {}, now, now)
        current_plan = plan_learning(self.identity, knowledge, (self.step,))
        old_plan = plan_learning(self.identity, None, (self.step,))
        report = evaluate_research(
            self.identity, replace(self.provenance, profile_fingerprint="old-profile"),
            (self.step,),
            (ResearchSample("synthetic-sample", self.step.step_id, 1, Acceptance.ACCEPTED, (observation(),)),),
        )
        result = report.results[0]
        kwargs = dict(outcome="accepted", observation_refs=result.source_ids,
                      research_result=result, research_report=report,
                      candidate=result.to_dict()["value"])
        current = LearningSession(current_plan, NullOutput(), starting_knowledge=knowledge)
        current.start()
        with self.assertRaises(ValueError):
            current.record_result(self.step.step_id, **kwargs)
        original = LearningSession(old_plan, NullOutput())
        original.start()
        original.record_result(self.step.step_id, **kwargs)
        with self.assertRaises(SessionStoreError):
            LearningSession._validate_results(
                original.results, current_plan, research_reports=(report,),
                research_context=original._research_context,
            )

    def test_identity_fingerprint_and_complete_offline_candidate_checkpoint(self):
        self.assertRegex(self.provenance.profile_fingerprint, r"^sha256:[0-9a-f]{64}$")
        scoped = learning_fixture_identity("spotone_11", "synthetic-unit")
        self.assertNotEqual(scoped.key, self.identity.key)
        self.assertEqual(self.provenance.profile_fingerprint, learning_profile_fingerprint("spotone_11"))
        self.assertNotEqual(self.provenance.profile_fingerprint, learning_profile_fingerprint("washq_14"))
        plan = plan_learning(self.identity, None, (self.step,))
        report = evaluate_research(
            self.identity, self.provenance, (self.step,),
            (ResearchSample("synthetic-sample", self.step.step_id, 1, Acceptance.ACCEPTED, (observation(),)),),
        )
        result = report.results[0]
        self.assertIs(result.status, ResultStatus.CANDIDATE)
        output = NullOutput()
        session = LearningSession(plan, output)
        session.start()
        session.record_result(
            self.step.step_id, outcome="accepted",
            observation_refs=result.source_ids, research_result=result, research_report=report,
            candidate=result.to_dict()["value"],
        )
        self.assertIs(session.state, SessionState.FINISHED)
        self.assertFalse(session.has_authority)
        self.assertEqual(output.last, bytes(512))
        with tempfile.TemporaryDirectory() as folder:
            checkpoint = Path(folder) / "detached-session.json"
            session.save(checkpoint)
            restored = LearningSession.load(checkpoint, plan, NullOutput(), research_reports=(report,))
            self.assertIs(restored.state, SessionState.FINISHED)
            self.assertFalse(restored.has_authority)
            self.assertEqual(restored.progress, (1, 1))
