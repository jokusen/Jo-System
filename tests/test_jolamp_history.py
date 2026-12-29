"""Verify the exact source and one required reference mesh in CAD history."""
import hashlib
import json
from pathlib import Path
import struct
import unittest

ROOT=Path(__file__).resolve().parents[1]/"JoLamp/cad/history"

class JoLampHistoricalSourceTests(unittest.TestCase):
    def test_source_manifest_and_required_mesh(self):
        manifest=json.loads((ROOT/"SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"],"jolamp-cad-history/v1")
        self.assertFalse(manifest["production_release"])
        expected={p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*")
                  if p.is_file() and p.suffix.lower() in (".scad",".stl")}
        indexed={row["path"] for row in manifest["sources"]}
        self.assertEqual(expected,indexed)
        self.assertEqual(len(indexed),8)
        for row in manifest["sources"]:
            with self.subTest(path=row["path"]):
                payload=(ROOT/row["path"]).read_bytes()
                self.assertEqual(len(payload),row["bytes"])
                self.assertEqual(hashlib.sha256(payload).hexdigest(),row["sha256"])
        path=ROOT/"v0.4/Referenz_Passring_V03d_erprobt.stl"
        payload=path.read_bytes()
        count=struct.unpack_from("<I",payload,80)[0]
        self.assertGreater(count,0)
        self.assertEqual(len(payload),84+50*count)
        self.assertEqual(hashlib.sha256(payload).hexdigest(),
                         "8172a0631fe74c5faee62ea0a2e8ec1bd242f9ded7c68c75760ece4e1d2ccabb")
        self.assertIn('import("Referenz_Passring_V03d_erprobt.stl"',
                      (ROOT/"v0.4/JoLamp_V04_Gehaeuse.scad").read_text())

    def test_distinguish_historical_draft_from_confirmed_ring(self):
        manifest=json.loads((ROOT/"SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
        self.assertIn("V1.19",manifest["superseded_draft"])
        self.assertIn("51.25",manifest["superseded_draft"])
        self.assertIn("50.70",manifest["superseded_draft"])
        report=json.loads((ROOT/"CAD_VERIFICATION.json").read_text(encoding="utf-8"))
        self.assertFalse(report["physical_test_performed"])
        self.assertEqual(len(report["exports"]),28)
        self.assertTrue(all(item["mesh_valid"] for item in report["exports"]))
        compared=[r for r in report["exports"] if "archived_sha256" in r]
        self.assertEqual(len(compared),23)
        self.assertTrue(all(r["dimensions_within_0_1_mm"] and r["volume_within_0_5_percent"] for r in compared))
