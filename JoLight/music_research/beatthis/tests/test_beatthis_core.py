# SPDX-License-Identifier: EUPL-1.2
"""Actual upstream model, randomly initialized; no downloaded model or audio."""
import hashlib
from collections import OrderedDict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import torch
from beat_this.model import roformer
from beat_this.model.beat_tracker import BeatThis
from JoLight.music_research.beatthis.incremental import IncrementalBeatThis
from JoLight.music_research.beatthis.optimized import OptimizedBeatThis
from JoLight.music_research.beatthis.chunk_rotary import install as chunk
from JoLight.music_research.beatthis.norm_fold import install as fold
from JoLight.music_research.beatthis.zero_safe_probe import load

ARGS=dict(transformer_dim=128,causal_transformer=True,causal_convolution=True,sw_attention_window_size=256)

class ModelTests(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(77)
        self.model=BeatThis(**ARGS).eval()
        self.x=torch.rand(1,520,128)
        self.guard=patch("socket.socket",side_effect=AssertionError("network forbidden"))
        self.guard.start();self.addCleanup(self.guard.stop)
        self.reference=patch.object(roformer,"flex_attention_compiled",roformer.flex_attention)
        self.reference.start();self.addCleanup(self.reference.stop)
    @torch.inference_mode()
    def test_exact_causal_cache_wrap_and_fold(self):
        ref=self.model(self.x)
        worker=OptimizedBeatThis(self.model)
        chunk(self.model);fold(self.model)
        out=[]
        for i in range(self.x.shape[1]):
            out.append(worker.step(self.x[:,i:i+1]))
            if i==0:cache=worker.cache_bytes()
            self.assertEqual(worker.cache_bytes(),cache)
        for k,v in ref.items():
            torch.testing.assert_close(v,torch.cat([r[k] for r in out],dim=1),rtol=0,atol=.00005)
        worker.reset()
        for i in range(5):
            r=worker.step(self.x[:,i:i+1])
            for k,v in ref.items():torch.testing.assert_close(v[:,i:i+1],r[k],rtol=0,atol=.00005)
        self.assertEqual(worker.pos,5)
    @torch.inference_mode()
    def test_unoptimized_matches_and_invalid_reset(self):
        ref=self.model(self.x[:,:8])
        worker=IncrementalBeatThis(self.model)
        out=[worker.step(self.x[:,i:i+1]) for i in range(8)]
        for k,v in ref.items():torch.testing.assert_close(v,torch.cat([r[k] for r in out],dim=1),rtol=0,atol=.00005)
        with self.assertRaises(ValueError):worker.step(torch.zeros(1,2,128))
        self.assertEqual(worker.pos,0)
    def test_explicit_digest_loader_and_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"synthetic.pt"
            torch.save(dict(hyper_parameters=dict(ARGS,label_shift=-3),
                 state_dict=OrderedDict(("model."+k,v) for k,v in self.model.state_dict().items())),p)
            digest=hashlib.sha256(p.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError,"digest"):load(p,"0"*64)
            restored=load(p,digest)
            for k,v in self.model.state_dict().items():torch.testing.assert_close(v,restored.state_dict()[k])
            self.assertFalse(restored.training)

    @torch.inference_mode()
    def test_bad_input_dtype_resets_instead_of_kernel_error(self):
        worker=IncrementalBeatThis(self.model)
        worker.step(self.x[:,:1])
        with self.assertRaises(ValueError):worker.step(self.x[:,:1].double())
        self.assertEqual(worker.pos,0)

    def test_training_model_denied_before_mutation(self):
        self.model.train()
        with self.assertRaises(ValueError):OptimizedBeatThis(self.model)
