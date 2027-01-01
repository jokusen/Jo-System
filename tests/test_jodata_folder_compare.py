import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from JoData import folder_compare


class FolderCompareTest(unittest.TestCase):
    def run_cli(self, source, copy):
        return subprocess.run(
            [sys.executable, "-B", "-m", "JoData.folder_compare", str(source), str(copy)],
            capture_output=True, text=True, check=False,
        )

    def test_equal_folders(self):
        with tempfile.TemporaryDirectory() as root:
            a, b = [Path(root) / name for name in ("source", "copy")]
            for folder in (a, b):
                folder.mkdir()
                (folder / "test.txt").write_bytes(b"same")
            result = self.run_cli(a, b)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["matching"], ["test.txt"])

    def test_real_files_are_compared_without_changes(self):
        with tempfile.TemporaryDirectory() as root:
            a, b = [Path(root) / name for name in ("source", "copy")]
            for folder in (a, b):
                (folder / "nested").mkdir(parents=True)
                (folder / "nested" / "same.txt").write_bytes(b"same")
            (a / "diff.txt").write_bytes(b"abcd")
            (b / "diff.txt").write_bytes(b"abce")
            (a / "missing.txt").write_bytes(b"")
            (b / "extra.txt").write_bytes(b"extra")
            result = self.run_cli(a, b)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout), {
                "matching": ["nested/same.txt"], "mismatched": ["diff.txt"],
                "missing": ["missing.txt"], "extra": ["extra.txt"],
            })
            self.assertEqual((a / "diff.txt").read_bytes(), b"abcd")
            self.assertEqual((b / "diff.txt").read_bytes(), b"abce")
            self.assertTrue((a / "missing.txt").is_file())
            self.assertFalse((b / "missing.txt").exists())

    def test_missing_folder_fails_without_partial_report(self):
        with tempfile.TemporaryDirectory() as root:
            result = self.run_cli(Path(root), Path(root) / "missing")
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("Vergleich abgebrochen", result.stderr)

    def test_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory() as root:
            a, b = [Path(root) / name for name in ("source", "copy")]
            a.mkdir()
            b.mkdir()
            target = Path(root) / "outside.txt"
            target.write_bytes(b"outside")
            try:
                (a / "link").symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable")
            result = self.run_cli(a, b)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("Link", result.stderr)

    def test_changes_after_source_hash_abort_without_false_matching_report(self):
        for change in ("content", "new_file", "replaced_directory"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as root:
                a,b=(Path(root)/name for name in ("source","copy"))
                for folder in (a,b):
                    (folder/"nested").mkdir(parents=True)
                    (folder/"nested"/"item.txt").write_bytes(b"same")
                original_digest=folder_compare._digest
                changed=False
                def digest(path,before):
                    nonlocal changed
                    if path.is_relative_to(b) and not changed:
                        changed=True
                        if change=="content":
                            (a/"nested"/"item.txt").write_bytes(b"diff")
                        elif change=="new_file":
                            (a/"nested"/"new.txt").write_bytes(b"new")
                        else:
                            (a/"nested").rename(Path(root)/"moved")
                            (a/"nested").mkdir()
                            (a/"nested"/"item.txt").write_bytes(b"same")
                    return original_digest(path,before)
                stdout,stderr=io.StringIO(),io.StringIO()
                with patch.object(folder_compare,"_digest",side_effect=digest), \
                     patch.object(sys,"argv",["folder_compare",str(a),str(b)]), \
                     contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(stderr):
                    rc=folder_compare.main()
                self.assertTrue(changed)
                self.assertEqual(rc,2)
                self.assertEqual(stdout.getvalue(),"")
                self.assertIn("Vergleich abgebrochen",stderr.getvalue())
                self.assertEqual((b/"nested"/"item.txt").read_bytes(),b"same")


if __name__ == "__main__":
    unittest.main()
