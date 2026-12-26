import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoLight import music_corpus as corpus
from JoLight.music_lab import evaluate_batch


class CorpusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root / "training_music"
        self.audio = self.base / "audio"
        self.audio.mkdir(parents=True)

    def track(self, id="a", **fields):
        return {"id": id, "title": "Synthetic example", "use_for_training": False,
                "expected_mode": "Rock", "expected_bpm": 120,
                "expected_sections": ["break", "drop"], **fields}

    def write(self, tracks):
        (self.base / "manifest.json").write_text(json.dumps({"tracks": tracks}), encoding="utf-8")

    def test_inventory_and_music_lab_reference(self):
        self.write([self.track("train", use_for_training=True), self.track("test"), self.track("missing")])
        (self.audio / "train.wav").write_bytes(b"synthetic placeholder, not audio")
        (self.audio / "test.wav").touch()
        r = corpus.corpus_status(self.root)
        self.assertEqual([x["status"] for x in r["tracks"]], ["present_unverified", "empty", "missing"])
        self.assertFalse(r["independent_validation"])
        self.assertFalse(r["audio_verified"])
        self.assertEqual(r["tracks"][0]["reference"]["expected_mode"], "Rock")
        rows = [{"reference": t["reference"], "metrics": None} for t in r["tracks"]]
        self.assertEqual(evaluate_batch(rows, training_only=False)["listed"], 2)

    def test_traversal_and_boolean_coercion_rejected(self):
        for name in ("../../outside.wav", "/tmp/file.wav", "C:\\file.wav", "a/b.wav", "CON.wav"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                corpus.CorpusTrack.from_dict(self.track(filename=name))
        for flag in ("use_for_training", "redistribute_with_jolight"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                corpus.CorpusTrack.from_dict(self.track(**{flag:"false"}))

    def test_duplicate_manifest_identity_and_filename(self):
        for items in ([self.track("a"), self.track("A")],
                      [self.track("a",filename="same.wav"), self.track("b",filename="SAME.WAV")]):
            self.write(items)
            with self.assertRaises(ValueError):
                corpus.corpus_status(self.root)

    def test_symlink_not_counted(self):
        outside = self.root / "outside.wav"
        outside.write_bytes(b"private test placeholder")
        (self.audio / "a.wav").symlink_to(outside)
        self.write([self.track()])
        self.assertEqual(corpus.corpus_status(self.root)["tracks"][0]["status"], "not_regular")

    def test_cross_split_same_inode_not_qualified(self):
        (self.audio / "a.wav").write_bytes(b"synthetic placeholder")
        os.link(self.audio / "a.wav", self.audio / "b.wav")
        self.write([self.track("a", use_for_training=True), self.track("b")])
        r = corpus.corpus_status(self.root)
        self.assertEqual([t["status"] for t in r["tracks"]], ["shared_file_identity", "shared_file_identity"])
        self.assertFalse(r["all_files_present"])

    def test_cli_no_paths_or_urls_and_missing_manifest_fails(self):
        self.write([self.track(source_url="https://example.invalid/private")])
        run = subprocess.run([sys.executable,"-B","-m","JoLight.music_corpus",str(self.root)],
                             capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertNotIn(str(self.root),run.stdout)
        self.assertNotIn("example.invalid",run.stdout)
        self.assertEqual(json.loads(run.stdout)["tracks"][0]["status"],"missing")
        (self.base / "manifest.json").unlink()
        run = subprocess.run([sys.executable,"-B","-m","JoLight.music_corpus",str(self.root)],
                             capture_output=True,text=True)
        self.assertEqual(run.returncode,2)
        self.assertEqual(run.stdout,"")

    def test_invalid_expected_values(self):
        for fields in ({"expected_bpm":True},{"expected_bpm":float("inf")},
                       {"training_weight":False},{"expected_sections":"break"}):
            with self.assertRaises(ValueError):
                corpus.CorpusTrack.from_dict(self.track(**fields))
