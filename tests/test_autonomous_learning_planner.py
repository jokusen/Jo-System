import json
import unittest

from JoLight.autonomous_learning_planner import PlannerPolicy, plan_learning
from JoLight.fixture_knowledge import (Capability, ChannelRange, Coverage, Evidence, FixtureIdentity,
                                       FixtureKnowledge, KnowledgeFact, KnowledgeState)
from JoLight.fixture_research_integration import ResearchStep, semantic_steps


NOW = "2026-01-01T00:00:00Z"


class AutonomousLearningPlannerTests(unittest.TestCase):
    def setUp(self):
        self.identity = FixtureIdentity("Purelight", "MUVY SpotOne", "11ch", 11, "spotone_11")

    def step(self, capability, value=128, channel=8, *, executable=True, restriction=None, label=None):
        return ResearchStep(f"{capability.value}-{channel}-{value}", channel, value, capability,
                            label or capability.value, executable, restriction)

    def fact(self, capability, state, confidence=9000, points=(128,), key=None,
             *, ranges=(), channel=None, minimum=0, maximum=255):
        evidence = Evidence("test", {"response": True}, confidence, observed_at=NOW,
                            visually_confirmed=confidence >= 8000,
                            coverage=Coverage(tuple(points), tuple(ranges)), profile_fingerprint="profile",
                            algorithm_fingerprint="knowledge")
        return KnowledgeFact(key or capability.value, capability.value,
                             location=ChannelRange(channel, minimum, maximum) if channel else None,
                             state=state,
                             asserted_result={"response": True}, evidence=[evidence],
                             profile_fingerprint="profile", algorithm_fingerprint="knowledge",
                             created_at=NOW, updated_at=NOW, last_tested_at=NOW)

    def knowledge(self, *facts):
        return FixtureKnowledge(self.identity, "profile", "knowledge",
                                {fact.semantic_key: fact for fact in facts}, NOW, NOW)

    def test_confirmed_fact_with_coverage_is_skipped_and_plan_early_stops(self):
        fact = self.fact(Capability.DIMMER, KnowledgeState.CONFIRMED)
        plan = plan_learning(self.identity, self.knowledge(fact),
                             (self.step(Capability.DIMMER),))
        self.assertEqual(plan.probes, ())
        self.assertEqual(plan.early_stop_reason, "all_relevant_knowledge_confirmed")
        self.assertIn("confirmed_with_adequate_coverage", {item.reason for item in plan.skipped})

    def test_unknown_core_capabilities_precede_effect_detail(self):
        steps = (self.step(Capability.GOBO, channel=6), self.step(Capability.PAN, channel=1),
                 self.step(Capability.DIMMER, channel=8))
        plan = plan_learning(self.identity, None, steps)
        self.assertEqual([probe.step.capability for probe in plan.probes],
                         [Capability.DIMMER, Capability.PAN, Capability.GOBO])

    def test_suspected_and_low_confidence_are_targeted(self):
        suspected = self.fact(Capability.DIMMER, KnowledgeState.SUSPECTED, 5000)
        plan = plan_learning(self.identity, self.knowledge(suspected),
                             (self.step(Capability.DIMMER),))
        self.assertEqual(plan.probes[0].reason, "targeted_confirmation")

    def test_conflict_is_retested_without_mutation(self):
        fact = self.fact(Capability.DIMMER, KnowledgeState.CONFLICTING)
        knowledge = self.knowledge(fact)
        before = json.dumps(knowledge.to_dict(), sort_keys=True)
        plan = plan_learning(self.identity, knowledge, (self.step(Capability.DIMMER),))
        self.assertEqual(plan.probes[0].reason, "conflict_retest")
        self.assertEqual(json.dumps(knowledge.to_dict(), sort_keys=True), before)
        self.assertIs(fact.state, KnowledgeState.CONFLICTING)

    def test_stale_revalidation_has_priority(self):
        stale = self.fact(Capability.GOBO, KnowledgeState.STALE)
        suspected = self.fact(Capability.DIMMER, KnowledgeState.SUSPECTED)
        plan = plan_learning(self.identity, self.knowledge(stale, suspected),
                             (self.step(Capability.DIMMER), self.step(Capability.GOBO, channel=6)))
        self.assertEqual(plan.probes[0].reason, "stale_revalidation")

    def test_non_executable_and_restricted_steps_are_excluded(self):
        steps = (self.step(Capability.DIMMER, executable=False, restriction="blocked"),
                 self.step(Capability.PAN, channel=1, restriction="profile"))
        plan = plan_learning(self.identity, None, steps)
        self.assertFalse(plan.probes)
        self.assertEqual({item.reason for item in plan.skipped},
                         {"research_step_non_executable", "research_step_restricted"})

    def test_restricted_only_capability_is_an_explicit_gap(self):
        plan = plan_learning(self.identity, None,
                             (self.step(Capability.DIMMER, executable=False,
                                        restriction="blocked"),))
        self.assertEqual([(gap.capability, gap.reason) for gap in plan.gaps],
                         [(Capability.DIMMER.value, "no_safe_research_step")])
        self.assertEqual(plan.early_stop_reason, "no_safe_executable_research_step")

    def test_spotone_adversarial_ch10_ch11_are_excluded(self):
        steps = (self.step(Capability.OTHER_EFFECT, channel=10, label="innocent"),
                 self.step(Capability.OTHER_EFFECT, channel=11, label="also innocent"))
        plan = plan_learning(self.identity, None, steps)
        self.assertFalse(plan.probes)
        self.assertEqual({item.reason for item in plan.skipped}, {"spotone_channel_restricted"})

    def test_spotone_model_identity_blocks_adversarial_ch7_without_profile(self):
        identity = FixtureIdentity("Purelight", "MUVY SpotOne", "11ch", 11)
        plan = plan_learning(identity, None,
                             (self.step(Capability.OTHER_EFFECT, channel=7, label="innocent"),))
        self.assertFalse(plan.probes)
        self.assertEqual(plan.skipped[0].reason, "spotone_channel_restricted")

    def test_first_pass_strobe_is_excluded(self):
        plan = plan_learning(self.identity, None,
                             (self.step(Capability.SHUTTER_STROBE, channel=7, label="Shutter"),))
        self.assertFalse(plan.probes)
        self.assertEqual(plan.skipped[0].reason, "restricted_capability")

    def test_hazer_and_fan_are_excluded(self):
        steps = (self.step(Capability.OTHER_EFFECT, channel=4, label="Hazer"),
                 self.step(Capability.OTHER_EFFECT, channel=5, label="Fan"))
        plan = plan_learning(self.identity, None, steps)
        self.assertFalse(plan.probes)
        self.assertEqual({item.reason for item in plan.skipped}, {"physical_output_semantics"})

    def test_sparse_informative_points_select_midpoint_and_endpoints(self):
        steps = tuple(self.step(Capability.DIMMER, value) for value in range(256))
        plan = plan_learning(self.identity, None, steps, PlannerPolicy(max_steps=20))
        self.assertEqual([probe.step.value for probe in plan.probes], [127, 0, 255])
        self.assertLess(len(plan.probes), len(steps))

    def test_coverage_prefers_uncovered_safe_point(self):
        fact = self.fact(Capability.DIMMER, KnowledgeState.SUSPECTED, 5000, (128,))
        steps = tuple(self.step(Capability.DIMMER, value) for value in (0, 128, 255))
        plan = plan_learning(self.identity, self.knowledge(fact), steps,
                             PlannerPolicy(max_steps=1))
        self.assertEqual(plan.probes[0].step.value, 0)

    def test_coverage_inclusive_tested_range_prefers_uncovered_point(self):
        fact = self.fact(Capability.DIMMER, KnowledgeState.SUSPECTED, 5000, (),
                         ranges=((0, 200),))
        steps = tuple(self.step(Capability.DIMMER, value) for value in (128, 255))
        plan = plan_learning(self.identity, self.knowledge(fact), steps,
                             PlannerPolicy(max_steps=1))
        self.assertEqual(plan.probes[0].step.value, 255)

    def test_washq_mixed_channel_allows_dimmer_values_but_not_strobe_range(self):
        identity = FixtureIdentity("Eurolite", "WashQ", "14ch", 14, "washq_14")
        steps = semantic_steps(identity, (64, 128, 192, 255))
        plan = plan_learning(identity, None, steps, PlannerPolicy(max_steps=100))
        channel_six = [probe.step.value for probe in plan.probes if probe.step.channel == 6]
        self.assertEqual(channel_six, [128, 64, 255])
        self.assertTrue(any(item.step_id == "ch006-v192" for item in plan.skipped))

    def test_speed_only_probes_are_restricted_for_spotone_and_washq(self):
        for identity, channel in ((self.identity, 9),
                (FixtureIdentity("Purelight", "WashQ", "14ch", 14, "washq_14"), 5)):
            plan = plan_learning(identity, None, semantic_steps(identity),
                                 PlannerPolicy(max_steps=100))
            self.assertFalse(any(p.step.capability is Capability.MOVEMENT_SPEED
                                 for p in plan.probes))
            self.assertTrue(any(s.capability is Capability.MOVEMENT_SPEED
                                and s.channel == channel for s in semantic_steps(identity)))

    def test_unresolved_fact_targets_its_own_channel(self):
        confirmed = self.fact(Capability.DIMMER, KnowledgeState.CONFIRMED,
                              key="dimmer-ch1", channel=1)
        unknown = self.fact(Capability.DIMMER, KnowledgeState.UNKNOWN, 0, (),
                            key="dimmer-ch2", channel=2)
        steps = (self.step(Capability.DIMMER, channel=1),
                 self.step(Capability.DIMMER, channel=2))
        plan = plan_learning(self.identity, self.knowledge(confirmed, unknown), steps,
                             PlannerPolicy(max_steps=1))
        self.assertEqual(plan.probes[0].step.channel, 2)
        self.assertEqual(plan.probes[0].semantic_keys, ("dimmer-ch2",))

    def test_unresolved_fact_targets_its_complete_channel_range(self):
        confirmed = self.fact(Capability.DIMMER, KnowledgeState.CONFIRMED, points=(64,),
                              key="dimmer-low", channel=1, minimum=0, maximum=127)
        unknown = self.fact(Capability.DIMMER, KnowledgeState.UNKNOWN, 0, (),
                            key="dimmer-high", channel=1, minimum=128, maximum=255)
        steps = tuple(self.step(Capability.DIMMER, value, channel=1)
                      for value in (0, 64, 128, 255))
        plan = plan_learning(self.identity, self.knowledge(confirmed, unknown), steps,
                             PlannerPolicy(max_steps=1))
        self.assertGreaterEqual(plan.probes[0].step.value, 128)
        self.assertEqual(plan.probes[0].semantic_keys, ("dimmer-high",))

    def test_overlapping_unresolved_ranges_share_one_probe_and_both_semantic_keys(self):
        a = self.fact(Capability.DIMMER, KnowledgeState.UNKNOWN, 0, (), key="a", channel=8, minimum=0, maximum=128)
        b = self.fact(Capability.DIMMER, KnowledgeState.UNKNOWN, 0, (), key="b", channel=8, minimum=64, maximum=255)
        plan = plan_learning(self.identity, self.knowledge(a, b), (self.step(Capability.DIMMER, 64, 8),))
        self.assertEqual(len(plan.probes), 1)
        self.assertEqual(plan.probes[0].semantic_keys, ("a", "b"))

    def test_confirmed_rgb_location_does_not_hide_unexamined_channels(self):
        identity = FixtureIdentity("Purelight", "MUVY WashQ", "14ch", 14, "washq_14")
        confirmed = self.fact(Capability.RGB, KnowledgeState.CONFIRMED, points=(64,), key="red", channel=7)
        knowledge = FixtureKnowledge(identity, "profile", "knowledge",
                                     {confirmed.semantic_key: confirmed}, NOW, NOW)
        steps = tuple(self.step(Capability.RGB, 64, channel=channel) for channel in (7, 8, 9))
        plan = plan_learning(identity, knowledge, steps)
        self.assertEqual({probe.step.channel for probe in plan.probes}, {8, 9})
        self.assertNotEqual(plan.early_stop_reason, "all_relevant_knowledge_confirmed")

    def test_unknown_profile_hint_blocks_adversarial_raw_probe(self):
        identity = FixtureIdentity("Unknown", "Unknown", "1ch", 1)
        plan = plan_learning(identity, None,
                             (self.step(Capability.DIMMER, 64, channel=1,
                                        label="innocent"),))
        self.assertFalse(plan.probes)
        self.assertEqual(plan.skipped[0].reason, "fixture_profile_restricted")

    def test_budget_and_order_are_deterministic(self):
        steps = tuple(self.step(capability, channel=index + 1)
                      for index, capability in enumerate((Capability.GOBO, Capability.TILT,
                                                          Capability.DIMMER, Capability.PAN)))
        one = plan_learning(self.identity, None, steps, PlannerPolicy(max_steps=2))
        two = plan_learning(self.identity, None, reversed(steps), PlannerPolicy(max_steps=2))
        self.assertEqual(len(one.probes), 2)
        self.assertEqual(one.to_json(), two.to_json())
        self.assertEqual(one.truncation_reason, "max_step_budget")

    def test_missing_safe_step_is_an_explicit_gap(self):
        fact = self.fact(Capability.PAN, KnowledgeState.UNKNOWN, 0, ())
        plan = plan_learning(self.identity, self.knowledge(fact), ())
        self.assertFalse(plan.probes)
        self.assertEqual(plan.gaps[0].reason, "no_safe_research_step")
        self.assertEqual(plan.early_stop_reason, "no_safe_executable_research_step")

    def test_input_permutation_serializes_identically(self):
        dimmer = self.fact(Capability.DIMMER, KnowledgeState.SUSPECTED, 5000, key="z")
        pan = self.fact(Capability.PAN, KnowledgeState.UNKNOWN, 0, (), key="a")
        steps = (self.step(Capability.PAN, 0, 1), self.step(Capability.DIMMER, 255, 8),
                 self.step(Capability.DIMMER, 0, 8))
        first = plan_learning(self.identity, self.knowledge(dimmer, pan), steps)
        second = plan_learning(self.identity, self.knowledge(pan, dimmer), reversed(steps))
        self.assertEqual(first.to_json(), second.to_json())

    def test_semantic_step_universe_never_plans_spotone_restricted_channels(self):
        plan = plan_learning(self.identity, None, semantic_steps(self.identity))
        self.assertFalse({probe.step.channel for probe in plan.probes}.intersection({7, 10, 11}))

    def test_serialization_has_complete_provenance_and_is_finite(self):
        plan = plan_learning(self.identity, None, (self.step(Capability.DIMMER),))
        payload = json.loads(plan.to_json())
        self.assertEqual(payload["fixture_key"], self.identity.key)
        self.assertIn("research_algorithm_id", payload["provenance"])
        self.assertEqual(payload, json.loads(plan.to_json()))

    def test_planner_module_has_no_hardware_dependencies(self):
        import JoLight.autonomous_learning_planner as planner
        source_names = set(planner.__dict__)
        self.assertFalse(source_names.intersection({"ArtNetOutput", "Camera", "PowerSwitch"}))


if __name__ == "__main__":
    unittest.main()
