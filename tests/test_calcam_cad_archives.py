import hashlib
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1] / "JoCam" / "calcam-cad"


class CalCamArchiveTests(unittest.TestCase):
    def test_manifest_verifies_all_archived_sources_and_exact_mesh_inputs(self):
        manifest = json.loads((ROOT / "SOURCE_MANIFEST.json").read_text())
        paths = {r["path"] for r in manifest}
        self.assertEqual(len(paths), len(manifest))
        self.assertEqual(len(manifest), 25)
        for row in manifest:
            p = ROOT / row["path"]
            self.assertTrue(p.resolve().is_relative_to(ROOT.resolve()))
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), row["sha256"])
            if row["original_bytes"]:
                self.assertEqual(row["sha256"], row["original_sha256"])
        scad = [r for r in manifest if r["path"].endswith(".scad")]
        meshes = [r for r in manifest if r["path"].endswith(".stl")]
        self.assertEqual(len(scad), 7)
        self.assertEqual(len(meshes), 5)
        self.assertTrue(all(r["original_bytes"] for r in scad + meshes))
        generators = [r for r in manifest if r["path"].endswith("_modular.py")]
        self.assertEqual(len(generators), 2)
        self.assertTrue(all(not r["original_bytes"] for r in generators))
        actual = {p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*") if p.is_file()}
        self.assertEqual(actual, paths | {"README.md", "SOURCE_MANIFEST.json", "CAD_VERIFICATION.json", "modular/requirements.txt"})

    def test_report_does_not_promote_historical_multibody_parts(self):
        report = json.loads((ROOT / "CAD_VERIFICATION.json").read_text())
        self.assertFalse(report["physical_release"])
        self.assertFalse(report["surface_equivalence_proven"])
        self.assertFalse(report["hardware_changed"])
        self.assertTrue(report["existing_output_refused_preserved"])
        scad, mod = report["openscad"], report["cadquery"]
        self.assertEqual((len(scad), len(mod)), (40, 19))
        for mesh in scad + mod:
            self.assertTrue(mesh["render_watertight"])
            self.assertTrue(mesh["render_winding_consistent"])
            self.assertTrue(mesh["render_positive_volume"])
            self.assertTrue(mesh["summary_matches"])
            self.assertEqual(mesh["render_components"], mesh["archived_components"])
            self.assertLessEqual(mesh["extents_max_difference_mm"], .1)
            self.assertLessEqual(mesh["volume_difference_percent"], .5)
        multi = [(m["name"], m["render_components"]) for m in scad
                 if m["part"] != "print_plate" and m["render_components"] != 1]
        self.assertEqual(dict(multi), {
            "mount-v0.1-JoLight_fit_test": 2,
            "mount-v0.1-JoLight_cradle": 3,
            "mount-v0.1-JoLight_lens_clip": 2,
            "mount-v0.2-JoLight_lens_clip_v0.2": 2,
        })
        self.assertEqual(sum(m["exact_archived_bytes"] for m in mod), 17)
        self.assertTrue(all(m["render_components"] == 3 for m in scad if m["part"] == "print_plate"))

    def test_known_guard_revision_is_not_hidden(self):
        report = json.loads((ROOT / "CAD_VERIFICATION.json").read_text())
        mod = report["cadquery"]
        self.assertTrue(any("v0.5_CLOSE_0.0" in r["name"] for r in mod))
        self.assertFalse(any("v0.6_CLOSE_0.0" in r["name"] for r in mod))
        doc = (ROOT / "README.md").read_text()
        self.assertIn("Nicht über Personen oder", doc)
        self.assertIn("historische CLOSE-0.0-Variante nicht", doc)
        self.assertIn("reine CAD-Prüfungen", doc)


if __name__ == "__main__":
    unittest.main()
