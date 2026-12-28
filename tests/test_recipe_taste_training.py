from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys
import wave
import struct
from unittest.mock import patch

from JoLight import recipe_learning as learning
from JoLight.recipes import RecipeLibrary
from JoLight.taste import _recipe_semantics
from JoLight.taste_report import build_report


class TasteTrainingTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.feedback=self.root/"private-feedback.json"
        self.lib=RecipeLibrary.from_root(str(learning.REFERENCE_ROOT),include_overlay=False)

    def write(self,events):
        self.feedback.write_text(json.dumps({"version":1,"events":events}))

    def event(self,recipes=None):
        return dict(kind="brightness_too_high",scene="Private scene",
                    note="Private note <script>",section="unknown",timestamp=1,
                    recipes={r.name:_recipe_semantics(r) for r in (recipes or self.lib.recipes)})

    def test_candidate_actual_semantics_improve_preference_score(self):
        self.write([self.event()])
        from JoLight.taste_report import load_feedback
        checked,_,_,_=load_feedback(self.feedback)
        base=learning._taste_summary(self.lib,checked)
        candidate=RecipeLibrary(self.lib.colors,self.lib.positions,
                           [replace(r,intensity_scale=max(0,r.intensity_scale-.1)) for r in self.lib.recipes])
        changed=learning._taste_summary(candidate,checked)
        self.assertEqual(base["score"],50)
        self.assertEqual(base["score"],build_report(self.feedback)["current_taste_score"])
        self.assertGreater(changed["score"],base["score"])
        self.assertEqual(changed["matched"],len(self.lib.recipes))
        self.assertNotIn("Private",json.dumps(changed))

    def test_original_weight_applied_before_penalty(self):
        std=dict(teacher_average=90,overall_ok=True,results=[dict(teacher_score=80)])
        hold=dict(teacher_average=90,overall_ok=True,results=[dict(teacher_score=90)])
        base=learning._fitness(std,hold)
        self.assertAlmostEqual(learning._fitness(std,hold,taste=100),round(.9*base+.1*100,4))
        std["overall_ok"]=False
        self.assertAlmostEqual(learning._fitness(std,hold,taste=100),round(.9*base+10-35,4))
        self.assertFalse(learning.improves(dict(fitness=100,simulation_checks_passed=False,taste={"score":100}),
                                         dict(fitness=80,simulation_checks_passed=True)))

    def test_feedback_snapshot_is_reused_and_actual_candidate_scored(self):
        self.write([self.event()])
        raw=self.feedback.read_bytes()
        def mutate(recipe,library,rng):
            self.write([]) # a concurrent local edit must not change the in-memory comparison
            return replace(recipe,intensity_scale=max(.45,recipe.intensity_scale-.05))
        with patch("JoLight.recipe_learning.mutate_recipe",side_effect=mutate):
            report=learning.run_tournament(candidates_per_generation=1,seed=5,taste_feedback=self.feedback)
        self.assertTrue(report["taste_feedback_used"])
        self.assertEqual(report["baseline"]["taste"]["score"],50)
        self.assertEqual(report["history"][0]["taste"]["events"],1)
        self.assertGreater(report["history"][0]["taste"]["score"],50)
        self.assertNotIn("Private",json.dumps(report))
        self.assertNotIn(str(self.root),json.dumps(report))
        self.assertNotEqual(self.feedback.read_bytes(),raw) # only our simulated external edit wrote

    def test_empty_and_unmatched_are_explicit_not_zero(self):
        event=self.event()
        event["recipes"]={"unmatched private recipe":next(iter(event["recipes"].values()))}
        self.write([event])
        report=learning.run_tournament(candidates_per_generation=1,seed=5,taste_feedback=self.feedback)
        self.assertFalse(report["taste_feedback_used"])
        self.assertIsNone(report["baseline"]["taste"]["score"])
        self.assertEqual(report["baseline"]["taste"]["matched"],0)
        self.assertNotIn("unmatched private recipe",json.dumps(report))

    def test_malformed_feedback_rejected_before_simulation(self):
        event=self.event()
        first=next(iter(event["recipes"].values()))
        first["intensity_scale"]=True
        self.write([event])
        with patch("JoLight.recipe_learning.run_simulation",side_effect=AssertionError("not allowed")):
            with self.assertRaises(ValueError):
                learning.run_tournament(taste_feedback=self.feedback)

    def test_report_static_and_refuses_overwrite(self):
        self.write([self.event()])
        report=learning.run_tournament(candidates_per_generation=1,seed=5,taste_feedback=self.feedback)
        path=self.root/"report.html"
        learning.write_tournament_html(report,path)
        html=path.read_text()
        self.assertIn("Geschmack",html)
        self.assertIn("50.0",html)
        self.assertIn("keine",html.lower())
        self.assertNotIn("<script",html)
        self.assertNotIn(str(self.feedback),html)
        self.assertNotIn("Private",html)
        with self.assertRaises(FileExistsError):
            learning.write_tournament_html(report,path)
        self.assertEqual(path.read_text(),html)

    def test_default_does_not_read_taste_file(self):
        with patch("JoLight.taste_report.load_feedback",side_effect=AssertionError("implicit access")):
            r=learning.run_tournament(candidates_per_generation=1,seed=5)
        self.assertFalse(r["taste_feedback_used"])

    def test_cli_combines_local_audio_and_feedback_and_static_report(self):
        self.write([self.event()])
        base=self.root/"training_music"
        audio=base/"audio"
        audio.mkdir(parents=True)
        (base/"manifest.json").write_text(json.dumps([{"id":"pulse","expected_mode":"Rock",
            "use_for_training":True}]))
        with wave.open(str(audio/"pulse.wav"),"wb") as w:
            w.setparams((1,2,16000,0,"NONE","not compressed"))
            w.writeframes(b"".join(struct.pack("<h",5000 if (n//37)%2 else -5000)
                                   for n in range(48001)))
        output=self.root/"private.html"
        cmd=[sys.executable,"-B","-m","JoLight.recipe_learning","--candidates","1",
             "--seed","5","--training-root",str(self.root),"--taste-feedback",str(self.feedback),
             "--html-output",str(output)]
        proc=subprocess.run(cmd,capture_output=True,text=True)
        self.assertIn(proc.returncode,(0,2),proc.stderr)
        report=json.loads(proc.stdout)
        self.assertTrue(report["real_music_evaluated"])
        self.assertTrue(report["taste_feedback_used"])
        self.assertEqual(report["baseline"]["real_music"]["scored"],1)
        self.assertTrue(output.exists())
        self.assertNotIn(str(self.root),output.read_text())
