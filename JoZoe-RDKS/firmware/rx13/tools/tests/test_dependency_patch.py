"""A disposable two-file patch exercises the same exact-hash apply gate."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "prepare_rtl433.py"
spec = importlib.util.spec_from_file_location("rx13_prepare_patch", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def digest(data):
    return hashlib.sha256(data).hexdigest()

class DependencyPatchTest(unittest.TestCase):
    def test_exact_hash_apply_idempotence_and_reject_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            dep = root / "dep"
            (dep/"src").mkdir(parents=True)
            a,b = dep/"src/a.cpp",dep/"src/b.cpp"
            a.write_bytes(b"old-a\n")
            b.write_bytes(b"old-b\n")
            patchfile = root/"test.patch"
            patchfile.write_text(
                "diff --git a/src/a.cpp b/src/a.cpp\n"
                "--- a/src/a.cpp\n+++ b/src/a.cpp\n@@ -1 +1 @@\n-old-a\n+new-a\n"
                "diff --git a/src/b.cpp b/src/b.cpp\n"
                "--- a/src/b.cpp\n+++ b/src/b.cpp\n@@ -1 +1 @@\n-old-b\n+new-b\n")
            pre={"src/a.cpp":digest(b"old-a\n"),"src/b.cpp":digest(b"old-b\n")}
            post={"src/a.cpp":digest(b"new-a\n"),"src/b.cpp":digest(b"new-b\n")}
            with patch.object(m,"PRE",pre), patch.object(m,"POST",post), patch.object(m,"PATCH",patchfile):
                self.assertEqual(m.prepare(dep),"PATCHED")
                self.assertEqual(a.read_bytes(),b"new-a\n")
                self.assertEqual(b.read_bytes(),b"new-b\n")
                self.assertEqual(m.prepare(dep),"ALREADY_PATCHED")
                b.write_bytes(b"unexpected\n")
                with self.assertRaises(ValueError):m.prepare(dep)
                self.assertEqual(a.read_bytes(),b"new-a\n")
                self.assertEqual(b.read_bytes(),b"unexpected\n")
