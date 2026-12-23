import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from JoLight.models import ShowIntent
from JoLight.recipes import RecipeEngine, RecipeLibrary
from JoLight.taste import MAX_EVENTS, SEMANTIC_FIELDS, TasteStore, taste_score


REFERENCE = Path(__file__).resolve().parents[1] / "JoLight/examples/recipe_reference"


class TasteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "taste.json")
        # No inherited production overlay or preference file.
        env = patch.dict(os.environ, {"JOLIGHT_RECIPE_OVERLAY": str(Path(self.temp.name) / "absent.json")})
        env.start()
        self.addCleanup(env.stop)
        self.store = TasteStore(self.path, root=str(REFERENCE))

    def test_reference_library_resolves_known_scenes(self):
        lib = RecipeLibrary.from_root(str(REFERENCE))
        self.assertEqual(len(lib.recipes), 14)
        self.assertEqual(len(lib.colors), 10)
        self.assertEqual(len(lib.positions), 9)
        for recipe in lib.recipes:
            self.assertIn(recipe.color, lib.colors)
            self.assertIn(recipe.position, lib.positions)
        engine = RecipeEngine(lib)
        cue = engine.resolve(ShowIntent(scene="Rock", section="chorus", intensity=.5), ["partylicht"])
        self.assertEqual(cue.recipe, "Rock Chorus")
        self.assertEqual(cue.primary, (255,245,225))

    def test_empty_preferences_are_neutral(self):
        score, detail = taste_score(str(REFERENCE), {}, self.path)
        self.assertIsNone(score)
        self.assertEqual(detail["events"], 0)
        self.assertFalse(Path(self.path).exists())

    def test_color_preference_and_snapshot(self):
        event = self.store.add_event("color_like", "Rock", "chorus", ["Rock Chorus"])
        snapshot = event["recipes"]["Rock Chorus"]
        self.assertEqual(set(snapshot), set(SEMANTIC_FIELDS))
        self.assertEqual(snapshot["color"], "rock_white_red")
        a, _ = taste_score(str(REFERENCE), {}, self.path)
        b, _ = taste_score(str(REFERENCE), {"Rock Chorus": {"color": "deep_blue"}}, self.path)
        self.assertEqual((a,b),(100.0,0.0))

    def test_calmer_candidate_ranked_higher(self):
        self.store.add_event("movement_too_much", "Party", "drop", ["Party Drop"])
        a, _ = taste_score(str(REFERENCE), {}, self.path)
        b, detail = taste_score(str(REFERENCE), {"Party Drop": {"movement_scale": .55, "speed_scale": .55}}, self.path)
        self.assertGreater(b, a)
        self.assertEqual(detail["matched"], 1)
        self.assertEqual(TasteStore(self.path).count(), 1)

    def test_unknown_event_rejected_without_write(self):
        with self.assertRaises(ValueError):
            self.store.add_event("unknown", "Party", "drop", ["Party Drop"])
        self.assertFalse(Path(self.path).exists())

    def test_feedback_file_keeps_only_semantics_and_bounded_note(self):
        event = self.store.add_event("like_overall", "Party", "drop", ["Party Drop"], "x"*300)
        self.assertEqual(len(event["note"]), 240)
        text = json.dumps(event).lower()
        self.assertNotIn("dmx", text)
        self.assertNotIn("address", text)
        before = Path(self.path).read_bytes()
        taste_score(str(REFERENCE), {"Party Drop": {"address": 42}}, self.path)
        self.assertEqual(Path(self.path).read_bytes(), before)

    def test_missing_recipe_not_scored(self):
        self.store.add_event("color_like", "Rock", "chorus", ["not in library"])
        score, detail = taste_score(str(REFERENCE), {}, self.path)
        self.assertIsNone(score)
        self.assertEqual(detail["matched"], 0)

    def test_history_bound(self):
        self.store.data["events"] = [{"kind": "old"} for _ in range(MAX_EVENTS)]
        self.store.add_event("color_like", "Rock", "chorus", ["Rock Chorus"])
        self.assertEqual(self.store.count(), MAX_EVENTS)
        self.assertEqual(TasteStore(self.path).events[-1]["kind"], "color_like")
