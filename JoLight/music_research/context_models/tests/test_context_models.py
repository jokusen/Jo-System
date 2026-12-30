# SPDX-License-Identifier: EUPL-1.2
"""Actual upstream architectures, locally random parameters, no model downloads."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
import torch

from JoLight.music_research.context_models.adapter import (
    load_skey_research,load_musicfm_state,musicfm_callback,RENAMES)
from JoLight.music_research.slow_worker import Worker

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

class UnapprovedMetadata:
    pass

class SKeyTests(unittest.TestCase):
    def test_explicit_research_key_model_and_cli(self):
        from skey.key_detection import VQT,ChromaNet
        h=VQT(harmonics=[1],fmin=27.5,n_bins=99)
        n=ChromaNet(n_bins=84,n_harmonics=1,out_channels=[2,3,40,40,30,10,3],
                    kernels=[7,7,7,7,7,5,5],temperature=1)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/"synthetic.pt"
            torch.save(dict(audio={"sr":22050,"synthetic_numeric_metadata":np.float32(.5)},stone={**{"hcqt."+k:v for k,v in h.state_dict().items()},
                         **{"chromanet."+k:v for k,v in n.state_dict().items()}}),p)
            sha=digest(p)
            bad=root/"bad.pt";torch.save({"metadata":UnapprovedMetadata()},bad)
            with self.assertRaisesRegex(ValueError,"unsupported checkpoint globals"):
                load_skey_research(bad,digest(bad),noncommercial_research=True)
            with self.assertRaisesRegex(ValueError,"noncommercial"):load_skey_research(p,sha)
            with self.assertRaisesRegex(ValueError,"digest"):load_skey_research(p,"0"*64,noncommercial_research=True)
            with patch("socket.socket",side_effect=AssertionError("network forbidden")):
                f,labels=load_skey_research(p,sha,noncommercial_research=True)
                w=Worker("key",np.zeros(330750,dtype=np.float32),key_model=f,key_map=labels)
                event=w.request(dict(seq=0,gen=0,end=330750))["events"][0]
            self.assertIn(event["key"],labels);self.assertEqual(event["end"],15.)
            audio=root/"silence.npy";np.save(audio,np.zeros(330750,dtype=np.float32))
            q=subprocess.run([sys.executable,"-B","-m","JoLight.music_research.context_models.worker",
                "--mode","key","--audio",str(audio),"--checkpoint",str(p),"--sha256",sha,
                "--noncommercial-research"],input='{"seq":0,"gen":1,"end":330750}\n',
                capture_output=True,text=True,timeout=60)
            self.assertEqual(q.returncode,0,q.stderr)
            lines=q.stdout.splitlines();self.assertEqual(lines[0],"READY")
            self.assertIn(json.loads(lines[1])["events"][0]["key"],labels)


class MusicFMTests(unittest.TestCase):
    def test_actual_reduced_depth_architecture_and_verified_legacy_state(self):
        from transformers.models.wav2vec2_conformer.configuration_wav2vec2_conformer import Wav2Vec2ConformerConfig
        from musicfm.model.musicfm_25hz import MusicFM25Hz
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);stats=root/"stats.json";stats.write_text(json.dumps({"melspec_2048_mean":0.,"melspec_2048_std":1.}))
            config=root/"config.json"
            Wav2Vec2ConformerConfig(hidden_size=1024,num_hidden_layers=1,num_attention_heads=16,
                intermediate_size=128,position_embeddings_type="rotary",num_conv_pos_embeddings=16,
                num_conv_pos_embedding_groups=16).to_json_file(config)
            with patch("socket.socket",side_effect=AssertionError("network forbidden")):
                with self.assertRaises(ValueError):MusicFM25Hz(stat_path=str(stats),model_path=None)
                model=MusicFM25Hz(stat_path=str(stats),config_path=str(config),model_path=None,
                    encoder_depth=1,encoder_dim=1024,conv_dim=8,codebook_size=16).eval()
                state=dict(model.state_dict())
                self.assertTrue(set(RENAMES.values())<=set(state))
                for old,new in RENAMES.items():state[old]=state.pop(new)
                p=root/"synthetic.pt";torch.save(dict(state_dict={"model."+k:v for k,v in state.items()}),p)
                self.assertIs(load_musicfm_state(model,p,digest(p)),model)
                with self.assertRaises(ValueError):load_musicfm_state(model,p,"0"*64)
                # Same upstream 25-Hz architecture, only one layer in this
                # test rather than the production pretrained 12-layer model.
                class ReducedFixture:
                    def get_latent(self,q):return model.get_latent(q,layer_ix=1)
                w=Worker("context",np.zeros(96000,dtype=np.float32),context_model=musicfm_callback(ReducedFixture()))
                event=w.request(dict(seq=1,gen=1,end=96000))["events"][0]
                self.assertEqual(set(event),{"norm","end"})
                self.assertTrue(np.isfinite(event["norm"]))
                self.assertEqual(event["end"],4.)
