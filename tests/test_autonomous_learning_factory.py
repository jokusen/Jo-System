import tempfile
import unittest
from unittest import mock
from pathlib import Path

from JoLight.autonomous_learning_factory import build_autonomous_learning_executor
from JoLight.fixtures import FixturePatch
from JoLight.outputs import NullOutput


class UntouchedCameraProvider:
    def __getattr__(self, name):
        raise AssertionError(f"factory touched camera provider: {name}")


class AutonomousLearningFactoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.knowledge = root / "knowledge.json"
        self.audit = root / "audit.json"
        self.patch = FixturePatch("Spot", "spotone_11", 1)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self):
        return build_autonomous_learning_executor(
            self.patch, None,
            knowledge_path=self.knowledge,
            audit_path=self.audit,
            run_id="test-run",
            software_provenance="test-suite",
        )
    def test_factory_builds_null_output_executor_with_fixture_specific_plan(self):
        executor = self.build()
        self.assertIsInstance(executor.output, NullOutput)
        self.assertGreater(len(executor.plan.probes), 0)
        self.assertEqual(executor.plan.identity.profile_id, "spotone_11")

    def test_factory_spotone_plan_excludes_strobe_auto_sound_and_reset_channels(self):
        executor = self.build()
        channels = {probe.step.channel for probe in executor.plan.probes}
        self.assertTrue(channels)
        self.assertTrue(channels.isdisjoint({7, 10, 11}))

    def test_factory_does_not_open_cameras_or_authorize_real_output(self):
        executor = build_autonomous_learning_executor(
            self.patch, UntouchedCameraProvider(),
            knowledge_path=self.knowledge,
            audit_path=self.audit,
            run_id="test-run",
            software_provenance="test-suite",
        )
        self.assertFalse(executor.real_output_authorized)
        self.assertIsInstance(executor.output, NullOutput)


    def test_abort_without_a_camera_does_not_attempt_camera_cleanup(self):
        executor = self.build()
        executor.abort()
        self.assertEqual(executor.state, "aborted")

    def test_abort_before_using_an_injected_camera_does_not_touch_it(self):
        executor = build_autonomous_learning_executor(
            self.patch, UntouchedCameraProvider(),
            knowledge_path=self.knowledge, audit_path=self.audit,
            run_id="test-run", software_provenance="test-suite")
        executor.abort()
        self.assertEqual(executor.state, "aborted")

    def test_factory_forwards_dependency_overrides(self):
        executor = build_autonomous_learning_executor(
            self.patch, None,
            knowledge_path=self.knowledge, audit_path=self.audit,
            run_id="test-run", software_provenance="test-suite",
            dependency_overrides={8: 191},
        )
        self.assertEqual(executor.dependency_overrides, {8: 191})

    def test_factory_budget_covers_all_points_for_initial_capabilities(self):
        executor = self.build()
        initial_capabilities = {probe.step.capability for probe in executor.plan.probes}
        from JoLight.fixture_research_integration import semantic_steps
        all_initial_points = {
            step.step_id for step in semantic_steps(executor.plan.identity)
            if step.capability in initial_capabilities
        }
        self.assertEqual(executor.max_total_probes, len(all_initial_points))
        self.assertEqual(executor.max_total_probes, 20)


    def test_factory_replan_provider_keeps_only_initial_capabilities(self):
        wash = FixturePatch("Wash", "washq_14", 1)
        with mock.patch(
            "JoLight.autonomous_learning_factory.PassiveLearningResearchBridge.replan",
            autospec=True,
        ) as replan:
            executor = build_autonomous_learning_executor(
                wash, None, knowledge_path=self.knowledge, audit_path=self.audit,
                run_id="wash-replan", software_provenance="test-suite",
            )
            replan.return_value = executor.plan
            executor.replan_provider()
            replanned_steps = tuple(replan.call_args.args[1])
        initial = {probe.step.capability for probe in executor.plan.probes}
        self.assertEqual({step.capability for step in replanned_steps}, initial)
        self.assertNotIn("rgbw", {step.capability.value for step in replanned_steps})



if __name__ == "__main__":
    unittest.main()
