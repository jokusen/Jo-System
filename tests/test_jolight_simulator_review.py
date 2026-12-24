from dataclasses import replace
import math
import unittest

from JoLight.fixtures import FixturePatch
from JoLight.models import ShowIntent
from JoLight.offline_frames import OfflineFrameRenderer, decode_fixture_state
from JoLight.recipes import Recipe, RecipeEngine, RecipeLibrary
from JoLight.simulator import _audio_for, run_simulation, example_setup, SCENARIOS


class SimulatorReviewRegressions(unittest.TestCase):
    def test_exactly_one_event_for_each_beat_index(self):
        for scenario in SCENARIOS:
            for fps in (30, 29.97):
                with self.subTest(scenario=scenario.name, fps=fps):
                    features = [_audio_for(scenario, i / fps, fps)
                                for i in range(int(scenario.duration * fps))]
                    events = [f.bar_index * 4 + f.beat_in_bar for f in features if f.beat]
                    expected = math.floor((len(features)-1) * scenario.bpm / (fps*60)) + 1
                    self.assertEqual(events, list(range(expected)))
        rock = SCENARIOS[1]
        self.assertEqual(sum(_audio_for(rock, i/30, 30).beat for i in range(1440)), 96)

    def test_master_applies_after_fixed_role_and_recipe(self):
        patch = FixturePatch("Virtual", "spotone_11", 201, roles=("arbeitslicht",))
        recipe = Recipe("work", "Arbeitslicht", ("*",), ("arbeitslicht",), intensity_scale=.5)
        recipes = RecipeEngine(RecipeLibrary({}, {}, [recipe]))
        renderer = OfflineFrameRenderer([patch], recipes=recipes)
        renderer.state.master_intensity = 0
        frame = renderer.render_frame(ShowIntent(scene="Arbeitslicht", intensity=.8), 0)
        self.assertEqual(decode_fixture_state(patch, frame)["dimmer"], 0)
        renderer.state.master_intensity = .5
        frame = renderer.render_frame(ShowIntent(scene="Arbeitslicht", intensity=.8), .033)
        self.assertAlmostEqual(decode_fixture_state(patch, frame)["dimmer"], .25, places=2)

    def test_dark_stationary_overlay_is_not_a_passing_show(self):
        patches, room = example_setup()
        original = run_simulation(patches, room, scenarios=[SCENARIOS[0]])
        recipe = Recipe("dark", "Dinner", ("*",), ("*",), intensity_scale=0, movement_scale=0)
        altered = run_simulation(patches, room, scenarios=[SCENARIOS[0]],
                                 recipes=RecipeEngine(RecipeLibrary({}, {}, [recipe])))
        self.assertEqual(altered["results"][0]["show_metrics"]["intensity_mean"], 0)
        self.assertEqual(altered["results"][0]["show_metrics"]["movement_mean"], 0)
        self.assertEqual(original["results"][0]["intent_metrics"], altered["results"][0]["intent_metrics"])
        self.assertLess(altered["teacher_average"], original["teacher_average"])
        self.assertFalse(altered["overall_ok"])

    def test_rock_break_uses_chorus_and_repeated_drops_remain_separate(self):
        patches, room = example_setup()
        rock, party = run_simulation(patches, room, scenarios=SCENARIOS[1:3])["results"]
        c = rock["show_metrics"]["section_contrasts"][0]
        self.assertEqual(c["pre_section"], "chorus")
        self.assertEqual(c["pre_intensity"], rock["resolved_section_instances"][2]["intensity"])
        drop_instances = [s for s in party["resolved_section_instances"] if s["name"] == "drop"]
        self.assertEqual(len(drop_instances), 2)
        self.assertEqual([s["start"] for s in drop_instances], [28, 42])
        pc = party["show_metrics"]["section_contrasts"][0]
        self.assertEqual(pc["pre_index"], drop_instances[0]["index"])
        self.assertEqual(pc["drop_index"], drop_instances[1]["index"])
        self.assertEqual(rock["beat_events"], 96)

    def test_break_followed_by_outro_still_scores_its_predecessor(self):
        patches, room = example_setup()
        original = SCENARIOS[1]
        sections = tuple(replace(sec, name="outro") if sec.name == "drop" else sec for sec in original.sections)
        result = run_simulation(patches, room, scenarios=[replace(original, sections=sections)])["results"][0]
        contrast = result["show_metrics"]["section_contrasts"][0]
        self.assertEqual(contrast["pre_section"], "chorus")
        self.assertIsNone(contrast["drop_index"])
        self.assertTrue(any(x["name"] == "Break schafft Ruhe" for x in result["teacher_metrics"]))
        self.assertFalse(any(x["name"] == "Drop schafft Kontrast" for x in result["teacher_metrics"]))

    def test_sections_must_be_contiguous_and_chronological(self):
        patches, room = example_setup()
        original = SCENARIOS[1]
        bad = replace(original, sections=(original.sections[1], original.sections[0], *original.sections[2:]))
        with self.assertRaises(ValueError):
            run_simulation(patches, room, scenarios=[bad])
