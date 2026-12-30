# SPDX-License-Identifier: EUPL-1.2
import io
import unittest
from unittest.mock import patch
import torch
from beat_this.model.beat_tracker import BeatThis
from JoLight.music_research.session_protocol import HEADER, REPLY, BLOCK, packet
from JoLight.music_research.beatthis import session_worker

class WorkerTests(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(3)
        self.model=BeatThis(transformer_dim=128,causal_transformer=True,
                            causal_convolution=True,sw_attention_window_size=256).eval()
    def test_real_model_binary_protocol(self):
        data=b"".join(packet(1,i,1,i==0,bytes(BLOCK)) for i in range(5))
        out=io.BytesIO()
        with patch("socket.socket",side_effect=AssertionError("network forbidden")):
            session_worker.serve(io.BytesIO(data),out,self.model,[0])
        raw=out.getvalue();self.assertEqual(raw[:5],b"READY")
        self.assertEqual(len(raw),5+5*REPLY.size)
        for i in range(5):
            r=REPLY.unpack_from(raw,5+i*REPLY.size)
            self.assertEqual(r[:4],(1,i,1,i==0))
            self.assertGreaterEqual(r[-1],0)
    def test_old_or_short_header_rejected(self):
        for bad in (b"x",packet(1,0,1,True,bytes(BLOCK))*2):
            out=io.BytesIO()
            with self.assertRaises(ValueError):
                session_worker.serve(io.BytesIO(bad),out,self.model,[0])
    def test_repair_discards_old_events(self):
        # The real session boundary and packet parsing are exercised with an
        # instrumented model/postprocessor emitting one event for each block.
        class Mel:
            def __init__(self,*_):self.i=0
            def reset(self):self.i=0
            def push(self,x):
                self.i+=1
                return [(self.i,torch.zeros(1,1,128),0)]
        class Worker:
            def __init__(self,*_):pass
            def reset(self):pass
            def step(self,_):return dict(beat=torch.zeros(1,1),downbeat=torch.zeros(1,1))
        class Post:
            def reset(self):pass
            def step(self,i,*_):return (i*.02,True) if i!=3 else None
        data=packet(1,0,1,True,bytes(BLOCK))+packet(1,2,2,True,bytes(2*BLOCK))
        out=io.BytesIO()
        with patch.object(session_worker,"StreamingMel",Mel),patch.object(session_worker,"IncrementalBeatThis",Worker),patch.object(session_worker,"ZeroPost",Post):
            session_worker.serve(io.BytesIO(data),out,self.model,[0])
        # First block of repair produced event, second did not. No old event.
        self.assertFalse(REPLY.unpack_from(out.getvalue(),5+REPLY.size)[5])
    def test_history_reset_baseline_preserves_physical_event_time(self):
        class Mel:
            def __init__(self,*_):self.i=0
            def reset(self):self.i=0
            def push(self,x):
                self.i+=1
                return [(self.i,torch.zeros(1,1,128),0)]
        class Worker:
            resets=0
            def __init__(self,*_):pass
            def reset(self):Worker.resets+=1
            def step(self,_):return dict(beat=torch.zeros(1,1),downbeat=torch.zeros(1,1))
        class Post:
            def reset(self):pass
            def step(self,i,*_):return (i*.02,True)
        data=(packet(1,0,1,True,bytes(BLOCK))+packet(1,2,2,True,bytes(2*BLOCK))
              +packet(2,5,3,True,bytes(BLOCK)))
        for mode,expected_resets in (("preserve",2),("reset",3)):
            Worker.resets=0;out=io.BytesIO()
            with patch.object(session_worker,"StreamingMel",Mel),patch.object(session_worker,"IncrementalBeatThis",Worker),patch.object(session_worker,"ZeroPost",Post):
                session_worker.serve(io.BytesIO(data),out,self.model,[0,5],history_mode=mode)
            self.assertEqual(Worker.resets,expected_resets)
            for i,expected_time in enumerate((.02,.06,.12)):
                reply=REPLY.unpack_from(out.getvalue(),5+i*REPLY.size)
                self.assertTrue(reply[5]);self.assertAlmostEqual(reply[4],expected_time)
    def test_explicit_worker_cli_with_local_synthetic_checkpoint(self):
        import hashlib,subprocess,sys,tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"synthetic.pt"
            torch.save(dict(hyper_parameters=dict(transformer_dim=128,causal_transformer=True,
                causal_convolution=True,sw_attention_window_size=256,label_shift=-3),
                state_dict={"model."+k:v for k,v in self.model.state_dict().items()}),p)
            digest=hashlib.sha256(p.read_bytes()).hexdigest()
            result=subprocess.run([sys.executable,"-B","-m","JoLight.music_research.beatthis.session_worker",
                "--checkpoint",str(p),"--sha256",digest,"--boundaries","0","--fold"],
                input=packet(1,0,1,True,bytes(BLOCK))+packet(1,1,1,False,bytes(BLOCK)),
                capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr.decode(errors="replace"))
            self.assertEqual(result.stdout[:5],b"READY")
            self.assertEqual(len(result.stdout),5+2*REPLY.size)
            self.assertEqual(REPLY.unpack_from(result.stdout,5+REPLY.size)[:4],(1,1,1,False))
