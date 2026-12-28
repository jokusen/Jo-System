import json
from dataclasses import replace
import tempfile
import unittest
from pathlib import Path

from JoLight.learning_session import LEARNING_SOURCE_VERSION as __version__
from JoLight.autonomous_learning_planner import PlannerPolicy, plan_learning
from JoLight.fixture_knowledge import (
    Capability, Evidence, FixtureIdentity, FixtureKnowledge, KnowledgeFact, KnowledgeState,
)
from JoLight.fixture_research_integration import (
    Acceptance, ResearchProvenance, ResearchReport, ResearchResult, ResearchSample,
    ResearchStep, ResultStatus, evaluate_research,
)
from JoLight.learning_session import (
    LearningSession, SessionState, SessionStoreError, _digest, basic_view, expert_view,
)
from JoLight.outputs import NullOutput
from JoLight.vision_observations import Observation, ObservationKind, ObservationStatus


class LearningSessionTests(unittest.TestCase):
    def setUp(self):
        self.identity = FixtureIdentity(
            "Purelight", "MUVY SpotOne", "11ch", 11, "spotone_11",
        )
        steps = (
            ResearchStep("dimmer", 8, 128, Capability.DIMMER, "Dimmer", True, None),
            ResearchStep("gobo", 6, 64, Capability.GOBO, "Gobo", True, None),
        )
        self.plan = plan_learning(self.identity, None, steps)

    def _checkpoint(self, session):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "session.json"
        session.save(path)
        return path

    def _validated_result(self):
        step = self.plan.probes[0].step
        observation = Observation(
            ObservationKind.BRIGHTNESS, ObservationStatus.OBSERVED, 9000,
            {"delta": .5}, {}, (), ("frame:1",), "camera-1", "ref-1", "gen-1",
            "2026-09-24T12:00:00Z",
            {"exposure": 1, "gain": 1, "white_balance": [1, 1, 1], "mode": "fixed"},
        )
        report = evaluate_research(
            self.identity,
            ResearchProvenance("run-1", "profile", "ref-1", "gen-1", "camera-1"),
            (step,),
            (ResearchSample("sample-1", step.step_id, 1, Acceptance.ACCEPTED,
                            (observation,)),),
        )
        return report, report.results[0]

    @staticmethod
    def _resign(path, mutate):
        envelope = json.loads(path.read_text(encoding="utf-8"))
        mutate(envelope["payload"])
        envelope["checksum"] = _digest(envelope["payload"])
        path.write_text(json.dumps(envelope), encoding="utf-8")

    def test_explicit_start_exact_null_output_and_backend_is_immutable(self):
        output = NullOutput()
        session = LearningSession(self.plan, output)
        self.assertFalse(session.has_authority)
        self.assertEqual(output.last, bytes(512))
        with self.assertRaises(AttributeError):
            session.output = object()  # type: ignore[assignment]
        session.start()
        self.assertTrue(session.has_authority)
        with self.assertRaises(TypeError):
            LearningSession(self.plan, object())  # type: ignore[arg-type]

    def test_stop_abort_blackout_and_error_revoke_authority(self):
        for action, state in (
            (lambda value: value.stop(), SessionState.STOPPED),
            (lambda value: value.abort(), SessionState.ABORTED),
            (lambda value: value.blackout(), SessionState.BLACKOUT),
            (lambda value: value.fail("camera"), SessionState.ERROR),
        ):
            session = LearningSession(self.plan, NullOutput())
            session.start()
            action(session)
            self.assertFalse(session.has_authority)
            self.assertEqual(session.state, state)

    def test_blackout_is_absorbing(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        session.blackout()
        session.state = SessionState.STOPPED
        with self.assertRaises(RuntimeError):
            session.start()
        session.state = SessionState.BLACKOUT
        session.fail("late camera callback")
        session.abort("late operator callback")
        self.assertEqual(session.state, SessionState.BLACKOUT)
        self.assertEqual(session.failure, "blackout")
        with self.assertRaises(RuntimeError):
            session.start()

    def test_running_checkpoint_restores_as_terminal_interruption(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        loaded = LearningSession.load(self._checkpoint(session), self.plan, NullOutput())
        self.assertEqual(loaded.state, SessionState.INTERRUPTED)
        self.assertEqual(loaded.failure, "unclean_running_checkpoint")
        self.assertFalse(loaded.has_authority)
        with self.assertRaises(RuntimeError):
            loaded.start()

    def test_resume_provenance_survives_explicit_restart_and_resave(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        session.stop()
        loaded = LearningSession.load(self._checkpoint(session), self.plan, NullOutput())
        loaded.start()
        self.assertTrue(loaded.restored)
        self.assertEqual(loaded.resume_count, 1)
        again = LearningSession.load(self._checkpoint(loaded), self.plan, NullOutput())
        provenance = again.report()["provenance"]["resume"]
        self.assertTrue(provenance["restored"])
        self.assertEqual(provenance["resume_count"], 1)
        self.assertEqual(provenance["restored_from_state"], "running")

    def test_starting_knowledge_snapshot_is_restored_and_validated(self):
        knowledge = FixtureKnowledge(self.identity, "profile", "algorithm")
        knowledge.record_observation(
            "dimmer", Capability.DIMMER,
            Evidence("camera", True, 9000, visually_confirmed=True),
        )
        plan = plan_learning(self.identity, knowledge, ())
        session = LearningSession(plan, NullOutput(), starting_knowledge=knowledge)
        with self.assertRaises(SessionStoreError):
            LearningSession.load(self._checkpoint(session), plan, NullOutput())
        loaded = LearningSession.load(
            self._checkpoint(session), plan, NullOutput(), starting_knowledge=knowledge,
        )
        self.assertEqual(loaded.report()["starting_knowledge"], session.report()["starting_knowledge"])
        path = self._checkpoint(session)
        self._resign(path, lambda payload: payload["starting_knowledge"].update(
            {"profile_fingerprint": "wrong"},
        ))
        with self.assertRaises(SessionStoreError):
            LearningSession.load(path, plan, NullOutput())

        mismatched = FixtureKnowledge(self.identity, "other-profile", "other-algorithm")
        with self.assertRaises(ValueError):
            LearningSession(plan, NullOutput(), starting_knowledge=mismatched)

    def test_checkpoint_semantics_fail_closed(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        session.record_result("dimmer", outcome="unclear", observation_refs=("frame:1",))
        mutations = (
            lambda payload: payload["results"][0].update({"step_id": "gobo"}),
            lambda payload: payload.update({"state": "finished"}),
            lambda payload: payload["resume"].update({"resume_requires_explicit_start": False}),
            lambda payload: payload["results"][0].update({"confidence": True}),
        )
        for mutate in mutations:
            path = self._checkpoint(session)
            self._resign(path, mutate)
            with self.assertRaises(SessionStoreError):
                LearningSession.load(path, self.plan, NullOutput())

    def test_candidates_require_accepted_camera_observations(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        with self.assertRaises(ValueError):
            session.record_result(
                "dimmer", outcome="accepted", observation_refs=("anything",),
                candidate={"capability": "dimmer"},
            )

        research_result = ResearchResult(
            "sample-1", "dimmer", 1, ResultStatus.CANDIDATE, 128, 9000,
            ("frame:1",), (), None, None, None,
        )
        with self.assertRaises(ValueError):
            session.record_result(
                "dimmer", outcome="accepted", observation_refs=("frame:1",),
                candidate={"capability": "dimmer"}, research_result=research_result,
                research_report=ResearchReport(self.identity, ResearchProvenance(
                    "run", "profile", "ref", "gen", "camera"),
                    (self.plan.probes[0].step,), (research_result,)),
            )

        report, research_result = self._validated_result()
        with self.assertRaises(ValueError):
            session.record_result(
                "dimmer", outcome="accepted", observation_refs=("frame:1",),
                candidate={"capability": "dimmer"}, research_result=research_result,
                research_report=report,
            )
        session.record_result(
            "dimmer", outcome="accepted", observation_refs=("frame:1",),
            candidate={"delta": .5}, research_result=research_result,
            research_report=report,
        )
        self.assertEqual(session.results[0]["candidate"], {"delta": .5})
        self.assertEqual(session.results[0]["candidate_provenance"], research_result.to_dict())

    def test_unsuccessful_results_are_unresolved_and_not_coverage(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        session.record_result("dimmer", outcome="unclear")
        report = session.report()
        self.assertEqual(report["coverage"]["completed_step_ids"], [])
        self.assertEqual(report["progress"]["successful"], 0)
        self.assertTrue(any(gap.get("step_id") == "dimmer" for gap in report["remaining_gaps"]))

    def test_confidence_requires_integer_basis_points(self):
        for invalid in (True, 0.9, -1, 10_001):
            session = LearningSession(self.plan, NullOutput())
            session.start()
            with self.assertRaises((TypeError, ValueError)):
                session.record_result("dimmer", outcome="unclear", confidence=invalid)
        session = LearningSession(self.plan, NullOutput())
        session.start()
        session.record_result("dimmer", outcome="unclear", confidence=9000)
        self.assertEqual(session.results[0]["confidence"], 9000)

    def test_report_and_checkpoint_snapshots_are_detached(self):
        session = LearningSession(self.plan, NullOutput(), {"camera": "stored"})
        session.start()
        session.record_result(
            "dimmer", outcome="unclear", observation_refs=("frame:1",),
            metrics={"mean": 10},
        )
        report = session.report()
        report["results"][0]["metrics"]["mean"] = 99
        report["camera"]["camera"] = "changed"
        payload = session._payload()
        payload["results"][0]["metrics"]["mean"] = 100
        self.assertEqual(session.results[0]["metrics"]["mean"], 10)
        self.assertEqual(session.camera_identity["camera"], "stored")

    def test_ready_checkpoint_with_result_prefix_fails_closed(self):
        session = LearningSession(self.plan, NullOutput())
        session.start()
        session.record_result("dimmer", outcome="unclear")
        path = self._checkpoint(session)
        self._resign(path, lambda payload: payload.update({"state": "ready"}))
        with self.assertRaises(SessionStoreError):
            LearningSession.load(path, self.plan, NullOutput())

    def test_constructor_rejects_ready_progress_and_plan_is_immutable(self):
        result = {
            "step_id": "dimmer", "outcome": "unclear", "observation_refs": [],
            "evidence_refs": [], "confidence": None, "metrics": {},
            "discarded_samples": [], "candidate": {}, "candidate_only": True,
            "candidate_provenance": None,
        }
        with self.assertRaises(SessionStoreError):
            LearningSession(self.plan, NullOutput(), results=[result])
        session = LearningSession(self.plan, NullOutput())
        with self.assertRaises(AttributeError):
            session.plan = self.plan

    def test_resumable_checkpoint_rejects_failure_reason(self):
        path = self._checkpoint(LearningSession(self.plan, NullOutput()))
        self._resign(path, lambda payload: payload.update(
            {"state": "stopped", "failure": "blackout"},
        ))
        with self.assertRaises(SessionStoreError):
            LearningSession.load(path, self.plan, NullOutput())

    def test_duplicate_step_ids_are_rejected(self):
        duplicate_steps = (
            ResearchStep("duplicate", 8, 64, Capability.DIMMER, "Dimmer", True, None),
            ResearchStep("duplicate", 8, 128, Capability.DIMMER, "Dimmer", True, None),
        )
        with self.assertRaises(ValueError):
            plan_learning(self.identity, None, duplicate_steps)
        # A caller could construct a plan without using the planner; preserve
        # the session's independent guard as well.
        first, second = self.plan.probes
        plan = replace(self.plan, probes=(first, replace(second, step=replace(
            second.step, step_id=first.step.step_id))))
        with self.assertRaises(ValueError):
            LearningSession(plan, NullOutput())

    def test_zero_probe_plan_never_grants_authority(self):
        plan = plan_learning(self.identity, None, (), PlannerPolicy(max_steps=0))
        session = LearningSession(plan, NullOutput())
        session.start()
        self.assertFalse(session.has_authority)
        self.assertEqual(session.state, SessionState.FINISHED)
        self.assertFalse(basic_view(session)["controls"]["start"])

    def test_report_provenance_and_views_surface_all_gaps(self):
        knowledge = FixtureKnowledge(self.identity, "profile", "algorithm")
        for index, state in enumerate((KnowledgeState.UNKNOWN, KnowledgeState.SUSPECTED,
                                       KnowledgeState.CONFLICTING, KnowledgeState.STALE)):
            key = f"fact-{index}"
            knowledge.facts[key] = KnowledgeFact(
                key, Capability.DIMMER.value, state=state,
                profile_fingerprint="profile", algorithm_fingerprint="algorithm",
            )
        plan = plan_learning(self.identity, knowledge, ())
        session = LearningSession(plan, NullOutput(), starting_knowledge=knowledge)
        report = session.report()
        self.assertEqual(report["provenance"]["jolight_version"], __version__)
        basic = basic_view(session)
        self.assertEqual(set(basic["uncertain_findings"]),
                         {"unknown", "suspected", "conflicting", "stale"})
        self.assertTrue(basic["open_capabilities"])
        expert = expert_view(session)
        for key in ("raw_metrics", "channel_ranges", "references", "camera_state",
                    "test_reasons", "discarded_samples", "conflicts", "stale"):
            self.assertIn(key, expert)

    def test_corrupt_checksum_fails_closed(self):
        path = self._checkpoint(LearningSession(self.plan, NullOutput()))
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["payload"]["state"] = "finished"
        path.write_text(json.dumps(envelope), encoding="utf-8")
        with self.assertRaises(SessionStoreError):
            LearningSession.load(path, self.plan, NullOutput())


if __name__ == "__main__":
    unittest.main()
