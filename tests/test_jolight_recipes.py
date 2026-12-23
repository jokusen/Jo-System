import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from JoLight.models import ShowIntent
from JoLight.recipes import ColorPreset, PositionPreset, Recipe, RecipeEngine, RecipeLibrary
from JoLight.teacher import TeacherLibrary


class RecipeTests(unittest.TestCase):
    def setUp(self):
        self.base = Recipe("base", "Demo", ("*",), ("*",), intensity_scale=.5, priority=100)
        self.section = Recipe("chorus", "Demo", ("chorus",), ("*",), intensity_scale=1.5)
        self.role = Recipe("wash chorus", "Demo", ("chorus",), ("wash",), color="blue",
                           position="fan", intensity_scale=2, movement_scale=0,
                           strobe_scale=0, haze_scale=0)
        self.lib = RecipeLibrary(
            {"blue": ColorPreset("blue", (0, 40, 255), (40, 80, 255), .8)},
            {"fan": PositionPreset("fan", "fan_out")},
            [self.base, self.section, self.role])
        self.engine = RecipeEngine(self.lib)

    def test_exact_section_beats_wildcard(self):
        self.assertEqual(self.lib.select("demo", "CHORUS", ["spot"]), self.section)

    def test_role_specific_beats_general(self):
        self.assertEqual(self.lib.select("DEMO", "chorus", ["WASH"]), self.role)

    def test_wildcard_fallback(self):
        self.assertEqual(self.lib.select("Demo", "verse", ["spot"]), self.base)

    def test_unmatched_intent_unchanged(self):
        intent = ShowIntent(scene="Other", section="chorus")
        self.assertIs(self.engine.resolve(intent, ["wash"]), intent)

    def test_semantic_intent_resolves_without_output_or_mutation(self):
        intent = ShowIntent(scene="Demo", section="chorus", intensity=.75, movement=.5)
        out = self.engine.resolve(intent, ["wash"])
        self.assertEqual(out.recipe, "wash chorus")
        self.assertEqual(out.primary, (0, 40, 255))
        self.assertEqual(out.secondary, (40, 80, 255))
        self.assertEqual(out.saturation, .8)
        self.assertEqual(out.position, "fan_out")
        self.assertEqual(out.intensity, 1)
        self.assertEqual(out.movement, 0)
        self.assertEqual(out.strobe, 0)
        self.assertEqual(out.haze, 0)
        self.assertEqual(intent.intensity, .75)
        self.assertEqual(intent.recipe, "")

    def test_local_json_and_learned_overlay(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"JOLIGHT_RECIPE_OVERLAY": ""}):
            root = Path(d)
            for name in ("presets", "recipes", "config"):
                (root / name).mkdir()
            (root / "presets/library.json").write_text(json.dumps({
                "colors": {"blue": {"primary": [0, 0, 255]}},
                "positions": {"fan": {"pattern": "fan_out"}}
            }), encoding="utf-8")
            (root / "recipes/library.json").write_text(json.dumps({"recipes": [
                {"name": "example", "scene": "Demo", "color": "blue", "position": "fan",
                 "intensity_scale": .5}
            ]}), encoding="utf-8")
            overlay = root / "config/learned_recipes.json"
            overlay.write_text(json.dumps({"overrides": {"example": {
                "intensity_scale": .25, "color": "unknown", "position": "unknown",
                "scene": "Other", "name": "not permitted"
            }}}), encoding="utf-8")
            lib = RecipeLibrary.from_root(d)
            recipe = lib.select("Demo", "chorus", [])
            self.assertEqual(recipe.name, "example")
            self.assertEqual(recipe.color, "blue")
            self.assertEqual(recipe.position, "fan")
            self.assertEqual(recipe.intensity_scale, .25)
            overlay.write_text("invalid json", encoding="utf-8")
            self.assertEqual(RecipeLibrary.from_root(d).recipes[0].intensity_scale, .5)


class TeacherTests(unittest.TestCase):
    def test_fallback_profile_and_meter(self):
        teacher = TeacherLibrary()
        self.assertEqual(teacher.profile("Dinner").look_hold_bars, 16)
        self.assertEqual(teacher.profile("unknown").data, teacher.profile("Party").data)
        self.assertEqual(teacher.beats_per_bar, 4)

    def test_explicit_local_teacher_profile(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "teacher.json"
            path.write_text(json.dumps({"profiles": {"Demo": {
                "look_hold_bars": 3, "section_rules": {"chorus": {"intensity": .5}}
            }}, "global": {"beats_per_bar": 3}}), encoding="utf-8")
            teacher = TeacherLibrary(str(path))
            self.assertEqual(teacher.profile("Demo").look_hold_bars, 3)
            self.assertEqual(teacher.profile("Demo").section_rule("chorus"), {"intensity": .5})
            self.assertEqual(teacher.beats_per_bar, 3)
            path.write_text("invalid", encoding="utf-8")
            self.assertEqual(TeacherLibrary(str(path)).beats_per_bar, 4)
