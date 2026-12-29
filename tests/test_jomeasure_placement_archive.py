"""Reproduce the original PCB01 placement data without editing archived inputs."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ARCHIVE = Path(__file__).resolve().parents[1] / "JoMeasure/hardware/pcb01-v1.3-placement-archive"
GENERATED = ("netlist_v1_3.json", "placement.json", "placement_checks.json", "Platzierung.svg", "Bauteile.csv")

class JoMeasurePlacementArchive(unittest.TestCase):
    def generate(self, source, dest):
        return subprocess.run([sys.executable, "-B", str(source), "--output-dir", str(dest)],
            capture_output=True, text=True, timeout=30, check=False)

    def test_existing_destination_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            script = folder / "script.py"
            shutil.copyfile(ARCHIVE / "make_data.py", script)
            dest = folder / "existing"
            dest.mkdir()
            sentinel = dest / "netlist_v1_3.json"
            sentinel.write_bytes(b"untouched")
            result = self.generate(script, dest)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(sentinel.read_bytes(), b"untouched")
            self.assertEqual(set(folder.iterdir()), {dest, script})

    def test_fresh_output_matches_all_original_files(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            script = folder / "script.py"
            shutil.copyfile(ARCHIVE / "make_data.py", script)
            dest = folder / "new"
            result = self.generate(script, dest)
            self.assertEqual(result.returncode, 0, result.stderr)
            for name in GENERATED:
                self.assertEqual((dest / name).read_bytes(), (ARCHIVE / name).read_bytes())
            self.assertEqual(set(folder.iterdir()), {dest, script})

    def test_manifest(self):
        manifest = json.loads((ARCHIVE / "SOURCE_MANIFEST.json").read_text())
        for record in manifest["published"]:
            with self.subTest(path=record["path"]):
                self.assertEqual(hashlib.sha256((ARCHIVE / record["path"]).read_bytes()).hexdigest(),record["sha256"])

    def test_documented_drc_is_not_a_fabrication_pass(self):
        report = json.loads((ARCHIVE / "VERIFICATION.json").read_text())
        self.assertEqual(report["status"],"NO_GO_UNROUTED")
        self.assertEqual(report["matched_pads"],91)
        self.assertEqual(report["tracks"],0)
        self.assertGreater(report["unconnected_items"],0)
        self.assertTrue(any(x["type"]=="courtyards_overlap" and x["count"]>0 for x in report["drc"]))
