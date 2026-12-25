import html
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from JoLight import fixtures
from JoLight.library_report import reference_report, render_library_report, write_library_report
from JoLight.recipes import RecipeLibrary, Recipe, ColorPreset, PositionPreset

ROOT = Path(__file__).resolve().parents[1]


class LibraryReportTests(unittest.TestCase):
    def test_reference_recipe_and_fixture_content(self):
        report = reference_report()
        self.assertIn("14 Rezepte", report)
        self.assertIn("5 eingebaute Profile", report)
        self.assertIn("Example RGBW PAR 5ch", report)
        self.assertIn("Deaktivierte Beispieldefinition", report)
        self.assertIn("Akzent", report)
        self.assertIn("Haze", report)
        self.assertIn("Priorität", report)
        self.assertIn("nicht als Hardwarefreigabe", report)
        self.assertNotIn("<script", report)

    def test_no_environment_overlay_or_live_registry(self):
        before = dict(fixtures.PROFILES)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"overlay.json"
            p.write_text('{"overrides":{"Dinner Ambient":{"intensity_scale":99}}}')
            with patch.dict(os.environ, {"JOLIGHT_RECIPE_OVERLAY":str(p)}):
                with patch.dict(fixtures.PROFILES, {"private-live":object()}):
                    result = reference_report()
            self.assertNotIn("private-live", result)
            self.assertEqual(result, reference_report())
        self.assertEqual(fixtures.PROFILES, before)

    def test_escape_labels_and_mark_invalid_numbers(self):
        marker = '<img src=x onerror=alert(1)>'
        library = RecipeLibrary({marker:ColorPreset(marker,(1,2,3),(4,5,6))},
                                {"p":PositionPreset("p",marker)},
                                [Recipe(marker,"scene",("*",),("*",),color=marker,position="p",
                                        intensity_scale=float("nan"))])
        report = render_library_report(library, {})
        self.assertIn(html.escape(marker),report)
        self.assertNotIn(marker,report)
        self.assertIn("#010203",report)
        self.assertIn("ungültig",report)

    def test_reference_missing_preset_is_not_shown_as_valid(self):
        library = RecipeLibrary({}, {}, [Recipe("example","scene",("*",),("*",),color="unknown")])
        self.assertIn("nicht gefunden",render_library_report(library,{}))

    def test_cli_bare_path_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            env=dict(os.environ, PYTHONPATH=str(ROOT))
            cmd=[sys.executable,"-B","-m","JoLight.library_report","report.html"]
            result=subprocess.run(cmd,cwd=td,env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            path=Path(td)/"report.html"
            before=path.read_bytes()
            self.assertIn(b"14 Rezepte",before)
            result=subprocess.run(cmd,cwd=td,env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,2)
            self.assertEqual(path.read_bytes(),before)

    def test_explicit_report_writer_refuses_existing_target(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"new.html"
            write_library_report(path)
            before=path.read_bytes()
            with self.assertRaises(FileExistsError):
                write_library_report(path)
            self.assertEqual(path.read_bytes(),before)


if __name__ == "__main__":
    unittest.main()
