# SPDX-License-Identifier: EUPL-1.2
"""Synthetic local PCM silence, abstract gallery data and fake model contracts."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from JoLight.music_research import slow_worker


def gallery():
    return [[(i+d,i/6,(i+1)/6) for i in range(6)] for d in (1,10)]


class WorkerTests(unittest.TestCase):
    def worker(self):
        return slow_worker.Worker("motif",np.zeros(48000,dtype=np.float32),gallery=gallery())
    def test_real_scanner_and_generation_reset(self):
        w=self.worker()
        self.assertEqual(w.request(dict(seq=0,gen=0,end=4800))["events"],[])
        self.assertEqual(w.scanner.samples,4800)
        w.request(dict(seq=1,gen=0,end=9600))
        self.assertEqual(w.scanner.samples,9600)
        w.request(dict(seq=2,gen=0,end=19200)) # missing input interval
        self.assertEqual(w.scanner.samples,4800)
        w.request(dict(seq=3,gen=1,end=24000))
        self.assertEqual(w.scanner.samples,4800)
    def test_old_generation_replay_and_future_end_rejected(self):
        for bad in (dict(seq=1,gen=0,end=9600),dict(seq=0,gen=1,end=9600),
                    dict(seq=1,gen=1,end=4800),dict(seq=1,gen=1,end=48001),
                    dict(seq=1,gen=1,end=9600,stall=True)):
            w=self.worker();w.request(dict(seq=0,gen=1,end=4800))
            with self.assertRaises(ValueError):w.request(bad)
    def test_emitted_offsets_match_absolute_file_position(self):
        w=self.worker()
        class Fake:
            def reset(self):self.calls=0
            def feed(self,_):
                self.calls+=1
                if self.calls==10:return [dict(start=0.,end=.2,available=.2,id=0,kind="repeat",score=.9,margin=.2)]
                return []
        w.scanner=Fake()
        r=w.request(dict(seq=5,gen=1,end=28800))
        self.assertEqual(r["events"][0]["start"],1.)
        self.assertEqual(r["events"][0]["end"],1.2)
    def test_model_callbacks_receive_completed_normalized_window(self):
        def key(q):
            self.assertEqual(q.shape,(1,1,330750));self.assertEqual(float(np.abs(q).max()),1.)
            v=np.zeros((1,24));v[0,2]=1.;return v
        k=slow_worker.Worker("key",np.full(330750,2.,dtype=np.float32),
                            key_model=key,key_map=[f"label{i}" for i in range(24)])
        self.assertEqual(k.request(dict(seq=0,gen=0,end=330750))["events"],[dict(key="label2",end=15.)])
        def context(q):
            self.assertEqual(q.shape,(1,96000));return np.ones((1,100,1024),dtype=np.float32)
        c=slow_worker.Worker("context",np.zeros(96000,dtype=np.float32),context_model=context)
        self.assertEqual(c.request(dict(seq=0,gen=0,end=96000))["events"],[dict(norm=32.,end=4.)])
    def test_invalid_key_result_never_emitted(self):
        k=slow_worker.Worker("key",np.ones(330750,dtype=np.float32),
                            key_model=lambda _:np.ones((1,24)),key_map=[f"label{i}" for i in range(24)])
        with self.assertRaises(ValueError):k.request(dict(seq=0,gen=0,end=330750))
    def test_invalid_gallery_and_pcm(self):
        with self.assertRaises(ValueError):
            slow_worker.Worker("motif",np.zeros(4800,dtype=np.float32),gallery=[[(99,0,1)]*6]*2)
        w=slow_worker.Worker("motif",np.full(4800,np.nan,dtype=np.float32),gallery=gallery())
        with self.assertRaises(ValueError):w.request(dict(seq=0,gen=0,end=4800))
    def test_line_bound_and_known_command(self):
        for bad in ("x"*4097+"\n",'{"seq":0,"gen":0,"end":4800,"seq":1}\n'):
            out=io.StringIO()
            with self.assertRaises(ValueError):slow_worker.serve(io.StringIO(bad),out,self.worker())
            self.assertEqual(out.getvalue(),"READY\n")
    def test_worker_latches_after_processing_fault(self):
        w=self.worker()
        with patch.object(w.scanner,"feed",side_effect=RuntimeError("fixture failure")):
            with self.assertRaises(RuntimeError):w.request(dict(seq=0,gen=0,end=4800))
        with self.assertRaises(ValueError):w.request(dict(seq=1,gen=1,end=9600))
    def test_actual_motif_cli_local_silence(self):
        with tempfile.TemporaryDirectory() as d:
            audio=Path(d)/"silence.npy";g=Path(d)/"abstract.json"
            np.save(audio,np.zeros(9600,dtype=np.float32));g.write_text(json.dumps(gallery()))
            result=subprocess.run([sys.executable,"-B","-m","JoLight.music_research.slow_worker","--audio",str(audio),"--gallery",str(g)],
                input='{"seq":0,"gen":1,"end":4800}\n{"seq":1,"gen":1,"end":9600}\n',text=True,
                capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            lines=result.stdout.splitlines();self.assertEqual(lines[0],"READY")
            self.assertEqual([json.loads(l)["events"] for l in lines[1:]],[[],[]])
