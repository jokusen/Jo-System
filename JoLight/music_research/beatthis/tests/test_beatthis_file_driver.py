# SPDX-License-Identifier: EUPL-1.2
"""Real local CPU worker and paced research entry point using only silence."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import torch
from beat_this.model.beat_tracker import BeatThis


class FileDriverTests(unittest.TestCase):
    def test_real_model_file_driver_and_virtual_preview(self):
        torch.manual_seed(71)
        args=dict(transformer_dim=128,causal_transformer=True,causal_convolution=True,
                  sw_attention_window_size=256)
        model=BeatThis(**args).eval()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);checkpoint=root/"synthetic-model.pt"
            torch.save(dict(hyper_parameters=dict(args,label_shift=-3),
                 state_dict={"model."+k:v for k,v in model.state_dict().items()}),checkpoint)
            digest=hashlib.sha256(checkpoint.read_bytes()).hexdigest()
            audio=root/"silence-22.npy";motif=root/"silence-24.npy";gallery=root/"gallery.json"
            np.save(audio,np.zeros(40*441,dtype=np.float32));np.save(motif,np.zeros(40*480,dtype=np.float32))
            gallery.write_text(json.dumps([[(i+x,i/6,(i+1)/6) for i in range(6)] for x in (1,9)]))
            q=subprocess.run([sys.executable,"-B","-m","JoLight.music_research.session_driver",
                "--audio",str(audio),"--checkpoint",str(checkpoint),"--sha256",digest,
                "--motif-audio",str(motif),"--gallery",str(gallery),"--fold","--virtual-preview"],
                capture_output=True,text=True,timeout=60)
            self.assertEqual(q.returncode,0,q.stderr or q.stdout)
            report=json.loads(q.stdout)
            self.assertTrue(report["complete"])
            self.assertEqual(report["counts"]["frames"],40)
            self.assertGreater(report["rhythm_transport"]["sent"],0)
            self.assertEqual(report["virtual_preview"]["counts"]["frames"],40)
            self.assertEqual(report["virtual_preview"]["fixture_dmx_diff"]["synthetic-haze"],0)
            self.assertNotIn("rows",report)
            # Counts reflect the actual deadline behavior; no artificial realtime
            # pass criterion or requirement to observe a beat from silence.
            self.assertEqual(report["counts"].get("timely",0)+report["counts"].get("missing",0),40)
            # Explicit historical baseline through the same actual worker.
            # Silence has no scored interval here, never a fake music-quality win.
            reference=root/"reference.json"
            reference.write_text(json.dumps({"schema":"jolight.rhythm-reference/v1",
                "segments":[{"start_block":0,"end_block":40,"beats":[],"downbeats":[]}]}))
            result=subprocess.run([sys.executable,"-B","-m","JoLight.music_research.session_driver",
                "--audio",str(audio),"--checkpoint",str(checkpoint),"--sha256",digest,
                "--history-mode","reset","--reference",str(reference)],capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stderr or result.stdout)
            scored=json.loads(result.stdout)
            self.assertEqual(scored["history_mode"],"reset")
            self.assertTrue(scored["complete"])
            self.assertEqual(scored["reference_scores"]["frames_observed"],40)
            self.assertIsNone(scored["reference_scores"]["totals"]["accepted_beat"])
            self.assertEqual(scored["comparison_identity"]["checkpoint_sha256"],digest)
            self.assertNotIn("rows",scored)
