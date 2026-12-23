import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from JoLight.brain import LightingBrain, PreferenceLearner
from JoLight.brain_demo import run_demo
from JoLight.models import AudioFeatures


class LightingBrainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "prefs.json"
        self.brain = LightingBrain(str(self.path))

    def test_auto_selects_mode_from_features(self):
        calm = self.brain.update(AudioFeatures(energy=.15), 1)
        lively = self.brain.update(AudioFeatures(energy=.8, bass=.8), 2)
        self.assertEqual(calm.mode, "Dinner")
        self.assertEqual(lively.mode, "Party")
        self.assertLess(calm.intensity, lively.intensity)
        self.assertLess(calm.movement, lively.movement)

    def test_fixed_worklight_no_movement_or_atmosphere(self):
        self.brain.set_mode("Arbeitslicht")
        f = AudioFeatures(energy=1, bass=1, mid=1, high=1, beat=True)
        state = self.brain.update(f, 1)
        self.assertEqual(state.intensity, 1)
        self.assertEqual((state.movement, state.strobe, state.haze), (0, 0, 0))

    def test_unknown_mode_falls_back_to_auto(self):
        self.brain.set_mode("invalid")
        self.assertEqual(self.brain.mode, "Auto")

    def test_preference_bounds_and_explicit_file_roundtrip(self):
        self.brain.set_mode("Party")
        for _ in range(20):
            self.brain.feedback(True)
        self.assertAlmostEqual(PreferenceLearner.load(str(self.path)).activity_scale["Party"], 1.35)
        for _ in range(30):
            self.brain.feedback(False)
        self.assertAlmostEqual(PreferenceLearner.load(str(self.path)).activity_scale["Party"], .65)

    def test_malformed_preference_file_uses_defaults(self):
        self.path.write_text("invalid", encoding="utf-8")
        self.assertEqual(PreferenceLearner.load(str(self.path)).activity_scale["Party"], 1)

    def test_read_only_run_does_not_create_preference_file(self):
        self.brain.update(AudioFeatures(), 1)
        self.assertFalse(self.path.exists())

    def test_demo_outputs_role_specific_semantic_cues(self):
        rows = run_demo()
        self.assertEqual(len(rows), 20)
        self.assertEqual(rows[0]["intent"]["mode"], "Dinner")
        self.assertEqual(rows[-1]["intent"]["mode"], "Party")
        self.assertTrue(all(r["table"]["movement"] == 0 and r["table"]["strobe"] == 0 for r in rows))
        self.assertTrue(all(0 <= r["intent"]["intensity"] <= 1 for r in rows))
        self.assertGreater(rows[-1]["party"]["movement"], rows[-1]["table"]["movement"])

    def test_cli_json_output(self):
        p = subprocess.run([sys.executable, "-B", "-m", "JoLight.brain_demo"],
                           check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(p.stdout), json.loads(json.dumps(run_demo())))
