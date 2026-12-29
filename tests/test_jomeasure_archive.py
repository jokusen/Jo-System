"""Reproduce the original five-board archived analytical models, not hardware acceptance."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ARCHIVE = Path(__file__).resolve().parents[1] / "JoMeasure/hardware/archive-2026-12-04"
BOARDS = ["JoMeasure_PCB01_V0_2"] + [f"JoMeasure_PCB{i:02d}_V0_1" for i in range(2, 6)]

class JoMeasureArchiveTests(unittest.TestCase):
    def run_converter(self, src, dst):
        return subprocess.run(
            [sys.executable, "-B", str(ARCHIVE / "convert_legacy.py"), str(src), str(dst)],
            check=False, capture_output=True, text=True, timeout=30
        )

    def test_converter_rejects_existing_output(self):
        with tempfile.TemporaryDirectory() as working:
            dst = Path(working) / "existing"
            dst.mkdir()
            existing = dst / "PCB01.kicad_sch"
            existing.write_text("unchanged", encoding="utf-8")
            result = self.run_converter(ARCHIVE / "legacy" / BOARDS[0], dst)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(existing.read_text(encoding="utf-8"), "unchanged")

    def test_all_five_models_reproduce_original_output(self):
        for name in BOARDS:
            with self.subTest(board=name):
                folder = ARCHIVE / "legacy" / name
                result = subprocess.run([sys.executable, "-B", str(folder / "Pruefmodell.py")],
                    check=True, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.stdout.strip(), (folder / "Pruefergebnisse.txt").read_text().strip())

    def test_original_converter_matches_all_archived_pin_maps(self):
        total = 0
        with tempfile.TemporaryDirectory() as working:
            for name in BOARDS:
                with self.subTest(board=name):
                    source = ARCHIVE / "legacy" / name
                    dst = Path(working) / name
                    result = self.run_converter(source, dst)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    actual = json.loads((dst / "legacy_resolved.json").read_text())
                    expected = json.loads((ARCHIVE / "native" / name / "legacy_resolved.json").read_text())
                    self.assertEqual(actual, expected)
                    total += sum(len(entry["pins"]) for entry in actual.values())
        self.assertEqual(total, 463)

    def test_archived_file_hashes(self):
        manifest = json.loads((ARCHIVE / "SOURCE_MANIFEST.json").read_text())
        for path, digest in manifest["published_sha256"].items():
            with self.subTest(path=path):
                self.assertEqual(sha256((ARCHIVE / path).read_bytes()).hexdigest(), digest)
