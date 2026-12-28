import json
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
from JoLight import recipe_learning as learning
from JoLight.music_lab_batch import run_music_lab
from JoLight.recipes import RecipeLibrary


class MusicTrainingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.base = self.root / "training_music"
        self.audio = self.base / "audio"
        self.audio.mkdir(parents=True)
        self.manifest = self.base / "manifest.json"
        self.tracks = [
            dict(id="train", expected_mode="Rock", use_for_training=True, training_weight=3),
            dict(id="compare", expected_mode="Dinner", use_for_training=False),
        ]
        self.manifest.write_text(json.dumps(self.tracks))
        pcm = np.where(np.arange(48001)//37%2, 5000, -5000).astype("<i2")
        with wave.open(str(self.audio/"train.wav"), "wb") as w:
            w.setparams((1,2,16000,0,"NONE","not compressed"))
            w.writeframes(pcm.tobytes())

    def test_candidate_recipe_reaches_actual_audio_renderer(self):
        library = RecipeLibrary.from_root(str(learning.REFERENCE_ROOT),include_overlay=False)
        changed = RecipeLibrary(library.colors,library.positions,
            [replace(r,intensity_scale=.45) if r.scene=="Rock" else r for r in library.recipes])
        a = run_music_lab(self.root,training_only=True,library=library)
        b = run_music_lab(self.root,training_only=True,library=changed)
        self.assertTrue(a["complete"])
        self.assertEqual(a["listed"],1)
        self.assertEqual(a["tracks"][0]["training_weight"],3)
        self.assertLess(b["tracks"][0]["analysis"]["metrics"]["intensity_mean"],
                        a["tracks"][0]["analysis"]["metrics"]["intensity_mean"])

    def test_weighted_fitness_and_floor(self):
        real=dict(complete=True,overall_ok=True,tracks=[
            dict(status="analyzed",score=100,training_weight=3),
            dict(status="analyzed",score=80,training_weight=1)])
        r=learning._real_summary(real)
        self.assertEqual(r["average"],95)
        self.assertEqual(r["worst"],80)
        self.assertFalse(r["checks_passed"])
        real["tracks"][1]["score"]=90
        r=learning._real_summary(real)
        self.assertTrue(r["checks_passed"])
        std=dict(teacher_average=90,overall_ok=True,results=[dict(teacher_score=88)])
        hold=dict(teacher_average=95,overall_ok=True,results=[dict(teacher_score=92)])
        self.assertAlmostEqual(learning._fitness(std,hold,r),.42*90+.28*95+.24*97.5+.06*88)
        real["complete"]=False
        self.assertFalse(learning._real_summary(real)["checks_passed"])

    def test_snapshot_rejects_changed_corpus(self):
        snapshot=learning._training_snapshot(self.root)
        self.tracks[0]["training_weight"]=4
        self.manifest.write_text(json.dumps(self.tracks))
        self.assertNotEqual(snapshot,learning._training_snapshot(self.root))
        self.tracks[0]["training_weight"]=3
        self.manifest.write_text(json.dumps(self.tracks))
        snapshot=learning._training_snapshot(self.root)
        with (self.audio/"train.wav").open("ab") as f:
            f.write(b"x")
        self.assertNotEqual(snapshot,learning._training_snapshot(self.root))

    def test_missing_training_not_silently_ignored(self):
        (self.audio/"train.wav").unlink()
        with self.assertRaisesRegex(ValueError,"training corpus"):
            learning.run_tournament(training_root=self.root,candidates_per_generation=1)

    def test_real_gate_blocks_higher_fitness(self):
        base=dict(fitness=70,simulation_checks_passed=True,
                  real_music=dict(checks_passed=True))
        candidate=dict(fitness=99,simulation_checks_passed=True,
                       real_music=dict(checks_passed=False))
        self.assertFalse(learning.improves(candidate,base))

    def test_end_to_end_training_candidate(self):
        result=learning.run_tournament(training_root=self.root,candidates_per_generation=1,seed=5)
        self.assertTrue(result["real_music_evaluated"])
        self.assertEqual(result["baseline"]["real_music"]["scored"],1)
        self.assertEqual(result["final"]["real_music"]["scored"],1)
        self.assertFalse(result["independent_validation"])
        self.assertFalse(result["active_overlay_changed"])
        self.assertNotIn(str(self.root),json.dumps(result))
        self.assertNotIn("compare",json.dumps(result["baseline"]["real_music"]))
