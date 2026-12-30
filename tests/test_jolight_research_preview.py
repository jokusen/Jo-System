# SPDX-License-Identifier: EUPL-1.2
"""Synthetic features and in-memory NullOutput only; no recordings or devices."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from JoLight import fixtures
from JoLight.models import AudioFeatures,ShowIntent
from JoLight.music_research import preview,shadow


def synthetic_rows():
    rows=[]
    for i in range(1,151):
        t=.02*i
        rows.append(dict(now=t,features=dict(timestamp=t,energy=.8,rms=.1,bass=.6,mid=.4,high=.3,
            beat=i in (5,50,100),rhythm_observed=True,downbeat=i in (5,50,100),
            section="steady" if i<50 else "drop",rhythm_degraded=i==120)))
    events=[dict(completion=t,kind="motif",event=dict(end=t,id=1,kind=k,generation=1))
            for t,k in ((.08,"repeat"),(.98,"repeat"),(1.98,"variation"))]
    return rows,events

class PreviewTests(unittest.TestCase):
    def patch(self,role="partylicht"):
        return [fixtures.FixturePatch("virtual-wash","washq_14",1,roles=(role,)),
                fixtures.FixturePatch("virtual-hazer","hz200_2",20)]
    def test_virtual_paired_render_observes_recipe_override(self):
        rows,events=synthetic_rows()
        with patch("socket.socket",side_effect=AssertionError("network forbidden")):
            r=preview.compare(rows,events,self.patch())
        self.assertEqual(r["counts"]["frames"],150)
        self.assertEqual([x["action"] for x in r["decisions"]],["learn","recall","adapt"])
        self.assertGreater(r["counts"]["color_intent_changes"],0)
        # Reference Party Drop recipe replaces palette colors downstream.
        self.assertEqual(r["counts"]["dmx_diff"],0)
        self.assertGreater(r["counts"]["color_intent_without_dmx_diff"],0)
    def test_unmatched_color_recipe_has_virtual_effect(self):
        rows,events=synthetic_rows()
        r=preview.compare(rows,events,self.patch("raumlicht"))
        self.assertGreater(r["counts"]["dmx_diff"],0)
        self.assertEqual(r["timeline"][119]["baseline"],r["timeline"][119]["candidate"])
        # Deterministic comparisons, excluding measured computation duration.
        s=preview.compare(rows,events,self.patch("raumlicht"))
        self.assertEqual(s["counts"],r["counts"])
        self.assertEqual(s["timeline"],r["timeline"])
    def test_invalidate_rejects_late_generation(self):
        rows,events=synthetic_rows()
        events.append(dict(completion=.5,kind="invalidate",event=dict(generation=1)))
        r=preview.compare(rows,events,self.patch())
        self.assertEqual(r["counts"]["retired_motif"],2)
        self.assertEqual(r["counts"]["motif_accepted"],1)
        self.assertEqual(r["total_decisions"],1)
    def test_delayed_invalidation_does_not_retire_newer_worker(self):
        rows,events=synthetic_rows()
        events[1]["event"]["generation"]=2
        events[2]["event"]["generation"]=2
        events.append(dict(completion=1.5,kind="invalidate",event=dict(generation=1)))
        r=preview.compare(rows,events,self.patch())
        self.assertEqual(r["counts"]["motif_accepted"],3)
        self.assertEqual(r["counts"].get("retired_motif",0),0)
        self.assertEqual([x["action"] for x in r["decisions"]],["learn","recall","adapt"])
    def test_blackout_release_requires_virtual_activation(self):
        with tempfile.TemporaryDirectory() as d:
            _,e=preview.make(self.patch(),Path(d),"Party")
            preview.init(e)
            self.assertIsNotNone(preview.render(e,AudioFeatures(),ShowIntent(),1.))
            preview.dark(e)
            self.assertEqual(e.sender.last,bytes(512))
            self.assertIsNone(preview.render(e,AudioFeatures(),ShowIntent(),2.))
            self.assertIsNone(e.last_transmitted_frame)
    def test_nonvirtual_sender_denied_before_use(self):
        with tempfile.TemporaryDirectory() as d:
            _,e=preview.make(self.patch(),Path(d),"Party")
            class FakeSender:
                def send(self,_):raise AssertionError("must not send")
            e.sender=FakeSender()
            with self.assertRaises(ValueError):preview.init(e)
    def test_actual_synthetic_cli_distinguishes_fixture_effect(self):
        import json,subprocess,sys
        result=subprocess.run([sys.executable,"-B","-m","JoLight.music_research.preview","--synthetic"],
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        report=json.loads(result.stdout)
        self.assertEqual(report["fixture_dmx_diff"],{"synthetic-party":0,"synthetic-room":70,"synthetic-haze":0})
        self.assertNotIn("timeline",report)
    def test_bad_rows_and_overlaps_denied(self):
        rows,events=synthetic_rows()
        with self.assertRaises(ValueError):preview.compare([rows[1],rows[0]],events,self.patch())
        with self.assertRaises(ValueError):preview.compare(rows,events,self.patch()+[fixtures.FixturePatch("overlap","washq_14",2)])
        events[0]["event"]["end"]=2
        with self.assertRaises(ValueError):preview.compare(rows,events,self.patch())

class ShadowTests(unittest.TestCase):
    def test_accepted_only_no_prediction_authority(self):
        s=shadow.Shadow()
        for i in range(13):
            t=i*.5
            v=s.step(t,.1,(t,i%4==0),t)
        self.assertTrue(v)
        self.assertFalse(s.step(6.01,.1,None,6.))
    def test_false_authority_and_clock_rollback_reset(self):
        for bad in ("yes",1):
            s=shadow.Shadow()
            for i in range(12):s.step(i*.5,.1,(i*.5,i%4==0),i*.5)
            self.assertFalse(s.step(6.,.1,(6.,True),6.,valid=bad))
            self.assertIsNone(s.trust.locked_meter)
        s=shadow.Shadow();s.step(4.,.1,None,None)
        self.assertFalse(s.step(3.,.1,None,None))
        self.assertIsNone(s.last_now)
    def test_future_mark_cannot_be_accepted_early(self):
        s=shadow.Shadow()
        for i in range(12):s.step(i*.5,.1,(i*.5,i%4==0),i*.5)
        self.assertFalse(s.step(5.95,.1,(6.,True),6.))
        self.assertTrue(s.step(6.,.1,None,6.))
