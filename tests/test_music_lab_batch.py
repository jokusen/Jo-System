import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch

import numpy as np
import soundfile as sf

from JoLight.music_lab_batch import run_music_lab
from JoLight.music_lab_wav import analyze_track, analyze_local_audio


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.base=self.root/"training_music"
        self.audio=self.base/"audio"
        self.audio.mkdir(parents=True)
        self.pcm=np.array([5000 if (n//37)%2 else -5000 for n in range(48001)],dtype=np.int16)

    def track(self, id, **kwargs):
        return dict(id=id,title="Private <title>",artist="Private artist",
                    source_url="https://example.invalid/private",
                    expected_mode="Rock",use_for_training=False,**kwargs)

    def manifest(self,tracks):
        (self.base/"manifest.json").write_text(json.dumps({"tracks":tracks}))

    def wav(self,id,pcm=None):
        path=self.audio/(id+".wav")
        with wave.open(str(path),"wb") as w:
            w.setparams((1,2,16000,0,"NONE","not compressed"))
            w.writeframes((self.pcm if pcm is None else pcm).astype("<i2").tobytes())
        return path

    def flac(self,id):
        path=self.audio/(id+".flac")
        sf.write(path,self.pcm,16000,subtype="PCM_16")
        return path

    def test_lossless_decoder_matches_wav(self):
        wav,flac=self.wav("a"),self.flac("b")
        ref=dict(expected_mode="Rock",expected_bpm=None,expected_sections=[],use_for_training=False)
        a,b=analyze_track(wav,ref),analyze_local_audio(flac,ref)
        self.assertEqual(a["metrics"],b["metrics"])
        self.assertEqual(a["evaluation"],b["evaluation"])
        self.assertEqual(b["audio_format"],"FLAC")

    def test_lossy_decoder_overshoot_is_not_corruption(self):
        path=self.audio/"overshoot.ogg"
        signal=np.where(np.arange(48001)//37%2,0.98,-0.98)
        sf.write(path,signal,16000)
        decoded,_=sf.read(path,dtype="float32")
        ref=dict(expected_mode="Rock",expected_bpm=None,expected_sections=[],use_for_training=False)
        r=analyze_local_audio(path,ref)
        self.assertEqual(r["status"],"analyzed")
        self.assertAlmostEqual(r["signal_peak"],float(np.max(np.abs(decoded))))
        self.assertFalse(r["decode_integrity_verified"])

    def test_explicit_split_and_all_valid_scores(self):
        self.wav("a")
        self.flac("b")
        train=self.track("train")
        train["use_for_training"]=True
        self.manifest([self.track("a"),self.track("b",filename="b.flac"),train])
        result=run_music_lab(self.root,training_only=False)
        self.assertEqual((result["listed"],result["scored"]),(2,2))
        self.assertTrue(result["complete"])
        self.assertEqual(result["tracks"][0]["score"],result["tracks"][1]["score"])
        self.assertEqual(result["average_score"],result["tracks"][0]["score"])
        self.assertFalse(result["independent_validation"])
        self.assertNotIn("Private",json.dumps(result))
        self.assertNotIn("example.invalid",json.dumps(result))
        self.assertNotIn(str(self.root),json.dumps(result))
        training=run_music_lab(self.root,training_only=True)
        self.assertEqual([x["status"] for x in training["tracks"]],["missing"])
        self.assertFalse(training["overall_ok"])

    def test_missing_corrupt_silent_and_short_are_not_zero_scores(self):
        self.wav("valid")
        self.wav("silent",np.zeros_like(self.pcm))
        self.wav("short",self.pcm[:1000])
        (self.audio/"bad.wav").write_bytes(b"not audio")
        self.manifest([self.track(id) for id in ["valid","missing","bad","silent","short"]])
        r=run_music_lab(self.root,training_only=False)
        self.assertEqual([x["status"] for x in r["tracks"]],
                         ["analyzed","missing","analysis_error","no_signal","insufficient_analysis"])
        self.assertEqual(r["scored"],1)
        self.assertFalse(r["complete"])
        self.assertFalse(r["overall_ok"])
        self.assertFalse(r["artistic_ok"])
        self.assertEqual(r["average_score"],r["tracks"][0]["score"])
        self.assertTrue(all(x["score"] is None for x in r["tracks"][1:]))

    def test_alias_across_splits_does_not_read_audio(self):
        wav=self.wav("a")
        os.link(wav,self.audio/"b.wav")
        t=self.track("b")
        t["use_for_training"]=True
        self.manifest([self.track("a"),t])
        with patch("JoLight.music_lab_batch.analyze_local_audio",side_effect=AssertionError("must not decode")):
            r=run_music_lab(self.root,training_only=False)
        self.assertEqual(r["tracks"][0]["status"],"shared_file_identity")
        self.assertFalse(r["complete"])

    def test_external_audio_symlink_and_empty_selection(self):
        outside=self.root/"outside.wav"
        outside.write_bytes(b"private")
        (self.audio/"a.wav").symlink_to(outside)
        self.manifest([self.track("a")])
        r=run_music_lab(self.root,training_only=False)
        self.assertEqual(r["tracks"][0]["status"],"not_regular")
        r=run_music_lab(self.root,training_only=True)
        self.assertEqual(r["listed"],0)
        self.assertFalse(r["complete"])
        self.assertIsNone(r["average_score"])

    def test_format_mismatch_and_unsupported(self):
        p=self.flac("a")
        p.rename(self.audio/"a.ogg")
        (self.audio/"b.m4a").write_bytes(b"not supported")
        self.manifest([self.track("a",filename="a.ogg"),self.track("b",filename="b.m4a")])
        r=run_music_lab(self.root,training_only=False)
        self.assertEqual([x["status"] for x in r["tracks"]],["analysis_error","unsupported_format"])

    def test_cli_and_html_no_private_metadata(self):
        self.wav("a")
        self.manifest([self.track("a"),self.track("missing")])
        cmd=[sys.executable,"-B","-m","JoLight.music_lab_batch",str(self.root),"--split","comparison"]
        raw=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(raw.returncode,0,raw.stderr)
        self.assertFalse(json.loads(raw.stdout)["complete"])
        html=subprocess.run(cmd+["--html"],capture_output=True,text=True)
        self.assertEqual(html.returncode,0,html.stderr)
        self.assertIn("<table",html.stdout)
        self.assertIn("missing",html.stdout)
        self.assertNotIn("Private",html.stdout)
        self.assertNotIn("example.invalid",html.stdout)
        self.assertNotIn(str(self.root),html.stdout)
