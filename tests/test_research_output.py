import unittest
from unittest.mock import patch

from JoLight.engine import LightingEngine
from JoLight.fixtures import FixturePatch
from JoLight.outputs import NullOutput
from JoLight.research_output import EngineResearchProbeOutput


class ResearchOutputTests(unittest.TestCase):
    def setUp(self):
        self.patch = FixturePatch("Spot", "spotone_11", 1)
        self.output = NullOutput()
        self.engine = LightingEngine([self.patch], self.output)

    def make_adapter(self):
        return EngineResearchProbeOutput(
            self.engine, self.patch,
            mechanical_clearance_confirmed=True,
            settle_seconds=0,
        )

    def test_mechanical_clearance_must_be_boolean(self):
        with self.assertRaises(PermissionError):
            EngineResearchProbeOutput(self.engine, self.patch, mechanical_clearance_confirmed="false")
        self.assertIsNone(self.engine._test_override_owner)

    def test_hazer_cannot_acquire_automatic_research_output(self):
        from JoLight.output_ownership import OutputOwner
        fixture=FixturePatch("Synthetic fog", "hz200_2", 1)
        engine=LightingEngine([fixture], NullOutput())
        with self.assertRaises(PermissionError):
            EngineResearchProbeOutput(engine, fixture, mechanical_clearance_confirmed=True)
        self.assertEqual(engine.output_owner,OutputOwner.NONE)

    def test_research_output_refuses_when_central_output_is_disabled(self):
        adapter = self.make_adapter()
        with self.assertRaisesRegex(PermissionError, "ausdrücklich eingeschaltet"):
            adapter.apply_probe({8: 20})
        adapter.release()
    def test_research_output_refuses_while_blackout_is_active(self):
        self.engine.enable_output_safely()
        self.engine.set_blackout(True)
        with self.assertRaisesRegex(PermissionError, "blackout"):
            self.make_adapter()

    def test_replaced_generation_cannot_satisfy_an_earlier_wait(self):
        self.engine.enable_output_safely()
        adapter=self.make_adapter()
        earlier=self.engine.set_test_override(bytes(512),owner=adapter.owner)
        later=self.engine.set_test_override(bytes(512),owner=adapter.owner)
        self.engine._transmitted_override_generation=later
        with self.assertRaises(RuntimeError):
            self.engine.wait_for_test_override_transmission(earlier,timeout=0)
        self.engine.wait_for_test_override_transmission(later,timeout=0)
        adapter.release()

    def test_research_output_preserves_owner_and_waits_for_selected_generation(self):
        self.engine.enable_output_safely()
        adapter = self.make_adapter()
        seen = []
        original_wait = self.engine.wait_for_test_override_transmission
        self.engine.wait_for_test_override_transmission = lambda generation, timeout=1.0: seen.append(generation)
        try:
            adapter.apply_probe({8: 20})
            self.assertEqual(seen, [self.engine._test_override_generation])
            self.assertIs(self.engine._test_override_owner, adapter.owner)
        finally:
            self.engine.wait_for_test_override_transmission = original_wait
            adapter.release()

    def test_research_output_safe_dark_cancels_override_without_resuming_show(self):
        self.engine.enable_output_safely()
        adapter = self.make_adapter()
        self.engine.wait_for_test_override_transmission = lambda generation, timeout=1.0: None
        adapter.apply_probe({8: 20})
        adapter.safe_dark({})
        self.assertIsNone(self.engine._test_override)
        self.assertFalse(self.engine.state.show_active)
        adapter.release()

    def test_blackout_permanently_invalidates_existing_adapter(self):
        self.engine.enable_output_safely()
        adapter = self.make_adapter()
        self.engine.set_blackout(True)
        self.engine.set_blackout(False)
        with self.assertRaisesRegex(RuntimeError, "widerrufen"):
            adapter.apply_probe({8: 20})
        self.assertIsNone(self.engine._test_override)


    def test_generic_axis_outside_first_four_channels_uses_movement_settle(self):
        from JoLight.generic_profiles import GenericChannel,GenericFixtureProfile
        from JoLight.fixtures import PROFILES
        profile=GenericFixtureProfile('synthetic-generic','Synthetic',6,['position.pan'],[
            GenericChannel(5,'pan'),GenericChannel(6,'pan_fine')])
        with patch.dict(PROFILES,{'synthetic-generic':profile}):
            fixture=FixturePatch('Synthetic','synthetic-generic',1)
            engine=LightingEngine([fixture],NullOutput())
            engine.enable_output_safely()
            adapter=EngineResearchProbeOutput(engine,fixture,mechanical_clearance_confirmed=True)
            engine.wait_for_test_override_transmission=lambda *a,**kw:None
            with patch.object(adapter,'_wait_for_settle') as settle:
                adapter.apply_probe({5:100})
                adapter.safe_dark({})
                self.assertEqual([x.args[0] for x in settle.call_args_list],[.75,.75])
            adapter.release()

    def test_safe_dark_waits_for_bounded_reference_settle(self):
        self.engine.enable_output_safely()
        adapter = self.make_adapter()
        self.engine.wait_for_test_override_transmission = lambda generation, timeout=1.0: None
        adapter.apply_probe({8: 20})
        clock = [0.0]
        sleeps = []

        def monotonic():
            return clock[0]

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        with patch("JoLight.research_output.time.monotonic", side_effect=monotonic), \
             patch("JoLight.research_output.time.sleep", side_effect=sleep):
            adapter.safe_dark({})

        self.assertGreaterEqual(sum(sleeps), 0.12)
        self.assertLess(sum(sleeps), 0.2)
        adapter.release()

    def test_safe_dark_uses_longer_reference_settle_after_movement(self):
        self.engine.enable_output_safely()
        adapter = self.make_adapter()
        self.engine.wait_for_test_override_transmission = lambda generation, timeout=1.0: None
        adapter.apply_probe({1: 128})
        clock = [0.0]
        sleeps = []

        def monotonic():
            return clock[0]

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        with patch("JoLight.research_output.time.monotonic", side_effect=monotonic), \
             patch("JoLight.research_output.time.sleep", side_effect=sleep):
            adapter.safe_dark({})

        self.assertAlmostEqual(sum(sleeps), 0.75, places=9)
        adapter.release()

    def test_safe_dark_settle_fails_closed_if_blackout_revokes_output(self):
        self.engine.enable_output_safely()
        adapter = self.make_adapter()
        self.engine.wait_for_test_override_transmission = lambda generation, timeout=1.0: None
        adapter.apply_probe({8: 20})
        clock = [0.0]

        def monotonic():
            return clock[0]

        def sleep(seconds):
            clock[0] += seconds
            self.engine.set_blackout(True)

        with patch("JoLight.research_output.time.monotonic", side_effect=monotonic), \
             patch("JoLight.research_output.time.sleep", side_effect=sleep):
            with self.assertRaises(RuntimeError):
                adapter.safe_dark({})



if __name__ == "__main__":
    unittest.main()
