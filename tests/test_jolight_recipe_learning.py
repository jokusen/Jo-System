import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from JoLight.recipes import RecipeLibrary


class LearningTests(unittest.TestCase):
    def module(self):
        try:
            from JoLight import recipe_learning
        except ImportError:
            self.fail("recipe tournament not implemented")
        return recipe_learning

    def test_base_library_explicitly_ignores_overlay(self):
        from JoLight.recipe_learning import REFERENCE_ROOT
        with tempfile.TemporaryDirectory() as td:
            overlay=Path(td)/"overlay.json"
            overlay.write_text('{"overrides":{"Dinner Basis":{"intensity_scale":0.1}}}')
            with patch.dict(os.environ,{"JOLIGHT_RECIPE_OVERLAY":str(overlay)}):
                with patch("builtins.open",wraps=open) as opener:
                    lib=RecipeLibrary.from_root(str(REFERENCE_ROOT),include_overlay=False)
                self.assertEqual(len(lib.recipes),14)
                self.assertNotIn(str(overlay),[str(c.args[0]) for c in opener.call_args_list])

    def test_mutation_only_changes_original_semantic_fields(self):
        m=self.module()
        lib=RecipeLibrary.from_root(str(m.REFERENCE_ROOT),include_overlay=False)
        rng=random.Random(193)
        for recipe in lib.recipes:
            for _ in range(10):
                out=m.mutate_recipe(recipe,lib,rng)
                self.assertEqual(out.name,recipe.name)
                self.assertEqual(out.sections,recipe.sections)
                self.assertEqual(out.target_roles,recipe.target_roles)
                self.assertEqual(out.scene,recipe.scene)
                self.assertEqual(out.priority,recipe.priority)
                self.assertEqual(out.haze_scale,recipe.haze_scale)
                for k,v in m.diff_from_base(recipe,out).items():
                    if k in m.NUMERIC_BOUNDS:
                        lo,hi=m.NUMERIC_BOUNDS[k]
                        self.assertTrue(lo<=v<=hi)
                    else:
                        self.assertIn(k,("position","color"))
                        self.assertIn(v,lib.positions if k=="position" else lib.colors)

    def test_reference_tournament_uses_eight_real_virtual_scenarios(self):
        m=self.module()
        report=m.run_tournament(generations=1,candidates_per_generation=1,seed=5)
        self.assertEqual(report["baseline"]["scenario_count"],8)
        self.assertEqual(report["final"]["scenario_count"],8)
        self.assertEqual(len(report["history"]),1)
        self.assertFalse(report["hardware_verified"])
        self.assertFalse(report["independent_validation"])
        self.assertFalse(report["active_overlay_changed"])
        self.assertGreaterEqual(report["final"]["fitness"],report["baseline"]["fitness"])
        self.assertEqual(report,m.run_tournament(generations=1,candidates_per_generation=1,seed=5))

    def test_unsafe_candidate_cannot_be_selected(self):
        m=self.module()
        self.assertFalse(m.improves({"fitness":100,"simulation_checks_passed":False},
                                    {"fitness":80,"simulation_checks_passed":True}))
        self.assertTrue(m.improves({"fitness":90,"simulation_checks_passed":True},
                                   {"fitness":80,"simulation_checks_passed":True}))

    def test_invalid_budget_values(self):
        m=self.module()
        for kwargs in ({"generations":True},{"generations":0},{"candidates_per_generation":0},
                       {"seed":True}):
            with self.assertRaises(ValueError):
                m.run_tournament(**kwargs)

    def test_identical_candidates_reuse_results(self):
        m=self.module()
        report=m.run_tournament(generations=1,candidates_per_generation=2,seed=90421)
        self.assertEqual(report["evaluated_candidates"],1)
        self.assertFalse(report["history"][1]["evaluated"])
        self.assertEqual(report["history"][1]["fitness"],report["baseline"]["fitness"])
