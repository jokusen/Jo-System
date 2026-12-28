import copy
import unittest

from JoLight.brain import _load_teacher_tuning
from JoLight.simulator import SCENARIOS, example_setup, run_simulation
from JoLight.teacher_training import train_teacher, GRIDS


class TeacherTrainingTests(unittest.TestCase):
    def test_grid_matches_original_modes(self):
        self.assertEqual(list(GRIDS), ["Dinner", "Rock", "Party"])
        self.assertEqual(GRIDS["Rock"]["accent_seconds"], (.045, .060, .075))
        self.assertEqual(sum(len(values) for fields in GRIDS.values() for values in fields.values()), 23)

    def test_detached_optimizer_rejects_bad_checks_and_keeps_ties(self):
        initial = _load_teacher_tuning(None)
        before = copy.deepcopy(initial)
        def evaluate(mode, tuning):
            v = tuning[mode]["activity_scale"]
            return [{"scenario": {"name": mode}, "teacher_score": 81 if v == 1.1 else 80,
                     "checks": [{"name": "motion", "ok": v <= 1.0}]}]
        report = train_teacher(evaluate=evaluate, initial=initial)
        self.assertEqual(initial, before)
        self.assertEqual(report["tuning"], before)
        self.assertEqual(len(report["history"]), 23)
        self.assertTrue(report["overall_ok"])

    def test_improved_candidate_selected_without_touching_input(self):
        initial = _load_teacher_tuning(None)
        def evaluate(mode, tuning):
            score = 80 + (1 - tuning[mode]["activity_scale"]) * 10
            return [{"scenario": {"name": mode}, "teacher_score": score,
                     "checks": [{"name": "motion", "ok": True}]}]
        report = train_teacher(evaluate=evaluate, initial=initial)
        self.assertEqual(report["tuning"]["Dinner"]["activity_scale"], .9)
        self.assertEqual(initial["Dinner"]["activity_scale"], 1.)
        self.assertGreater(report["teacher_average"], report["baseline_average"])

    def test_all_baselines_measured_before_any_candidate(self):
        def evaluate(mode, tuning):
            score = 80 + (1 - tuning["Dinner"]["activity_scale"]) * 10
            return [{"scenario": {"name": mode}, "teacher_score": score,
                     "checks": [{"name": "motion", "ok": True}]}]
        report = train_teacher(evaluate=evaluate)
        self.assertEqual(report["baseline_average"], 80.)

    def test_nonfinite_or_malformed_input_rejected(self):
        initial = _load_teacher_tuning(None)
        initial["Rock"]["activity_scale"] = float("nan")
        with self.assertRaises(ValueError):
            train_teacher(initial=initial)

    def test_real_simulator_uses_explicit_tuning(self):
        patch, room = example_setup()
        scenario = SCENARIOS[1]
        baseline = run_simulation(patch, room, fps=10, scenarios=[scenario])
        tuning = _load_teacher_tuning(None)
        tuning["Rock"]["activity_scale"] = .9
        altered = run_simulation(patch, room, fps=10, scenarios=[scenario], tuning=tuning)
        self.assertNotEqual(baseline["results"][0]["intent_metrics"]["movement_mean"],
                            altered["results"][0]["intent_metrics"]["movement_mean"])
        self.assertEqual(tuning["Rock"]["activity_scale"], .9)
        self.assertEqual(baseline, run_simulation(patch, room, fps=10, scenarios=[scenario]))

    def test_rejects_unpaired_results(self):
        def evaluate(mode, tuning):
            return [{"scenario": {"name": "different" if tuning[mode]["activity_scale"] == .9 else "baseline"},
                     "teacher_score": 80, "checks": [{"name": "motion", "ok": True}]}]
        with self.assertRaises(ValueError):
            train_teacher(evaluate=evaluate)

if __name__ == "__main__":
    unittest.main()
