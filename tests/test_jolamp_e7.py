# SPDX-License-Identifier: EUPL-1.2
"""Offline verification of the preserved E7 design; no physical validation."""
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1] / "JoLamp/hardware/v0.5-e7"
spec = importlib.util.spec_from_file_location("jolamp_e7_audit", ROOT / "audit_e7.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class E7Archive(unittest.TestCase):
    def setUp(self):
        self.board = (ROOT / "hardware/JoLamp_Control_V0_5.kicad_pcb").read_text()
        self.reference = json.loads((ROOT / "NETLIST_REFERENCE.json").read_text())

    def test_exact_native_sources(self):
        manifest = json.loads((ROOT / "SOURCE_MANIFEST.json").read_text())
        self.assertEqual(manifest["status"], "NO_GO_NOT_FOR_MANUFACTURE")
        files = {p.relative_to(ROOT).as_posix() for p in (ROOT / "hardware").rglob("*") if p.is_file()}
        self.assertEqual(files, set(manifest["originals"]))
        self.assertEqual(len(files), 7)
        for path, record in manifest["originals"].items():
            data = (ROOT / path).read_bytes()
            self.assertEqual(len(data), record["bytes"])
            self.assertEqual(hashlib.sha256(data).hexdigest(), record["sha256"])

    def test_board_matches_fresh_export_reference(self):
        result = audit.compare(self.board, self.reference)
        self.assertEqual(result, {"components": 13, "assigned_pads": 37,
                                  "no_connect_pads": 16, "mounting_holes": 4,
                                  "track_segments": 282})

    def test_board_rejects_connected_no_connect_pad(self):
        # Work on an actual parsed footprint; U1 pin 3 is declared unused.
        parsed = audit.sexpr(self.board)
        fp = next(f for f in audit.children(parsed, "footprint") if f[1].startswith("JoLamp:"))
        pad = next(p for p in audit.children(fp, "pad") if p[1] == "3")
        pad.append(["net", "9", "GND"])
        with self.assertRaisesRegex(ValueError, "pad map"):
            audit.compare_parsed(parsed, self.reference)

    def test_board_rejects_missing_footprint(self):
        parsed = audit.sexpr(self.board)
        fp = next(f for f in audit.children(parsed, "footprint") if f[1].startswith("JoLamp:"))
        parsed.remove(fp)
        with self.assertRaisesRegex(ValueError, "components"):
            audit.compare_parsed(parsed, self.reference)

    def test_board_rejects_duplicate_reference(self):
        parsed = audit.sexpr(self.board)
        fp = next(f for f in audit.children(parsed, "footprint") if f[1].startswith("JoLamp:"))
        parsed.append(fp)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            audit.compare_parsed(parsed, self.reference)

    def test_export_rejects_duplicate_pin(self):
        root = ET.fromstring('''<export><components><comp ref="J1"><value>X</value>
            <footprint>Test:Foot</footprint></comp></components><nets>
            <net name="/GND"><node ref="J1" pin="1"/></net>
            <net name="/VCC"><node ref="J1" pin="1"/></net></nets></export>''')
        with self.assertRaisesRegex(ValueError, "duplicate"):
            audit.schematic_map(root)
