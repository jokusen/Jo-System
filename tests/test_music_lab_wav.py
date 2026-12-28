import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch

from JoLight.music_lab_wav import analyze_track
from JoLight.music_lab import evaluate_track


REFERENCE=dict(expected_mode="Rock", expected_bpm=None,
               expected_sections=[], use_for_training=False)


class MusicLabWavTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"signal.wav"

    def write(self, frames=48001, silence=False, rate=16000, channels=1):
        # Non-musical deterministic alternating test pulses, no audio assets.
        samples=[0 if silence else (5000 if (n//37)%2 else -5000)
                 for n in range(frames)]
        with wave.open(str(self.path),"wb") as w:
            w.setparams((channels,2,rate,0,"NONE","not compressed"))
            w.writeframes(struct.pack("<"+"h"*(frames*channels),
                                      *(s for s in samples for _ in range(channels))))

    def test_end_to_end_and_score_contract(self):
        self.write(channels=2)
        r=analyze_track(self.path,REFERENCE)
        self.assertEqual(r["status"],"analyzed")
        self.assertEqual(r["metrics"]["duration"],48001/16000)
        self.assertEqual(r["metrics"]["analysis_blocks"],24)
        self.assertEqual(sum(r["metrics"]["sections"].values()),24)
        self.assertEqual(r["metrics"]["unsafe_hits"],0)
        self.assertEqual(r["evaluation"],evaluate_track(r["metrics"],REFERENCE))
        self.assertIsNotNone(r["evaluation"]["score"])
        self.assertFalse(r["hardware_verified"])
        self.assertFalse(r["output_enabled"])
        self.assertNotIn(str(self.path),json.dumps(r))

    def test_repeat_and_overlay_independence(self):
        self.write()
        first=analyze_track(self.path,REFERENCE)
        overlay=Path(self.temp.name)/"overlay.json"
        overlay.write_text('{"overrides":{"rock_verse":{"intensity_scale":0}}}')
        with patch.dict(os.environ,{"JOLIGHT_RECIPE_OVERLAY":str(overlay)}):
            self.assertEqual(first,analyze_track(self.path,REFERENCE))
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()),
                         ["overlay.json","signal.wav"])

    def test_silence_no_score(self):
        self.write(silence=True)
        r=analyze_track(self.path,REFERENCE)
        self.assertEqual(r["status"],"no_signal")
        self.assertIsNone(r["evaluation"])
        self.assertEqual(r["signal_peak"],0.0)

    def test_short_no_score(self):
        self.write(frames=1600)
        r=analyze_track(self.path,REFERENCE)
        self.assertEqual(r["status"],"insufficient_analysis")
        self.assertIsNone(r["evaluation"]["score"])

    def test_truncated_does_not_return_partial_result(self):
        self.write()
        self.path.write_bytes(self.path.read_bytes()[:-2])
        with self.assertRaises((ValueError,EOFError,wave.Error)):
            analyze_track(self.path,REFERENCE)

    def test_invalid_reference_before_open(self):
        with self.assertRaises(ValueError):
            analyze_track(self.path,{**REFERENCE,"use_for_training":"false"})

    def test_bounds_and_symlink(self):
        self.write()
        with patch("JoLight.music_lab_wav.MAX_SECONDS",1):
            with self.assertRaises(ValueError):
                analyze_track(self.path,REFERENCE)
        alias=self.path.with_name("alias.wav")
        alias.symlink_to(self.path)
        with self.assertRaises(ValueError):
            analyze_track(alias,REFERENCE)

    def test_cli_json_only(self):
        self.write()
        r=subprocess.run([sys.executable,"-B","-m","JoLight.music_lab_wav",
                          str(self.path),"--mode","Rock"],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"],"analyzed")
        self.assertNotIn(str(self.path),r.stdout)
