import json
import unittest
from dataclasses import replace

from JoLight.fixture_knowledge import (SCHEMA_VERSION as KNOWLEDGE_SCHEMA_VERSION, Capability,
                                      FixtureIdentity, KnowledgeFact, KnowledgeState,
                                      FixtureKnowledgeStore, ChannelRange)
from JoLight.fixture_research_integration import (
    Acceptance, ResearchError, ResearchProvenance, ResearchSample, ResearchStep,
    ResultStatus, candidate_to_knowledge_evidence, evaluate_research, semantic_steps,
)
from JoLight.vision_observations import (ALGORITHM_ID as VISION_ALGORITHM_ID,
                                        Observation, ObservationKind, ObservationStatus)


def obs(kind, status=ObservationStatus.OBSERVED, value=None, *, confidence=8000,
        source="sample", reference="ref-1", generation="gen-1", reasons=(),
        camera="camera-1", metrics=None, observed_at="2026-09-17T12:00:00Z",
        schema_version=1, algorithm_id=VISION_ALGORITHM_ID):
    return Observation(kind, status, confidence, value, metrics or {}, reasons, ("ref-source", source),
                       camera, reference, generation, observed_at,
                       {"exposure": 1, "gain": 1, "white_balance": [1, 1, 1], "mode": "fixed"},
                       schema_version, algorithm_id)


class FixtureResearchIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.identity = FixtureIdentity("Purelight", "MUVY SpotOne", "11ch", 11, "spotone_11")
        self.provenance = ResearchProvenance("run-1", "profile-sha", "ref-1", "gen-1", "camera-1")
        self.step = ResearchStep("dimmer-64", 8, 64, Capability.DIMMER, "Dimmer")

    def report(self, samples, steps=None):
        return evaluate_research(self.identity, self.provenance, steps or (self.step,), samples)

    def test_spotone_plan_covers_all_channels_and_restricts_dangerous_semantics(self):
        steps = semantic_steps(self.identity, (0,))
        self.assertEqual({step.channel for step in steps}, set(range(1, 12)))
        by_channel = {step.channel: step for step in steps}
        self.assertTrue(by_channel[8].executable)
        for channel in (7, 10, 11):
            self.assertFalse(by_channel[channel].executable)
            self.assertEqual(by_channel[channel].restriction, "normal_first_pass_restricted")

    def test_mixed_semantic_ranges_restrict_only_unsafe_values(self):
        superfly = FixtureIdentity("x", "Superfly", "5ch", 5, "superfly_5")
        sf = {(step.channel, step.value): step for step in semantic_steps(superfly, (64, 255))}
        self.assertTrue(sf[2, 64].executable)
        self.assertFalse(sf[2, 255].executable)
        crown = FixtureIdentity("x", "Crown FX", "22ch", 22, "crownfx_22")
        cr = {(step.channel, step.value): step for step in semantic_steps(crown, (64, 255))}
        self.assertTrue(cr[22, 64].executable)
        self.assertFalse(cr[22, 255].executable)

    def test_synthesized_unknown_hints_are_always_restricted(self):
        identities = (
            FixtureIdentity("x", "Unknown", "2ch", 2),
            FixtureIdentity("x", "Unknown", "2ch", 2, "not-a-profile"),
            FixtureIdentity("x", "Superfly", "6ch", 6, "superfly_5"),
        )
        for identity in identities:
            with self.subTest(profile=identity.profile_id):
                unknown_steps = [step for step in semantic_steps(identity, (0, 128, 255))
                                 if step.label.startswith("Kanal")]
                self.assertTrue(unknown_steps)
                self.assertTrue(all(not step.executable for step in unknown_steps))
                self.assertEqual({step.restriction for step in unknown_steps},
                                 {"normal_first_pass_restricted"})

    def test_accepted_observation_is_candidate_with_complete_provenance(self):
        report = self.report((ResearchSample("s1", self.step.step_id, 1, Acceptance.ACCEPTED,
                                             (obs(ObservationKind.BRIGHTNESS, value={"delta": .4}),)),))
        result = report.results[0]
        self.assertEqual(result.status, ResultStatus.CANDIDATE)
        self.assertTrue(result.candidate_only)
        self.assertEqual(result.source_ids, ("ref-source", "sample"))
        self.assertEqual((result.reference_id, result.generation_id), ("ref-1", "gen-1"))

    def test_discarded_retry_is_excluded_and_final_retry_counted_once(self):
        discarded = ResearchSample("bad", self.step.step_id, 1, Acceptance.DISCARDED, (), "blurred")
        accepted = ResearchSample("good", self.step.step_id, 2, Acceptance.ACCEPTED,
                                  (obs(ObservationKind.BRIGHTNESS, value={"delta": .6}),))
        report = self.report((accepted, discarded))
        self.assertEqual([item.status for item in report.results], [ResultStatus.DISCARDED, ResultStatus.CANDIDATE])
        self.assertEqual(report.completeness, (1, 1))
        self.assertEqual(report.summary()["dimmer_response"]["points"], [[64, .6]])
        self.assertEqual(report.summary()["candidate_boundaries"], {"8": [64, 64]})
        self.assertEqual(candidate_to_knowledge_evidence(report, report.results[1]).coverage.tested_points, (64,))
        with self.assertRaisesRegex(ResearchError, "unique"):
            self.report((accepted, accepted))

    def test_invalid_stale_and_camera_drift_fail_closed(self):
        cases = (
            obs(ObservationKind.BRIGHTNESS, ObservationStatus.INVALID_REFERENCE, reasons=("reconnected",)),
            obs(ObservationKind.BRIGHTNESS, value={"delta": .3}, generation="old"),
            obs(ObservationKind.BRIGHTNESS, ObservationStatus.UNCLEAR, reasons=("exposure_drift",)),
        )
        for index, observation in enumerate(cases):
            with self.subTest(index=index):
                result = self.report((ResearchSample(f"s{index}", self.step.step_id, 1,
                                      Acceptance.ACCEPTED, (observation,)),)).results[0]
                self.assertEqual(result.status, ResultStatus.REFERENCE_REQUIRED)

    def test_camera_identity_and_vision_contract_fail_closed(self):
        cases = (
            (obs(ObservationKind.BRIGHTNESS, value={"delta": .2}, camera="other"),),
            (obs(ObservationKind.BRIGHTNESS, value={"delta": .2}),
             obs(ObservationKind.EMITTER, value="on", camera="other")),
            (obs(ObservationKind.BRIGHTNESS, value={"delta": .2}, schema_version=999),),
        )
        for index, observations in enumerate(cases):
            result = self.report((ResearchSample(f"camera-{index}", self.step.step_id, 1,
                                  Acceptance.ACCEPTED, observations),)).results[0]
            self.assertEqual(result.status, ResultStatus.REFERENCE_REQUIRED)

    def test_caller_cannot_make_a_stale_vision_algorithm_current(self):
        stale = "jolight.vision-observations.p0/stale"
        self.provenance = replace(self.provenance, vision_algorithm_id=stale)
        observation = obs(ObservationKind.BRIGHTNESS, value={"delta": .2}, algorithm_id=stale)
        result = self.report((ResearchSample("stale-algorithm", self.step.step_id, 1,
                              Acceptance.ACCEPTED, (observation,)),)).results[0]
        self.assertEqual(result.status, ResultStatus.REFERENCE_REQUIRED)
        self.assertIn("vision_algorithm_mismatch", result.reason_codes)

    def test_explicit_restriction_is_honored_even_when_executable_flag_is_true(self):
        step = replace(self.step, restriction="operator_blocked")
        report = self.report((ResearchSample("blocked", step.step_id, 1, Acceptance.ACCEPTED,
                              (obs(ObservationKind.BRIGHTNESS, value={"delta": .4}),)),), (step,))
        self.assertEqual(report.results[0].status, ResultStatus.RESTRICTED)
        self.assertFalse(report.steps[0].executable)
        self.assertEqual(report.steps[0].restriction, "operator_blocked")

    def test_response_conflicts_with_current_reference_backed_no_response(self):
        positive = obs(ObservationKind.BRIGHTNESS, value={"delta": .4}, source="positive")
        dark = obs(ObservationKind.BRIGHTNESS, ObservationStatus.NO_RESPONSE, {"delta": 0}, source="dark")
        report = self.report((
            ResearchSample("positive", self.step.step_id, 1, Acceptance.ACCEPTED, (positive,)),
            ResearchSample("dark", self.step.step_id, 2, Acceptance.ACCEPTED, (dark,)),
        ))
        self.assertEqual([x.status for x in report.results], [ResultStatus.CONFLICTING] * 2)
        with self.assertRaises(ResearchError):
            candidate_to_knowledge_evidence(report, report.results[0])

    def test_composite_brightness_and_emitter_retains_dimmer_response(self):
        report = self.report((ResearchSample("composite", self.step.step_id, 1, Acceptance.ACCEPTED, (
            obs(ObservationKind.BRIGHTNESS, value={"delta": .4}),
            obs(ObservationKind.EMITTER, value={"on": True}),
        )),))
        self.assertEqual(report.summary()["dimmer_response"],
                         {"points": [[64, .4]], "monotonic_non_decreasing": True})

    def test_unclear_does_not_promote_and_reference_backed_dark_is_real(self):
        unclear = self.report((ResearchSample("u", self.step.step_id, 1, Acceptance.ACCEPTED,
                              (obs(ObservationKind.BRIGHTNESS, ObservationStatus.UNCLEAR, reasons=("tiny",)),)),))
        self.assertEqual(unclear.results[0].status, ResultStatus.UNCLEAR)
        dark = self.report((ResearchSample("d", self.step.step_id, 1, Acceptance.ACCEPTED,
                           (obs(ObservationKind.BRIGHTNESS, ObservationStatus.NO_RESPONSE, {"delta": 0}),)),))
        self.assertEqual(dark.results[0].status, ResultStatus.NO_RESPONSE)
        self.assertEqual(dark.results[0].value, {"reference_backed": True})

    def test_colored_background_without_local_fixture_response_is_rejected(self):
        color = obs(ObservationKind.COLOR, value={"name": "red"})
        report = self.report((ResearchSample("wall", self.step.step_id, 1, Acceptance.ACCEPTED, (color,)),))
        self.assertEqual(report.results[0].status, ResultStatus.UNCLEAR)
        self.assertIn("color_without_fixture_response", report.results[0].reason_codes)

    def test_local_response_allows_color_and_conflicts_are_preserved(self):
        color = obs(ObservationKind.COLOR, value={"name": "red"})
        roi = obs(ObservationKind.ACTIVE_ROI, value={"bbox": [1, 2, 3, 4]})
        report = self.report((ResearchSample("beam", self.step.step_id, 1, Acceptance.ACCEPTED, (color, roi)),))
        self.assertEqual(report.results[0].status, ResultStatus.CANDIDATE)
        self.assertEqual(len(report.results[0].value), 2)
        conflict = self.report((ResearchSample("conflict", self.step.step_id, 1, Acceptance.ACCEPTED,
                               (color, obs(ObservationKind.COLOR, value={"name": "blue"}), roi)),))
        self.assertEqual(conflict.results[0].status, ResultStatus.CONFLICTING)
        with self.assertRaisesRegex(ResearchError, "conflicting research"):
            candidate_to_knowledge_evidence(conflict, conflict.results[0])

    def test_relevance_ignores_unrelated_unclear_but_requires_relevant_evidence(self):
        bright = obs(ObservationKind.BRIGHTNESS, value={"delta": .4})
        movement = obs(ObservationKind.MOVEMENT, ObservationStatus.UNCLEAR,
                       reasons=("centroid_endpoint_missing",))
        result = self.report((ResearchSample("mixed", self.step.step_id, 1, Acceptance.ACCEPTED,
                             (bright, movement)),)).results[0]
        self.assertEqual(result.status, ResultStatus.CANDIDATE)
        relevant_unclear = obs(ObservationKind.BRIGHTNESS, ObservationStatus.UNCLEAR,
                               reasons=("signal_unclear",))
        result = self.report((ResearchSample("unclear", self.step.step_id, 1, Acceptance.ACCEPTED,
                             (relevant_unclear, movement)),)).results[0]
        self.assertEqual(result.status, ResultStatus.UNCLEAR)

        irrelevant_only = self.report((ResearchSample("movement-only", self.step.step_id, 1,
                                      Acceptance.ACCEPTED,
                                      (obs(ObservationKind.MOVEMENT, value={"direction": "right"}),)),))
        self.assertEqual(irrelevant_only.results[0].status, ResultStatus.UNCLEAR)
        self.assertIn("no_capability_evidence", irrelevant_only.results[0].reason_codes)
        self.assertEqual(irrelevant_only.completeness, (0, 1))

    def test_clipped_relevant_evidence_is_not_a_candidate(self):
        clipped = obs(ObservationKind.BRIGHTNESS, value={"delta": 1.0},
                      metrics={"overexposed_fraction": .2})
        result = self.report((ResearchSample("clipped", self.step.step_id, 1, Acceptance.ACCEPTED,
                             (clipped,)),)).results[0]
        self.assertEqual(result.status, ResultStatus.UNCLEAR)
        normalized_white = obs(ObservationKind.BRIGHTNESS, value={"delta": 1.0},
                               metrics={"dominant_rgb": [1.0, 1.0, 1.0]})
        result = self.report((ResearchSample("normalized-clipped", self.step.step_id, 1,
                             Acceptance.ACCEPTED, (normalized_white,)),)).results[0]
        self.assertEqual(result.status, ResultStatus.UNCLEAR)
        for primary, rgb in (("red", [1.0, 0.0, 0.0]), ("green", [0.0, 1.0, 0.0]),
                             ("blue", [0.0, 0.0, 1.0])):
            with self.subTest(primary=primary):
                saturated = obs(ObservationKind.BRIGHTNESS, value={"delta": 1.0},
                                metrics={"dominant_rgb": rgb})
                result = self.report((ResearchSample(f"saturated-{primary}", self.step.step_id, 1,
                                     Acceptance.ACCEPTED, (saturated,)),)).results[0]
                self.assertEqual(result.status, ResultStatus.UNCLEAR)
        color_step = ResearchStep("color", 5, 64, Capability.COLOR_WHEEL, "Color")
        color = obs(ObservationKind.COLOR, value={"rgb": [1, 1, 1]}, reasons=("roi_clipped",))
        roi = obs(ObservationKind.ACTIVE_ROI, value={"bbox": [0, 0, 2, 2]})
        result = self.report((ResearchSample("color-clipped", "color", 1, Acceptance.ACCEPTED,
                             (color, roi)),), (color_step,)).results[0]
        self.assertEqual(result.status, ResultStatus.UNCLEAR)

    def test_disagreement_across_accepted_samples_is_not_overwritten(self):
        samples = (
            ResearchSample("one", self.step.step_id, 1, Acceptance.ACCEPTED,
                           (obs(ObservationKind.BRIGHTNESS, value={"delta": .2}, source="one"),)),
            ResearchSample("two", self.step.step_id, 2, Acceptance.ACCEPTED,
                           (obs(ObservationKind.BRIGHTNESS, value={"delta": .7}, source="two"),)),
        )
        report = self.report(samples)
        self.assertEqual([item.status for item in report.results],
                         [ResultStatus.CONFLICTING, ResultStatus.CONFLICTING])
        self.assertEqual([item.value for item in report.results], [{"delta": .2}, {"delta": .7}])

    def test_internal_conflict_propagates_to_sibling_candidate_for_same_probe(self):
        samples = (
            ResearchSample("internally-conflicting", self.step.step_id, 1, Acceptance.ACCEPTED,
                           (obs(ObservationKind.BRIGHTNESS, value={"delta": .2}, source="one"),
                            obs(ObservationKind.BRIGHTNESS, value={"delta": .7}, source="two"))),
            ResearchSample("candidate", self.step.step_id, 2, Acceptance.ACCEPTED,
                           (obs(ObservationKind.BRIGHTNESS, value={"delta": .2}, source="three"),)),
        )
        report = self.report(samples)
        self.assertEqual([item.status for item in report.results],
                         [ResultStatus.CONFLICTING, ResultStatus.CONFLICTING])
        self.assertIn("conflicting_accepted_samples", report.results[1].reason_codes)
        with self.assertRaisesRegex(ResearchError, "conflicting research"):
            candidate_to_knowledge_evidence(report, report.results[1])

    def test_dimmer_and_movement_summaries_use_only_candidates(self):
        step2 = ResearchStep("dimmer-255", 8, 255, Capability.DIMMER, "Dimmer")
        move = ResearchStep("pan-64", 1, 64, Capability.PAN, "Pan")
        samples = (
            ResearchSample("a", self.step.step_id, 1, Acceptance.ACCEPTED,
                           (obs(ObservationKind.BRIGHTNESS, value={"delta": .2}, source="a"),)),
            ResearchSample("b", step2.step_id, 1, Acceptance.ACCEPTED,
                           (obs(ObservationKind.BRIGHTNESS, value={"delta": .8}, source="b"),)),
            ResearchSample("m", move.step_id, 1, Acceptance.ACCEPTED,
                           (obs(ObservationKind.MOVEMENT, value={"direction": "right"}, source="m"),)),
        )
        summary = self.report(samples, (self.step, step2, move)).summary()
        self.assertTrue(summary["dimmer_response"]["monotonic_non_decreasing"])
        self.assertEqual(summary["movement_directions"], {"right": 1})

    def test_restricted_step_is_non_executable_result(self):
        restricted = ResearchStep("auto", 10, 100, Capability.AUTO_SOUND, "Auto", False, "restricted")
        report = self.report((ResearchSample("x", "auto", 1, Acceptance.ACCEPTED,
                             (obs(ObservationKind.EFFECT, value=True),)),), (restricted,))
        self.assertEqual(report.results[0].status, ResultStatus.RESTRICTED)
        self.assertEqual(report.completeness, (0, 0))

    def test_explicit_plan_cannot_bypass_restrictions_or_fixture_bounds(self):
        for step in (
            ResearchStep("auto", 1, 1, Capability.AUTO_SOUND, "fake auto"),
            ResearchStep("reset", 1, 1, Capability.RESET_SERVICE, "fake reset"),
            ResearchStep("spot-auto", 10, 100, Capability.DIMMER, "mislabeled"),
            ResearchStep("spot-reset", 11, 255, Capability.DIMMER, "mislabeled"),
        ):
            result = self.report((ResearchSample("s-" + step.step_id, step.step_id, 1, Acceptance.ACCEPTED,
                                  (obs(ObservationKind.BRIGHTNESS, value={"delta": .4}),)),), (step,)).results[0]
            self.assertEqual(result.status, ResultStatus.RESTRICTED)
            report = self.report((), (step,))
            self.assertFalse(report.steps[0].executable)
            self.assertIsNotNone(report.steps[0].restriction)
            self.assertEqual(report.completeness, (0, 0))
        with self.assertRaisesRegex(ResearchError, "channel_count"):
            self.report((), (ResearchStep("outside", 12, 0, Capability.DIMMER, "outside"),))

    def test_returned_plan_applies_mixed_range_restrictions(self):
        identity = FixtureIdentity("x", "Superfly", "5ch", 5, "superfly_5")
        steps = (ResearchStep("safe", 2, 64, Capability.COLOR_WHEEL, "safe"),
                 ResearchStep("auto", 2, 255, Capability.COLOR_WHEEL, "caller mislabeled auto"))
        report = evaluate_research(identity, self.provenance, steps, ())
        by_id = {step.step_id: step for step in report.steps}
        self.assertTrue(by_id["safe"].executable)
        self.assertFalse(by_id["auto"].executable)
        self.assertEqual(report.completeness, (0, 1))

    def test_retry_identity_and_duplicate_observations_are_idempotent(self):
        observation = obs(ObservationKind.BRIGHTNESS, value={"delta": .4})
        one = self.report((ResearchSample("one", self.step.step_id, 1, Acceptance.ACCEPTED,
                          (observation,)),))
        duplicate = self.report((ResearchSample("one", self.step.step_id, 1, Acceptance.ACCEPTED,
                                (observation, observation)),))
        self.assertEqual(one.to_json(), duplicate.to_json())
        with self.assertRaisesRegex(ResearchError, "attempt"):
            self.report((ResearchSample("a", self.step.step_id, 1, Acceptance.ACCEPTED, (observation,)),
                         ResearchSample("b", self.step.step_id, 1, Acceptance.ACCEPTED, (observation,))))

    def test_duplicate_observation_across_attempts_counts_once(self):
        observation = obs(ObservationKind.BRIGHTNESS, value={"delta": .4})
        report = self.report((
            ResearchSample("first", self.step.step_id, 1, Acceptance.ACCEPTED, (observation,)),
            ResearchSample("second", self.step.step_id, 2, Acceptance.ACCEPTED, (observation,)),
        ))
        self.assertEqual([result.status for result in report.results],
                         [ResultStatus.CANDIDATE, ResultStatus.DISCARDED])
        self.assertEqual(report.summary()["counts"]["candidate"], 1)
        self.assertEqual(report.summary()["dimmer_response"]["points"], [[64, .4]])
        with self.assertRaisesRegex(ResearchError, "only a candidate"):
            candidate_to_knowledge_evidence(report, report.results[1])

    def test_color_corroboration_must_share_the_source_set(self):
        color_step = ResearchStep("color", 5, 64, Capability.COLOR_WHEEL, "Color")
        color = obs(ObservationKind.COLOR, value={"name": "red"}, source="colored-wall")
        other_roi = obs(ObservationKind.ACTIVE_ROI, value={"bbox": [1, 2, 3, 4]}, source="other-frame")
        report = self.report((ResearchSample("cross-source", "color", 1, Acceptance.ACCEPTED,
                              (color, other_roi)),), (color_step,))
        self.assertEqual(report.results[0].status, ResultStatus.CANDIDATE)
        self.assertEqual(report.results[0].to_dict()["value"], {"bbox": [1, 2, 3, 4]})

        matching_roi = obs(ObservationKind.ACTIVE_ROI, value={"bbox": [1, 2, 3, 4]},
                           source="colored-wall")
        local = self.report((ResearchSample("same-source", "color", 1, Acceptance.ACCEPTED,
                             (color, matching_roi)),), (color_step,))
        self.assertEqual(local.results[0].status, ResultStatus.CANDIDATE)
        self.assertIn("red", local.to_json())

    def test_attempt_is_serialized_for_accepted_and_discarded_results(self):
        report = self.report((
            ResearchSample("discarded", self.step.step_id, 1, Acceptance.DISCARDED, (), "blurred"),
            ResearchSample("accepted", self.step.step_id, 2, Acceptance.ACCEPTED,
                           (obs(ObservationKind.BRIGHTNESS, value={"delta": .4}),)),
        ))
        self.assertEqual([result.attempt for result in report.results], [1, 2])
        self.assertEqual([item["attempt"] for item in json.loads(report.to_json())["results"]], [1, 2])

    def test_discarded_retries_do_not_change_accepted_summary(self):
        accepted = ResearchSample("ok", self.step.step_id, 2, Acceptance.ACCEPTED,
                                  (obs(ObservationKind.BRIGHTNESS, value={"delta": .4}),))
        base = self.report((accepted,)).summary()
        with_discard = self.report((ResearchSample("bad", self.step.step_id, 1, Acceptance.DISCARDED,
                                                   (), "blurred"), accepted)).summary()
        self.assertEqual(base["counts"], with_discard["counts"])
        self.assertEqual(base["coverage"], with_discard["coverage"])
        self.assertEqual(base["candidate_boundaries"], with_discard["candidate_boundaries"])
        self.assertEqual(base["dimmer_response"], with_discard["dimmer_response"])
        self.assertEqual(with_discard["discarded_audit_count"], 1)

    def test_result_payload_is_deeply_immutable(self):
        payload = {"delta": .4, "nested": [1, {"x": 2}]}
        result = self.report((ResearchSample("immutable", self.step.step_id, 1, Acceptance.ACCEPTED,
                             (obs(ObservationKind.BRIGHTNESS, value=payload),)),)).results[0]
        payload["nested"][1]["x"] = 99
        self.assertEqual(result.to_dict()["value"]["nested"][1]["x"], 2)
        with self.assertRaises(TypeError):
            result.value["delta"] = 9

    def test_timestamp_uses_absolute_instant_and_canonical_utc(self):
        observations = (obs(ObservationKind.BRIGHTNESS, value={"delta": .4},
                            observed_at="2026-09-17T12:00:00+05:00"),
                        obs(ObservationKind.EMITTER, value="on",
                            observed_at="2026-09-17T08:00:00Z"))
        result = self.report((ResearchSample("time", self.step.step_id, 1, Acceptance.ACCEPTED,
                             observations),)).results[0]
        self.assertEqual(result.observed_at, "2026-09-17T08:00:00.000000Z")

    def test_shuffled_explicit_steps_serialize_identically(self):
        other = ResearchStep("z-step", 9, 64, Capability.MOVEMENT_SPEED, "Speed")
        self.assertEqual(self.report((), (self.step, other)).to_json(),
                         self.report((), (other, self.step)).to_json())

    def test_serialization_is_deterministic_and_adapter_never_confirms(self):
        sample = ResearchSample("s", self.step.step_id, 1, Acceptance.ACCEPTED,
                                (obs(ObservationKind.BRIGHTNESS, value={"delta": .5}),))
        one, two = self.report((sample,)), self.report((sample,))
        self.assertEqual(one.to_json(), two.to_json())
        self.assertEqual(json.loads(one.to_json())["provenance"]["vision_algorithm_id"],
                         "jolight.vision-observations.p0/v1")
        evidence = candidate_to_knowledge_evidence(one, one.results[0])
        self.assertFalse(evidence.physically_confirmed)
        self.assertFalse(evidence.visually_confirmed)
        self.assertEqual(evidence.schema_identity, KNOWLEDGE_SCHEMA_VERSION)
        direct = KnowledgeFact("dimmer.direct", Capability.DIMMER.value,
                               asserted_result=evidence.observed_result, evidence=[evidence],
                               profile_fingerprint="profile-sha",
                               algorithm_fingerprint=self.provenance.algorithm_id)
        self.assertEqual(len(direct.active_evidence), 1)
        store = FixtureKnowledgeStore("unused")
        knowledge = store.create(self.identity, profile_fingerprint="profile-sha",
                                 algorithm_fingerprint=self.provenance.algorithm_id)
        fact = knowledge.record_observation("dimmer.response", Capability.DIMMER, evidence,
                                            location=ChannelRange(8))
        self.assertEqual(fact.state, KnowledgeState.SUSPECTED)
        self.assertFalse(fact.executable_authorization)

    def test_adapter_preserves_sources_camera_and_vision_provenance(self):
        def evidence(source):
            report = self.report((ResearchSample(source, self.step.step_id, 1, Acceptance.ACCEPTED,
                                  (obs(ObservationKind.BRIGHTNESS, value={"delta": .5}, source=source),)),))
            return candidate_to_knowledge_evidence(report, report.results[0])
        first, second = evidence("source-a"), evidence("source-b")
        self.assertNotEqual(first.evidence_id, second.evidence_id)
        reference = json.loads(first.source_reference)
        self.assertEqual(reference["camera_id"], "camera-1")
        self.assertEqual(reference["vision_algorithm_id"], VISION_ALGORITHM_ID)
        self.assertIn("source-a", reference["source_ids"])


if __name__ == "__main__":
    unittest.main()
