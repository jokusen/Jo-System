"""Integrity checks for the original historical source packages; no hardware."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

JO_LAMP = Path(__file__).resolve().parents[1] / "JoLamp"
CAD = JO_LAMP / "cad/early-history"
PCB = JO_LAMP / "hardware/v0.5-e0-archive"

class JoLampArchives(unittest.TestCase):
    def test_original_cad_sources(self):
        manifest = json.loads((CAD / "SOURCE_MANIFEST.json").read_text())
        self.assertEqual(len(manifest),5)
        for record in manifest:
            self.assertEqual(sha256((CAD / record["path"]).read_bytes()).hexdigest(),record["sha256"])

    def test_original_electronic_archive_sources(self):
        manifest = json.loads((PCB / "SOURCE_MANIFEST.json").read_text())
        self.assertEqual(len(manifest["files"]),18)
        for record in manifest["files"]:
            with self.subTest(path=record["path"]):
                self.assertEqual(sha256((PCB / record["path"]).read_bytes()).hexdigest(), record["published_sha256"])
                if record["path"].endswith((".kicad_sch",".kicad_pcb",".kicad_mod")):
                    self.assertEqual(record["published_sha256"],record["original_sha256"])

    def test_critical_historical_netlist_mismatch_is_not_hidden(self):
        result = json.loads((PCB / "VERIFICATION.json").read_text())
        self.assertEqual(result["status"],"NO_GO_ELECTRICAL_NETLIST_MISMATCH")
        self.assertEqual(result["expected_pins"], result["matched_pins"] + len(result["mismatches"]))
        self.assertEqual(result["matched_pins"],3)
        self.assertTrue(any(x["expected"]=="GND" and x["observed"]=="5V_ESP" for x in result["mismatches"]))
        self.assertEqual(sum(v["count"] for v in result["erc"]),69)

    def test_cad_report_labels_geometry_comparison_only(self):
        result = json.loads((CAD / "VERIFICATION.json").read_text())
        self.assertEqual(len(result["checks"]),18)
        for c in result["checks"]:
            self.assertTrue(c["watertight"] and c["winding_consistent"])
            self.assertEqual(c["bodies"],1)
            self.assertGreater(c["volume_mm3"],0)
            self.assertTrue(c["comparison_within_tolerances"])
