import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoLight.fixtures import FixturePatch
from JoLight.models import ShowIntent
from JoLight.spatial import FixturePose, RoomModel, Zone
from JoLight.recipes import Recipe, RecipeEngine, RecipeLibrary
from JoLight.offline_frames import OfflineFrameRenderer, decode_fixture_state
from JoLight.simulator import run_simulation, example_setup, SCENARIOS


class OfflineFrameTests(unittest.TestCase):
    def test_patch_offsets_and_virtual_haze_off(self):
        patches = [FixturePatch("A", "spotone_11", 201),
                   FixturePatch("H", "hz200_2", 501)]
        renderer = OfflineFrameRenderer(patches)
        frame = renderer.render_frame(ShowIntent(intensity=.5, haze=.9, target_pan=.25, target_tilt=.75), 0)
        self.assertEqual(len(frame), 512)
        self.assertEqual(frame[:200], bytes(200))
        self.assertEqual(frame[500:502], bytes(2))
        value = decode_fixture_state(patches[0], frame)
        self.assertAlmostEqual(value["pan"], .25, places=4)
        self.assertAlmostEqual(value["tilt"], .75, places=4)
        self.assertAlmostEqual(value["dimmer"], .5, places=2)

    def test_invalid_patch_rejected_at_preview_boundary(self):
        for patches in ([FixturePatch("A", "spotone_11", 510)],
                        [FixturePatch("A", "spotone_11", 1, universe=2)],
                        [FixturePatch("A", "spotone_11", 1), FixturePatch("B", "washq_14", 8)]):
            with self.assertRaises(ValueError):
                OfflineFrameRenderer(patches)
        with self.assertRaises(ValueError):
            decode_fixture_state(FixturePatch("A", "spotone_11", 1), bytes(511))

    def test_recipe_and_motion_smoothing(self):
        patch = FixturePatch("A", "spotone_11", 1)
        recipe = Recipe("test", scene="Party", sections=("*",), target_roles=("partylicht",), intensity_scale=.5)
        renderer = OfflineFrameRenderer([patch], recipes=RecipeEngine(RecipeLibrary({}, {}, [recipe])))
        first = ShowIntent(scene="Party", intensity=.8, movement=0)
        renderer.render_frame(first, 0)
        self.assertEqual(renderer.last_fixture_intents["A"].recipe, "test")
        self.assertAlmostEqual(renderer.last_fixture_intents["A"].intensity, .4)
        renderer.render_frame(ShowIntent(scene="Party", movement=1), .033)
        self.assertLess(renderer.last_fixture_intents["A"].movement, .1)
        self.assertGreater(renderer.last_fixture_intents["A"].movement, 0)

    def test_actual_scenario_metrics_are_repeatable(self):
        patches, room = example_setup()
        report = run_simulation(patches, room, scenarios=[SCENARIOS[0]])
        result = report["results"][0]
        self.assertEqual(result["scenario"]["name"], "Dinner 90 BPM")
        self.assertEqual(result["frame_count"], 1200)
        self.assertTrue(result["fixtures"])
        self.assertGreater(len(result["snapshots"]), 0)
        self.assertTrue(all(m["strobe_duty_pct"] == 0 for m in result["fixtures"]))
        self.assertTrue(all(m["unsafe_channel_hits"] == 0 for m in result["fixtures"]))
        self.assertEqual(report, run_simulation(patches, room, scenarios=[SCENARIOS[0]]))

    def test_simulator_refuses_unmapped_profile(self):
        from JoLight.fixtures import PROFILES
        from JoLight.generic_profiles import GenericChannel, GenericFixtureProfile
        _, room = example_setup()
        key = "test_unmapped"
        PROFILES[key] = GenericFixtureProfile(key, "Virtual custom", 1, [], [GenericChannel(1, "dimmer")])
        try:
            with self.assertRaises(ValueError):
                run_simulation([FixturePatch("Unmapped", key, 1)], room, scenarios=[SCENARIOS[0]])
        finally:
            del PROFILES[key]

    def test_public_cli_reports_four_scenarios_without_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            output = Path(d) / "report.json"
            cmd = [sys.executable, "-B", "-m", "JoLight.simulator", "--output", str(output)]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertIn(result.returncode, (0, 2), result.stderr)
            raw = output.read_bytes()
            report = json.loads(raw)
            self.assertEqual(len(report["results"]), 4)
            self.assertEqual(sum(r["frame_count"] for r in report["results"]), 5160)
            self.assertEqual(result.returncode, 0 if report["overall_ok"] else 2)
            result2 = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(result2.returncode, 1)
            self.assertEqual(output.read_bytes(), raw)
