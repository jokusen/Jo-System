# SPDX-License-Identifier: EUPL-1.2
from copy import deepcopy
import unittest
import numpy as np
from JoLight.music_research.session_protocol import SessionGate
from JoLight.music_research.history_comparison import ReferenceScores, compare_runs, reference_digest
from JoLight.music_research.session_driver import replay

def reference():
    return {"schema":"jolight.rhythm-reference/v1","segments":[
        {"start_block":0,"end_block":300,"beats":[4.1,4.6],"downbeats":[4.1]},
        {"start_block":300,"end_block":600,"beats":[4.1],"downbeats":None}]}

class HistoryGateTests(unittest.TestCase):
    def test_original_reset_preserve_and_boundaries(self):
        for mode in ("reset","preserve"):
            gate=SessionGate([0,5,9],history_mode=mode)
            self.assertTrue(gate.step(1,0,2,True,1))
            self.assertFalse(gate.step(1,1,2,False,1))
            self.assertEqual(gate.step(1,2,3,True,1),mode=="reset")
            self.assertFalse(gate.step(1,3,3,False,1))
            self.assertTrue(gate.step(2,5,4,True,1))
            self.assertTrue(gate.step(2,7,5,True,1))
            self.assertFalse(gate.step(2,8,5,False,1))
            self.assertTrue(gate.step(3,9,6,True,1))
            for args in [(3,9,6,True,1),(3,11,6,False,1),(3,10,5,True,1),(3,10,7,False,1)]:
                old=vars(gate).copy()
                with self.assertRaises(ValueError):gate.step(*args)
                self.assertEqual(vars(gate),old)
            self.assertFalse(gate.step(3,10,6,False,1))
    def test_two_block_repair_only_same_segment(self):
        for mode in ("reset","preserve"):
            g=SessionGate([0,5],history_mode=mode)
            self.assertTrue(g.step(1,0,1,True,1))
            self.assertEqual(g.step(1,2,2,True,2),mode=="reset")
            self.assertFalse(g.step(1,3,2,False,1))
            with self.assertRaises(ValueError):g.step(1,5,3,True,2)
            self.assertTrue(g.step(2,5,3,True,1))
    def test_invalid_mode_and_boundaries(self):
        for values in ([False,5],[0,2.0],[0,-1],[0,0],[0,5,4],[]):
            with self.assertRaises(ValueError):SessionGate(values)
        with self.assertRaises(ValueError):SessionGate([0],history_mode="other")

class ReferenceTests(unittest.TestCase):
    def test_four_original_scores_and_missing_reference(self):
        scores=ReferenceScores(reference(),[0,300],600)
        for k in range(600):
            raw=(4.100,True) if k==205 else (4.600,False) if k==230 else (10.100,True) if k==505 else None
            accepted=(4.100,True) if k==205 else (10.100,False) if k==505 else None
            scores.observe(k,raw,accepted,now=(k+1)*.02)
        report=scores.summary()
        self.assertEqual(report["segments"][0]["scores"]["timely_raw_beat"]["hit"],2)
        self.assertEqual(report["segments"][0]["scores"]["accepted_beat"]["hit"],1)
        self.assertIsNone(report["segments"][1]["scores"]["trusted_downbeat"])
        self.assertEqual(report["totals"]["timely_raw_beat"]["hit"],3)
        self.assertEqual(report["totals"]["accepted_beat"]["hit"],2)
        self.assertEqual(report["totals"]["trusted_downbeat"]["reference_segments"],1)
        self.assertEqual(report["invalid_events"],0)
    def test_rejects_cross_segment_and_future_accepted(self):
        s=ReferenceScores(reference(),[0,300],600)
        for k in range(301):
            s.observe(k,(5.9,False) if k==300 else None,(7.0,True) if k==300 else None,now=(k+1)*.02)
        self.assertEqual(s.summary()["invalid_events"],2)
        with self.assertRaises(ValueError):s.observe(300,None,None,now=6.02)
    def test_reference_validation_and_short_segment(self):
        for mutate in (lambda d:d["segments"][0].update(start_block=1),
                       lambda d:d["segments"][0].update(beats=[4.2,4.2]),
                       lambda d:d["segments"][0].update(beats=[True]),
                       lambda d:d["segments"][0].update(beats=[6.0])):
            d=reference();mutate(d)
            with self.assertRaises(ValueError):ReferenceScores(d,[0,300],600)
        small={"schema":"jolight.rhythm-reference/v1","segments":[{"start_block":0,"end_block":40,"beats":[],"downbeats":[]}]}
        s=ReferenceScores(small,[0],40)
        self.assertIsNone(s.summary()["segments"][0]["scores"]["accepted_beat"])
        self.assertEqual(reference_digest(reference()),reference_digest(deepcopy(reference())))
    def test_comparison_requires_same_inputs_and_complete_valid_runs(self):
        s=ReferenceScores(reference(),[0,300],600)
        for k in range(600):s.observe(k,None,None,now=(k+1)*.02)
        identity={"pcm_sha256":"a"*64,"reference_sha256":reference_digest(reference()),
                  "checkpoint_sha256":"b"*64,"source_sha256":"d"*64,"boundaries":[0,300],"fold":False}
        baseline={"complete":True,"history_mode":"reset","comparison_identity":identity,"expected_frames":600,
                  "counts":{"frames":600,"missing":0,"timely":600},"reference_scores":s.summary()}
        candidate=deepcopy(baseline);candidate["history_mode"]="preserve";candidate["counts"]["missing"]=1;candidate["counts"]["timely"]=599
        got=compare_runs(baseline,candidate)
        self.assertEqual(got["delta"]["timely_raw_beat"]["hit"],0)
        self.assertEqual(got["missing_reply_difference"],1)
        self.assertFalse(got["runtime_recommendation"])
        for mutate in (lambda d:d["comparison_identity"].update(pcm_sha256="c"*64),
                       lambda d:d.update(complete=False),lambda d:d["comparison_identity"].update(source_sha256="e"*64),lambda d:d["reference_scores"].update(invalid_events=1),
                       lambda d:d["reference_scores"]["totals"]["accepted_beat"].update(ref=999)):
            bad=deepcopy(candidate);mutate(bad)
            with self.assertRaises(ValueError):compare_runs(baseline,bad)
    def test_driver_integration_with_only_abstract_events_and_silence(self):
        class Clock:
            t=10.
            def __call__(self):return self.t
            def sleep(self,d):self.t+=d
        c=Clock()
        class Worker:
            def exchange(self,session,k,epoch,reset,pcm,deadline):
                c.t+=.002
                return (session,k,epoch,reset,0.,False,False,2.),c.t
        data=replay(np.zeros(600*441,dtype=np.float32),[0,300],Worker(),clock=c,sleep=c.sleep,reference=reference())
        self.assertTrue(data["complete"])
        self.assertEqual(data["reference_scores"]["frames_observed"],600)
        self.assertEqual(data["reference_scores"]["totals"]["accepted_beat"]["ref"],3)
        self.assertEqual(data["reference_scores"]["totals"]["accepted_beat"]["pred"],0)

if __name__=="__main__":unittest.main()
