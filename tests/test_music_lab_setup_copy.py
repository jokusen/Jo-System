# SPDX-License-Identifier: EUPL-1.2
"""Original local setup Music Lab capability, entirely virtual."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

import numpy as np

from JoLight.music_lab_wav import analyze_track, analyze_local_audio, load_setup_copy
from JoLight.music_lab_batch import run_music_lab, render_html

REF = dict(expected_mode="Rock", expected_bpm=None, expected_sections=[], use_for_training=False)


def snapshot():
    return {
        "patch": {"fixtures": [
            {"name": "Private static", "profile": "superfly_5", "address": 101,
             "device_instance_id": "Private synthetic fixture identity"},
            {"name": "Inactive spot", "profile": "spotone_11", "address": 101, "enabled": False},
            {"name": "Manual fog", "profile": "hz200_2", "address": 201},
        ]},
        "room": {
            "room": {"name": "Private room", "width": 8, "depth": 6, "height": 3},
            "zones": [{"name": "room", "label": "Private room", "x": 0, "y": 0, "width": 8, "depth": 6}],
            "fixtures": [{"name": "Private static", "kind": "effect", "x": 2, "y": 1, "z": 2.5,
                          "target_zone": "room"}],
        },
    }


class MusicSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.audio = self.root/"training_music"/"audio"
        self.audio.mkdir(parents=True)
        self.wav = self.audio/"example.wav"
        with wave.open(str(self.wav), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            # Numerical square-wave fixture, not a recording or composition.
            w.writeframes(np.where(np.arange(48001)//37%2, 5000, -5000).astype("<i2").tobytes())
        manifest = {"tracks": [{"id":"example","title":"Private title","artist":"Private artist",
                               "source_url":"https://example.invalid","filename":"example.wav",
                               "expected_mode":"Rock","use_for_training":False}]}
        (self.audio.parent/"manifest.json").write_text(json.dumps(manifest),encoding="utf-8")

    def test_virtual_setup_is_used_and_manual_devices_excluded(self):
        raw = snapshot()
        self.assertTrue(analyze_track(self.wav, REF)["virtual_reference_setup"])
        result = analyze_track(self.wav, REF, setup=raw)
        self.assertEqual(result["status"], "analyzed")
        self.assertFalse(result["virtual_reference_setup"])
        self.assertEqual(result["setup_scope"], "local_copy")
        self.assertEqual(result["fixture_counts"],
                         {"lights":1,"moving":0,"manual_excluded":1,"disabled":1})
        self.assertEqual(result["metrics"]["movement_mean"], 0.)
        self.assertEqual(result["metrics"]["unsafe_hits"], 0)
        self.assertFalse(result["output_enabled"])
        self.assertFalse(result["hardware_verified"])
        self.assertEqual(raw, snapshot())
        self.assertNotIn("Private",json.dumps(result))
        self.assertNotIn(str(self.root),json.dumps(result))

    def test_matched_moving_pose_really_changes_analysis(self):
        raw=snapshot()
        raw["patch"]["fixtures"][0].update(profile="spotone_11")
        raw["room"]["fixtures"][0].update(kind="moving_spot")
        result=analyze_track(self.wav,REF,setup=raw)
        self.assertEqual(result["fixture_counts"]["moving"],1)
        self.assertGreater(result["metrics"]["movement_mean"],0)
        raw["room"]["fixtures"]=[]
        with self.assertRaisesRegex(ValueError,"pose"):
            analyze_track(self.wav,REF,setup=raw)

    def test_invalid_or_no_lighting_setup_fails_before_audio(self):
        for bad in ("overlap","no_lights","wrong_universe","bad_geometry"):
            raw=snapshot()
            if bad=="overlap":
                raw["patch"]["fixtures"][1]["enabled"]=True
            elif bad=="no_lights":
                raw["patch"]["fixtures"][0]["enabled"]=False
            elif bad=="wrong_universe":
                raw["patch"]["fixtures"][0]["universe"]=2
            else:
                raw["room"]["room"]["width"]=float("nan")
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                analyze_track(self.root/"missing.wav", REF, setup=raw)

    def test_batch_and_html_label_actual_virtual_scope(self):
        result=run_music_lab(self.root,training_only=False,setup=snapshot())
        self.assertTrue(result["complete"])
        self.assertEqual(result["setup_scope"],"local_copy")
        self.assertFalse(result["tracks"][0]["analysis"]["virtual_reference_setup"])
        self.assertIn("lokale Aufbaukopie",render_html(result))
        self.assertIn("1 Leuchten · 0 beweglich · 1 manuell ausgeschlossen · 1 deaktiviert",render_html(result))
        self.assertNotIn("Private", render_html(result))
        self.assertIn("fiktive Referenz",render_html(run_music_lab(self.root,training_only=False)))

    def test_lossless_decoder_uses_same_local_setup(self):
        import soundfile as sf
        flac=self.audio/"example.flac"
        pcm,rate=sf.read(self.wav,dtype="int16")
        sf.write(flac,pcm,rate,subtype="PCM_16")
        wav=analyze_track(self.wav,REF,setup=snapshot())
        other=analyze_local_audio(flac,REF,setup=snapshot())
        self.assertEqual(other["setup_scope"],"local_copy")
        self.assertEqual(other["metrics"],wav["metrics"])
        self.assertEqual(other["evaluation"],wav["evaluation"])
        copy=self.root/"setup.json"
        copy.write_text(json.dumps(snapshot()),encoding="utf-8")
        run=subprocess.run([sys.executable,"-B","-m","JoLight.music_lab_wav",str(flac),
                            "--mode","Rock","--setup-copy",str(copy)],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(run.stdout)["metrics"],wav["metrics"])

    def test_regular_setup_copy_can_be_read_by_file_identity(self):
        target=self.root/"setup.json"
        target.write_text(json.dumps(snapshot()),encoding="utf-8")
        self.assertEqual(load_setup_copy(target),snapshot())

    def test_copy_loader_rejects_nonregular_or_oversized_input(self):
        target=self.root/"setup.json"
        alias=self.root/"alias.json"
        target.write_text(json.dumps(snapshot()),encoding="utf-8")
        alias.symlink_to(target)
        with self.assertRaises(ValueError):
            load_setup_copy(alias)
        target.write_bytes(b" "* (1024*1024+1))
        with self.assertRaises(ValueError):
            load_setup_copy(target)

    def test_cli_explicit_copy_and_no_change(self):
        config=self.root/"setup.json"
        config.write_text(json.dumps(snapshot()),encoding="utf-8")
        before=config.read_bytes(); wav_before=self.wav.read_bytes()
        commands=[
            [sys.executable,"-B","-m","JoLight.music_lab_wav",str(self.wav),
             "--mode","Rock","--setup-copy",str(config)],
            [sys.executable,"-B","-m","JoLight.music_lab_batch",str(self.root),
             "--split","comparison","--setup-copy",str(config)],
        ]
        for cmd in commands:
            run=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual(json.loads(run.stdout)["setup_scope"],"local_copy")
            self.assertNotIn(str(self.root),run.stdout)
            self.assertNotIn("Private",run.stdout)
        self.assertEqual(config.read_bytes(),before)
        self.assertEqual(self.wav.read_bytes(),wav_before)
        config.write_text('{"patch":{},"patch":{},"room":{}}',encoding="utf-8")
        invalid=subprocess.run(commands[0],capture_output=True,text=True)
        self.assertEqual(invalid.returncode,2)
        self.assertEqual(invalid.stdout,"")
        config.write_text("null",encoding="utf-8")
        null_run=subprocess.run(commands[0],capture_output=True,text=True)
        self.assertEqual(null_run.returncode,2)
        self.assertEqual(null_run.stdout,"")
