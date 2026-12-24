import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest

from JoLight.taste import TasteStore, taste_score, SEMANTIC_FIELDS

REFERENCE = Path(__file__).resolve().parents[1] / "JoLight/examples/recipe_reference"
BASE = {field: 1.0 if field.endswith("_scale") else None for field in SEMANTIC_FIELDS}

class TasteRegressionTests(unittest.TestCase):
    def test_relative_preference_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path.cwd()
            try:
                os.chdir(tmp)
                store = TasteStore("taste.json")
                store.add_event("color_like", "Example", "intro", [])
                self.assertEqual(TasteStore("taste.json").count(), 1)
            finally:
                os.chdir(old)

    def test_recipe_defaults_are_compared_as_real_semantic_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"recipes").mkdir()
            (root/"recipes/library.json").write_text(json.dumps({"recipes":[{"name":"Example","scene":"Example"}]}))
            path = root/"taste.json"
            path.write_text(json.dumps({"version":1,"events":[{"kind":"like_overall","recipes":{"Example":BASE}}]}))
            score, detail = taste_score(str(root), {}, str(path))
            self.assertEqual((score, detail["matched"]), (100.0, 1))

class TasteReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.feedback = self.root/"private-feedback.json"
        self.feedback.write_text(json.dumps({"version":1,"events":[
            {"kind":"movement_too_much","scene":"<img src=x onerror=alert(1)>",
             "recipes":{"Party Drop":BASE},"note":"Secret preference note"}
        ]}))
        self.overlay = self.root/"overlay.json"
        self.overlay.write_text(json.dumps({"overrides":{"Party Drop":{"movement_scale":.3,"speed_scale":.3}}}))
        self.out = self.root/"new.html"

    def run_report(self, *args):
        return subprocess.run([sys.executable,"-B","-m","JoLight.taste_report",
                               str(self.feedback),"--output",str(self.out),*args],
                              capture_output=True,text=True)

    def test_cli_report_no_note_path_raw_html_or_overwrite(self):
        before=self.feedback.read_bytes()
        result=self.run_report("--overlay",str(self.overlay))
        self.assertEqual(result.returncode,0,result.stderr)
        text=self.out.read_text()
        self.assertIn("1 persönliche Bewertungen",text)
        self.assertIn("&lt;img",text)
        self.assertNotIn("<img",text)
        self.assertNotIn("Secret preference note",text)
        self.assertNotIn(str(self.feedback),text)
        self.assertIn("Party Drop",text)
        self.assertIn("1 von 1 Recipe-Bewertungen",text)
        self.assertEqual(before,self.feedback.read_bytes())
        original=self.out.read_bytes()
        self.assertEqual(self.run_report().returncode,2)
        self.assertEqual(original,self.out.read_bytes())

    def test_report_does_not_inherit_recipe_overlay(self):
        from JoLight.taste_report import build_report
        from unittest.mock import patch
        a=build_report(self.feedback)
        b=build_report(self.feedback, overlay_path=self.overlay)
        self.assertGreater(b["current_taste_score"],a["current_taste_score"])
        with patch.dict(os.environ, {"JOLIGHT_RECIPE_OVERLAY":str(self.overlay)}):
            self.assertEqual(build_report(self.feedback),a)
        self.assertEqual(a["detail"]["matched"],1)

    def test_malformed_feedback_never_creates_report(self):
        for bad in ({"version":1,"events":[{"kind":"color_like","scene":"Example","recipes":{"Party Drop":{}}}]},
                    {"version":1,"events":[None]},
                    {"version":1,"events":[{"kind":"color_like","scene":"Example","recipes":{"Party Drop":BASE|{"intensity_scale":float("nan")}}}]},
                    {"version":1,"events":[{}]*501}):
            self.feedback.write_text(json.dumps(bad))
            self.assertEqual(self.run_report().returncode,2)
            self.assertFalse(self.out.exists())

    def test_no_events_is_an_explicit_unrated_report(self):
        self.feedback.write_text('{"version":1,"events":[]}')
        self.assertEqual(self.run_report().returncode,0)
        self.assertIn("noch nicht berechenbar",self.out.read_text())
