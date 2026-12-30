# SPDX-License-Identifier: EUPL-1.2
"""Synthetic feature arrays and semantic intents only; no recordings or outputs."""
import unittest
from dataclasses import replace
import numpy as np
from JoLight.models import AudioFeatures, ShowIntent
from JoLight.music_research import base_track, flex, stream_v2, fusion, palette_smooth_v2
from JoLight.music_research import budget, core_policy, health_policy, telemetry, session_protocol

def feature_fixture():
    # Abstract spectral rows, deliberately not an audio file or score.
    rows=np.zeros((120,44))
    for k,index in enumerate((2,14,7,30,11,4)):
        rows[k*20:(k+1)*20,index]=1.
    gallery=base_track.template(rows)
    rival=[(p,a,b) for p,(_,a,b) in zip((22,20,20,20,20,22),gallery)]
    return rows,(gallery,rival)

class MotifTests(unittest.TestCase):
    def test_feature_alignment_and_unknown(self):
        rows,gallery=feature_fixture()
        self.assertEqual(len(gallery[0]),6)
        for identify in (base_track.identify,flex.identify):
            self.assertEqual(identify(rows,gallery)[:2],(0,"repeat"))
            self.assertEqual(identify(np.zeros_like(rows),gallery)[1],"unknown")
    def test_scanner_never_accumulates_unbounded_features(self):
        scanner=stream_v2.Scanner([])
        for _ in range(310):
            self.assertEqual(scanner.feed(np.zeros(480)),[])
        self.assertLessEqual(len(scanner.features),240)
        self.assertEqual(scanner.pcm.shape,(1920,))
        self.assertEqual(scanner.feed(np.zeros(10)),[])
        self.assertEqual(len(scanner.features),0)
    def test_gate_emits_once_and_discards_overlap(self):
        gate=stream_v2.Gate()
        e=dict(start=1.,end=5.,id=1,kind="repeat",score=.9,margin=.2)
        self.assertEqual(gate.tick(5.,[e]),[])
        self.assertEqual(gate.tick(5.8,[]),[dict(e,available=5.8)])
        self.assertEqual(gate.tick(5.9,[dict(e,end=5.9)]),[])

class ContextTests(unittest.TestCase):
    def test_context_never_latches_color_and_expiry(self):
        state=fusion.State()
        self.assertTrue(state.accept("context",dict(end=1.),1.))
        self.assertIsNone(state.motif)
        self.assertTrue(state.accept("motif",dict(end=1.,id=3,kind="repeat",generation=1),1.))
        self.assertIsNotNone(state.motif)
        self.assertFalse(state.accept("motif",dict(end=1.5,id=4,kind="repeat",generation=0),1.5))
        state.tick(5.)
        self.assertIsNone(state.motif)
    def test_palette_only_colors_and_degraded_bypass(self):
        p=palette_smooth_v2.Palette();s=fusion.State()
        base=ShowIntent(primary=(10,20,30),secondary=(40,50,60),intensity=.5)
        f=AudioFeatures(beat=True,rhythm_observed=True,downbeat=True)
        s.accept("motif",dict(end=1.,generation=1,id=3,kind="repeat"),1.)
        self.assertEqual(p.apply(base,f,s,1.,True),base)
        s.accept("motif",dict(end=2.,generation=1,id=3,kind="repeat"),2.)
        other=replace(base,primary=(100,100,100),secondary=(200,200,200))
        p.apply(other,f,s,2.,True)
        changed=p.apply(other,f,s,2.7,True)
        self.assertEqual(changed.primary,base.primary)
        self.assertEqual(replace(changed,primary=other.primary,secondary=other.secondary),other)
        self.assertEqual(p.apply(other,replace(f,rhythm_degraded=True),s,2.8,True),other)
        self.assertEqual(p.apply(other,f,s,2.9,False),other)
        self.assertEqual(len(p.memory),0)

class PolicyTests(unittest.TestCase):
    def test_deadline_budget_degrades_and_recovers(self):
        b=budget.Budget()
        for i in range(150):b.observe(i*.02,30.,False)
        self.assertEqual(b.level,3)
        self.assertFalse(b.allows("motif",100))
        for i in range(450):b.observe(3+i*.02,1.,True)
        self.assertEqual(b.level,0)
    def test_core_proposal_requires_evidence(self):
        p=health_policy.HealthPolicy()
        loads={1:20.,5:20.,3:90.,7:90.}
        p.observe(1.,loads);p.observe(2.,loads)
        self.assertIsNone(p.proposed)
        for i in range(100):p.tick(i*.02,False)
        p.observe(4.,loads)
        self.assertEqual(p.proposed,1)
        p.commit(4.,1)
        for i in range(150):p.tick(4+i*.02,True)
        self.assertEqual(p.outcomes[-1]["outcome"],"improved")
    def test_bounded_summary_counts(self):
        h=telemetry.Histogram()
        for _ in range(10000):h.append(.27)
        self.assertEqual(len(h.counts),1001)
        self.assertGreaterEqual(h.p95(),.27)
        m=telemetry.Matcher([4.1,4.5,5.],6.)
        for t in (4.11,4.11,4.49,5.02):m.add(t)
        self.assertEqual(m.summary()["hit"],3)
        self.assertEqual(m.summary()["out_of_order"],1)
    def test_session_requires_reset_and_denies_old_sequence(self):
        p=session_protocol.SessionGate([0,5])
        self.assertTrue(p.step(1,0,1,True,1))
        self.assertFalse(p.step(1,1,1,False,1))
        with self.assertRaises(ValueError):p.step(1,1,1,False,1)
        with self.assertRaises(ValueError):p.step(1,5,2,True,2)
        self.assertTrue(p.step(1,5,2,True,1))
        raw=session_protocol.packet(1,5,2,True,b"\0"*session_protocol.BLOCK)
        self.assertEqual(session_protocol.HEADER.unpack_from(raw),(1,5,2,True,1))

class InvalidResearchInputs(unittest.TestCase):
    def test_short_audio_and_one_gallery_are_unknown(self):
        empty=base_track.salience(np.zeros(479))
        self.assertEqual(empty.shape,(0,44))
        self.assertEqual(base_track.template(empty),[])
        rows,gallery=feature_fixture()
        self.assertEqual(base_track.identify(rows,gallery[:1])[1],"unknown")
    def test_future_candidate_never_emitted(self):
        gate=stream_v2.Gate()
        e=dict(start=1.,end=6.,id=1,kind="repeat",score=.9,margin=.2)
        self.assertEqual(gate.tick(5.,[e]),[])
        self.assertEqual(gate.tick(5.8,[]),[])
    def test_context_out_of_order_and_malformed_motif_denied(self):
        state=fusion.State()
        self.assertFalse(state.accept("motif",dict(end=1.,id=1,kind="unknown",generation=1),1.))
        self.assertTrue(state.accept("motif",dict(end=1.,id=1,kind="repeat",generation=1),1.))
        self.assertFalse(state.accept("motif",dict(end=1.1,id=2,kind="repeat",generation=1),.9))
    def test_truthy_permission_does_not_activate_palette(self):
        p=palette_smooth_v2.Palette();s=fusion.State()
        base=ShowIntent(primary=(10,20,30),secondary=(40,50,60))
        f=AudioFeatures(beat=True,rhythm_observed=True,downbeat=True)
        s.accept("motif",dict(end=1.,generation=1,id=3,kind="repeat"),1.)
        p.apply(base,f,s,1., "unknown")
        self.assertEqual(len(p.memory),0)
