# SPDX-License-Identifier: EUPL-1.2
"""Synthetic local child transport and deterministic paced boundary tests."""
import json
from pathlib import Path
import tempfile
import time
import unittest
import sys
import numpy as np
from JoLight.music_research.local_child import _Child,RhythmChild,MotifChild
from JoLight.music_research.session_protocol import BLOCK,REPLY
from JoLight.music_research.session_driver import replay


class Clock:
    def __init__(self):self.t=10.
    def __call__(self):return self.t
    def sleep(self,d):self.t+=d


class Rhythm:
    def __init__(self,clock,miss=()):
        self.clock=clock;self.calls=[];self.miss=miss
    def exchange(self,session,k,epoch,reset,pcm,deadline):
        self.calls.append((session,k,epoch,reset))
        self.clock.t+=.002
        if k in self.miss:return None
        return (session,k,epoch,reset,0.,False,False,2.),self.clock.t


class DriverTests(unittest.TestCase):
    def run_replay(self,rhythm,clock,boundaries=(0,),frames=30,motif=None):
        return replay(np.zeros(441*frames,dtype=np.float32),list(boundaries),rhythm,
                      motif=motif,clock=clock,sleep=clock.sleep)
    def test_paced_valid_continuity_and_exact_segment_reset(self):
        c=Clock();r=Rhythm(c)
        result=self.run_replay(r,c,(0,30),60)
        self.assertTrue(result["complete"])
        self.assertEqual(result["reasons"],{"WARMUP":50,"ACTIVE":10})
        self.assertTrue(r.calls[0][-1]);self.assertTrue(r.calls[30][-1])
        self.assertGreater(r.calls[30][2],r.calls[29][2])
    def test_missing_frame_drops_rhythm_and_rewarms(self):
        c=Clock();r=Rhythm(c,(27,))
        result=self.run_replay(r,c,frames=54)
        self.assertTrue(result["complete"])
        self.assertEqual(result["counts"]["missing"],1)
        self.assertEqual(result["rows"][27]["features"]["beat"],False)
        self.assertTrue(result["rows"][27]["features"]["rhythm_degraded"])
        self.assertTrue(r.calls[28][-1])
        self.assertGreater(r.calls[28][2],r.calls[27][2])
    def test_invalid_pcm_stops_before_child_input(self):
        c=Clock();r=Rhythm(c);pcm=np.zeros(882,dtype=np.float32);pcm[500]=float("nan")
        result=replay(pcm,[0],r,clock=c,sleep=c.sleep)
        self.assertFalse(result["complete"])
        self.assertEqual(result["reason"],"INVALID_PCM")
        self.assertEqual(len(r.calls),1)
    def test_optional_motif_fault_only_invalidates_context(self):
        class Motif:
            pending=None
            def poll(self):raise ValueError("fixture")
            def retire(self):pass
        c=Clock();r=Rhythm(c)
        result=self.run_replay(r,c,motif=Motif())
        self.assertTrue(result["complete"])
        self.assertEqual(result["counts"]["motif_fault"],1)
        self.assertEqual(result["events"][0]["kind"],"invalidate")
    def test_optional_stalled_child_is_retired_without_blocking_rhythm(self):
        class Motif:
            pending=((0,0,4800),9.)
            closed=False
            def poll(self):return None
            def retire(self):self.closed=True;self.pending=None
        c=Clock();r=Rhythm(c);m=Motif()
        result=self.run_replay(r,c,motif=m)
        self.assertTrue(result["complete"])
        self.assertTrue(m.closed)
        self.assertEqual(result["counts"]["motif_timeout"],1)
        self.assertEqual(result["events"][0]["kind"],"invalidate")
    def test_mismatched_reply_stops(self):
        class Wrong(Rhythm):
            def exchange(self,s,k,e,r,p,d):
                v,t=super().exchange(s,k,e,r,p,d)
                return (s,k+1,e,r,*v[4:]),t
        c=Clock();result=self.run_replay(Wrong(c),c)
        self.assertFalse(result["complete"])
        self.assertEqual(result["reason"],"RHYTHM_REPLY_MISMATCH")

class TransportTests(unittest.TestCase):
    def test_actual_motif_child_owned_lifecycle(self):
        with tempfile.TemporaryDirectory() as d:
            audio=Path(d)/"silence.npy";g=Path(d)/"gallery.json"
            np.save(audio,np.zeros(9600,dtype=np.float32))
            g.write_text(json.dumps([[(i+x,i/6,(i+1)/6) for i in range(6)] for x in (1,9)]))
            with MotifChild(audio,g) as w:
                w.wait_ready(15)
                self.assertTrue(w.submit(0,1,4800))
                self.assertFalse(w.submit(1,1,9600))
                result=w._take(time.monotonic()+5)
                self.assertEqual(result[0],([],1))
                self.assertIsNone(w.pending)
            self.assertTrue(w.closed)
            self.assertIsNotNone(w.p.poll())
    def fake_rhythm(self,kind,marker=None):
        # Actual pipe transport, deterministic test responder (not a model).
        script="""
import sys,struct,time
from pathlib import Path
h=struct.Struct('<QQQ?B');r=struct.Struct('<QQQ?d??d')
i=sys.stdin.buffer;o=sys.stdout.buffer
o.write(b'READY');o.flush()
while True:
 b=i.read(h.size)
 if not b:break
 s,k,e,reset,n=h.unpack(b);i.read(n*1764)
 if k==0 and sys.argv[1]=='late':
  end=time.monotonic()+10
  while not Path(sys.argv[2]).exists():
   if time.monotonic()>=end:raise SystemExit(2)
   time.sleep(.005)
 if sys.argv[1]=='mismatch':k+=1
 o.write(r.pack(s,k,e,reset,0.,False,False,1.));o.flush()
"""
        w=RhythmChild.__new__(RhythmChild)
        _Child.__init__(w,[sys.executable,"-B","-c",script,kind,str(marker or "")])
        self.addCleanup(w.close);w.wait_ready(15);return w
    def test_late_reply_is_never_reused(self):
        import select
        with tempfile.TemporaryDirectory() as d:
            marker=Path(d)/"release"
            w=self.fake_rhythm("late",marker)
            self.assertIsNone(w.exchange(1,0,1,True,bytes(BLOCK),time.monotonic()+.02))
            self.assertIsNotNone(w.pending)
            # Release the old response only after the actual timeout. Verify
            # readiness without consuming it; no scheduler-sensitive sleep.
            marker.touch()
            self.assertTrue(select.select([w.p.stdout.fileno()],[],[],5)[0])
            result=w.exchange(1,1,1,True,bytes(BLOCK),time.monotonic()+2)
            self.assertEqual(result[0][:4],(1,1,1,True))
            self.assertEqual(w.count["late_discard"],1)
    def test_invalid_identity_closes_owned_child(self):
        w=self.fake_rhythm("mismatch")
        with self.assertRaises(ValueError):
            w.exchange(1,0,1,True,bytes(BLOCK),time.monotonic()+1)
        self.assertTrue(w.closed);self.assertIsNotNone(w.p.poll())
