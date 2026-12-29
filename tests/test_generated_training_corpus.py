"""Original local synthetic corpus; no external music or device access."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

from JoLight.music_corpus import corpus_status, load_manifest
from JoLight.music_lab_batch import run_music_lab

ROOT=Path(__file__).resolve().parents[1]


class GeneratedCorpusTest(unittest.TestCase):
    def invoke(self, root):
        return subprocess.run([sys.executable,"-B","-m",
                               "training_music.generate_cc0_training_tracks",str(root)],
                              cwd=ROOT, capture_output=True, text=True, timeout=100)

    def test_existing_root_is_not_written(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            (root/"marker").write_bytes(b"keep")
            result=self.invoke(root)
            self.assertEqual(result.returncode,2,result.stderr)
            self.assertEqual(list(root.iterdir()),[root/"marker"])
            self.assertEqual((root/"marker").read_bytes(),b"keep")

    def test_generated_corpus_and_existing_public_batch(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)/"corpus"
            result=self.invoke(root)
            self.assertEqual(result.returncode,0,result.stderr)
            tracks=load_manifest(root)
            self.assertEqual({t.id for t in tracks},{"jolight_cc0_dinner","jolight_cc0_rock","jolight_cc0_party"})
            self.assertTrue(all(t.source_url=="local-generated" and t.license=="CC0 1.0"
                                and t.use_for_training for t in tracks))
            self.assertEqual({t.expected_bpm for t in tracks},{84,116,128})
            self.assertTrue(corpus_status(root)["all_files_present"])
            hashes={}
            for t in tracks:
                path=t.local_path(root)
                hashes[t.id]=hashlib.sha256(path.read_bytes()).hexdigest()
                with wave.open(str(path),"rb") as wav:
                    self.assertEqual((wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getnframes()),
                                     (1,2,48000,30*48000))
                    self.assertNotEqual(wav.readframes(48000),b"\x00"*96000)
            self.assertEqual(len(set(hashes.values())),3)
            report=run_music_lab(root,training_only=True)
            self.assertEqual(report["scored"],3,report["statuses"])
            self.assertTrue(report["complete"])
            self.assertTrue(report["overall_ok"])
            self.assertFalse(report["hardware_verified"])
            self.assertFalse(report["independent_validation"])
            self.assertFalse(report["rights_verified"])
            self.assertFalse(report["output_enabled"])
            self.assertEqual(self.invoke(root).returncode,2)
            for t in tracks:
                self.assertEqual(hashlib.sha256(t.local_path(root).read_bytes()).hexdigest(),hashes[t.id])

    def test_manifest_has_only_generatable_originals(self):
        tracks=load_manifest(ROOT)
        self.assertEqual(len(tracks),3)
        self.assertTrue(all(t.source_url=="local-generated" and t.use_for_training for t in tracks))
