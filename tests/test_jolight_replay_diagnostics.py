# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.music_research import replay_diagnostics as diag

class BeatDiagnostics(unittest.TestCase):
    def test_exact_baseline_and_shift_are_separate(self):
        ref=[4.2,4.7,5.2,5.7]
        pred=[t+.125 for t in ref]
        r=diag.beat_diagnostics(ref,pred,6.2)
        self.assertEqual(r["baseline"]["f1"],0)
        self.assertEqual(r["best_phase"]["fraction"],-.25)
        self.assertEqual(r["best_phase"]["score"]["f1"],1)
        self.assertEqual(r["reference_period"],.5)
        self.assertTrue(r["diagnostic_only"])
    def test_phase_shift_may_enter_fixed_interval(self):
        r=diag.beat_diagnostics([4.2,4.7,5.2],[3.95,4.45,4.95],6)
        self.assertEqual(r["baseline"]["pred"],2)
        self.assertEqual(r["best_phase"]["shift"],.25)
        self.assertEqual(r["best_phase"]["score"]["f1"],1)
        self.assertEqual(r["best_phase"]["score"]["pred"],3)
    def test_bad_chronology_outside_original_window_disables_hypotheses(self):
        r=diag.beat_diagnostics([4.2,4.7],[3.95,3.8,4.45,4.95],6)
        self.assertIsNone(r["best_phase"])
        self.assertEqual(r["baseline"]["pred"],2)
    def test_reference_thinning_is_not_replacement_score(self):
        ref=[4.2,4.45,4.7,4.95,5.2]
        r=diag.beat_diagnostics(ref,ref[::2],6)
        self.assertEqual(r["baseline"]["ref"],5)
        self.assertEqual(r["best_decimation"]["step"],2)
        self.assertEqual(r["best_decimation"]["score"]["f1"],1)
    def test_bounds_and_expected_score(self):
        r=diag.beat_diagnostics([0,4.2,5.9,6.0],[3.9,4.2,5.9,6.0],6)
        self.assertEqual(r["baseline"]["ref"],1)
        self.assertEqual(r["baseline"]["pred"],1)
        self.assertEqual(r["reference_outside_audio"],1)
        self.assertEqual(diag.beat_diagnostics([4.2],[4.2],6,expected=r["baseline"])["baseline"],r["baseline"])
        with self.assertRaises(ValueError):
            diag.beat_diagnostics([4.2],[4.2],6,expected={"f1":1})
    def test_unknown_reference_is_not_a_zero_score(self):
        self.assertIsNone(diag.beat_diagnostics(None,[4.2],6)["baseline"])
        self.assertEqual(diag.beat_diagnostics([],[],6)["baseline"]["ref"],0)
    def test_order_and_duplicates(self):
        r=diag.beat_diagnostics([4.2,4.7],[4.7,4.2,4.7],6)
        self.assertEqual(r["baseline"]["out_of_order"],2)
        self.assertIsNone(r["best_phase"])
        self.assertIsNone(r["best_decimation"])
    def test_strict_numeric_validation(self):
        cases=[([4,4],[4],6),([float("nan")],[4],6),([True],[4],6),([4],[4],.01),([4],[float("inf")],6)]
        for ref,pred,d in cases:
            with self.subTest(ref=ref,pred=pred,d=d),self.assertRaises(ValueError):
                diag.beat_diagnostics(ref,pred,d)
    def test_aggregate_is_weighted_by_actual_counts(self):
        a=diag.beat_diagnostics([4.2],[4.2],6)["baseline"]
        b=diag.beat_diagnostics([4.2,4.5,4.8],[],6)["baseline"]
        self.assertEqual(diag.aggregate_scores([a,b]),{"ref":4,"pred":1,"hit":1,"f1":.4})
        with self.assertRaises(ValueError):diag.aggregate_scores([None])
        with self.assertRaises(ValueError):diag.aggregate_scores([dict(a,hit=2)])

def run(rows,logits=None,events=None):
    return {"rows":rows,"logits":[[.4,.6],[.5,.7]] if logits is None else logits,
            "events":[[1,4.2,False]] if events is None else events,"wall":{"median":4,"p95":10,"p99":12,"max":13,"over12":1},"cpu":{"median":3,"p95":7,"p99":8,"max":10,"over12":0},"cache":32}

class OperatorDiagnostics(unittest.TestCase):
    def setUp(self):
        self.rows=[{"k":0,"pos":0,"frames":1,"cpu":10,"mel":1,"post":1,"stages":[1,2]},
                   {"k":1,"pos":32,"frames":1,"cpu":15,"mel":2,"post":1,"stages":[3,4]},
                   {"k":2,"pos":33,"frames":0,"cpu":.5,"mel":0,"post":0,"stages":[0,0]}]
        self.base=run(self.rows)
        self.profile=dict(run(self.rows),names=["stem","block_attn"])
    def test_real_grouping_and_shape_match(self):
        r=diag.operator_comparison(self.base,self.profile,{"alternative":run(self.rows,[[.5,.6],[.5,.7]],[])})
        self.assertEqual(r["comparison"][0]["mode"],"base")
        self.assertEqual(r["normal"]["frontend_conv"]["mean_ms"],1)
        self.assertEqual(r["over12"]["main_attention"]["mean_ms"],4)
        self.assertEqual(r["position"]["32:128"]["n"],1)
        self.assertFalse(r["comparison"][2]["events_equal"])
        self.assertAlmostEqual(r["comparison"][2]["max_logit_error"],.1)
        self.assertEqual(r["comparison"][2]["wall"]["max"],13)
        self.assertEqual(r["comparison"][2]["cache_bytes"],32)
    def test_missing_or_different_trace_rejected(self):
        for other in (run(self.rows[:-1]),run(self.rows,[[.4],[.5,.7]]),run(self.rows,[[float("nan"),.6],[.5,.7]])):
            with self.subTest(other=other),self.assertRaises(ValueError):
                diag.operator_comparison(self.base,self.profile,{"bad":other})
    def test_profile_requires_equal_event_sequence(self):
        with self.assertRaises(ValueError):
            diag.operator_comparison(self.base,dict(self.profile,events=[]),{})
    def test_missing_or_invalid_stage_data_rejected(self):
        for change in ([1],[-1,2],[True,1],[1,float("inf")]):
            rows=[dict(self.rows[0],stages=change),*self.rows[1:]]
            with self.subTest(change=change),self.assertRaises(ValueError):
                diag.operator_comparison(self.base,dict(self.profile,rows=rows),{})
    def test_profile_must_be_single_frame_or_no_frame(self):
        rows=[dict(self.rows[0],frames=2),*self.rows[1:]]
        with self.assertRaises(ValueError):
            diag.operator_comparison(run(rows),dict(self.profile,rows=rows),{})

    def test_bad_timing_summary_and_index_rejected(self):
        for other in (dict(self.base,wall=dict(self.base["wall"],p95=100)),
                      dict(self.base,cpu=dict(self.base["cpu"],over12=99)),
                      run([dict(self.rows[0],k=5),*self.rows[1:]])):
            with self.subTest(other=other),self.assertRaises(ValueError):
                diag.operator_comparison(self.base,self.profile,{"bad":other})
