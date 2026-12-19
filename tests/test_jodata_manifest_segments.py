import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoData import manifest_segments as m


def fixture(n=1025):
    return {"schema": "jodata-project-cas-v1", "project": "Example",
            "files": [{"path": f"example/{i}", "size": i, "sha256": "a" * 64}
                      for i in range(n)],
            "omissions": [{"path": "excluded", "reason": "example"}]}


class ManifestSegmentsTest(unittest.TestCase):
    def setup_data(self):
        parent = fixture()
        root, blocks = m.split_manifest(m.encode(parent))
        return parent, root, blocks

    def test_roundtrip(self):
        parent, root, blocks = self.setup_data()
        self.assertEqual(len(blocks), 3)
        self.assertEqual(m.restore_manifest(root, iter(blocks), m.digest(root)), parent)

    def test_large_manifest(self):
        parent = fixture(22000)
        for row in parent["files"]:
            row["path"] += "/" + "x" * 120
        raw = m.encode(parent)
        self.assertGreater(len(raw), m.MAX_JSON)
        root, blocks = m.split_manifest(raw)
        self.assertLess(max(map(len, blocks)), m.MAX_JSON)
        self.assertEqual(m.restore_manifest(root, blocks, m.digest(root)), parent)

    def test_deterministic(self):
        parent = fixture()
        self.assertEqual(m.split_manifest(m.encode(parent)),
                         m.split_manifest(m.encode(copy.deepcopy(parent))))

    def test_bad_segments(self):
        _, root, blocks = self.setup_data()
        variants = [blocks[:-1], list(reversed(blocks)),
                    blocks + [b"x"], [blocks[0] + b" ", *blocks[1:]],
                    [blocks[0], blocks[0], blocks[2]]]
        for variant in variants:
            with self.subTest(length=len(variant)):
                with self.assertRaises(ValueError):
                    m.restore_manifest(root, variant, m.digest(root))

    def test_wrong_root_pin(self):
        _, root, blocks = self.setup_data()
        with self.assertRaisesRegex(ValueError, "root digest"):
            m.restore_manifest(root, blocks, "0" * 64)

    def test_invalid_paths_and_sizes(self):
        for path in ("../escape", "/absolute", "a//b", "C:/file", "a\\b", "a/./b"):
            parent = fixture(1)
            parent["files"][0]["path"] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                m.split_manifest(m.encode(parent))
        parent = fixture(1)
        parent["files"][0]["size"] = True
        with self.assertRaises(ValueError):
            m.split_manifest(m.encode(parent))

    def test_duplicate_and_prefix(self):
        for path in ("example/0", "example/0/child"):
            parent = fixture(2)
            parent["files"][1]["path"] = path
            with self.assertRaises(ValueError):
                m.split_manifest(m.encode(parent))

    def test_bad_json(self):
        for raw in (b'{"files":[],"files":[]}', b'{"value":NaN}', b"x" * (m.MAX_TOTAL + 1)):
            with self.assertRaises(ValueError):
                m.split_manifest(raw)

    def test_cli_readonly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            raw = m.encode(fixture())
            path.write_bytes(raw)
            command = [sys.executable, "-B", "-m", "JoData.manifest_segments", str(path)]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["files"], 1025)
            self.assertTrue(report["metadata_roundtrip"])
            self.assertFalse(report["file_restore_verified"])
            self.assertEqual(path.read_bytes(), raw)
            path.write_bytes(b"invalid")
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertEqual(path.read_bytes(), b"invalid")


if __name__ == "__main__":
    unittest.main()
