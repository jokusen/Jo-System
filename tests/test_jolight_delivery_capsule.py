from __future__ import annotations

import base64
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from JoLight.delivery.delivery_capsule import (
    BEGIN, CapsuleError, END, bundle_metadata, decode_capsule, render_capsule,
    verify_index, main,
)
from JoLight.delivery.validate_delivery_bundle import BundleError, validate_bundle, loads_bundle


def sample_bundle() -> dict:
    text = "hello\n"
    return {
        "schema": "jolight-delivery-v1",
        "repository": "example/Jo-System",
        "parent_sha": "1" * 40,
        "target_branch": "p0/example",
        "scope": "capsule-test-v1",
        "commit_message": "Test capsule",
        "files": [
            {
                "path": "demo.txt",
                "action": "add",
                "mode": "100644",
                "sha256": hashlib.sha256(text.encode()).hexdigest(),
                "content_utf8": text,
            }
        ],
        "tests": [{"name": "unit", "status": "PASS"}],
        "hardware_action": "NONE",
    }


def init_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "test"], check=True)


def delivery_index_entries(root: Path) -> dict[str, str]:
    """Return stage-0 object IDs without passing manifest paths to Git."""
    raw = subprocess.check_output(["git", "-C", str(root), "ls-files", "--stage", "-z"])
    result = {}
    for record in filter(None, raw.split(b"\0")):
        metadata, path = record.split(b"\t", 1)
        _mode, oid, stage = metadata.split(b" ")
        if stage == b"0":
            result[path.decode("utf-8")] = oid.decode("ascii")
    return result


class CapsuleTests(unittest.TestCase):
    def test_round_trip_is_deterministic_and_exact(self):
        raw = json.dumps(sample_bundle(), sort_keys=True, separators=(",", ":")).encode()
        first = render_capsule(raw)
        second = render_capsule(raw)
        self.assertEqual(first, second)
        self.assertEqual(decode_capsule(first), raw)

    def test_truncated_capsule_is_rejected(self):
        raw = json.dumps(sample_bundle()).encode()
        capsule = render_capsule(raw).replace(END + "\n", "")
        with self.assertRaises(CapsuleError):
            decode_capsule(capsule)

    def test_modified_payload_is_rejected(self):
        raw = json.dumps(sample_bundle()).encode()
        lines = render_capsule(raw).splitlines()
        payload = list(lines[1])
        payload[5] = "A" if payload[5] != "A" else "B"
        lines[1] = "".join(payload)
        with self.assertRaises(CapsuleError):
            decode_capsule("\n".join(lines) + "\n")

    def test_expected_hash_is_enforced(self):
        raw = json.dumps(sample_bundle()).encode()
        capsule = render_capsule(raw)
        with self.assertRaises(CapsuleError):
            decode_capsule(capsule, expected_sha256="0" * 64)

    def test_concatenated_gzip_stream_is_rejected(self):
        raw = json.dumps(sample_bundle(), separators=(",", ":")).encode()
        compressed = gzip.compress(raw, compresslevel=9, mtime=0) + gzip.compress(b"extra", mtime=0)
        header = (
            f"{BEGIN} encoding=gzip+base64 "
            f"bundle_sha256={hashlib.sha256(raw).hexdigest()} bundle_size={len(raw)} "
            f"compressed_sha256={hashlib.sha256(compressed).hexdigest()} "
            f"compressed_size={len(compressed)}"
        )
        capsule = header + "\n" + base64.b64encode(compressed).decode() + "\n" + END + "\n"
        with self.assertRaisesRegex(CapsuleError, "trailing gzip data"):
            decode_capsule(capsule)

    def test_control_paths_are_rejected(self):
        for path in (
            ".github/actions/evil/action.yml",
            ".git/evil",
            ".gitmodules",
            "firmware/calcam/AGENTS.md",
            "src/.gitattributes",
            "bad\nname.py",
        ):
            with self.subTest(path=path):
                bundle = sample_bundle()
                bundle["files"][0]["path"] = path
                with self.assertRaises(CapsuleError):
                    bundle_metadata(bundle)


    def test_invalid_manifest_is_rejected_by_codec_and_metadata(self):
        for key, value in (("hardware_action", "DMX"), ("repository", "x/y/z"), ("files", {})):
            with self.subTest(key=key):
                bundle = sample_bundle()
                bundle[key] = value
                with self.assertRaises((CapsuleError, BundleError)):
                    render_capsule(json.dumps(bundle).encode())
                with self.assertRaises((CapsuleError, BundleError)):
                    bundle_metadata(bundle)

    def test_duplicate_keys_and_invalid_types_rejected(self):
        with self.assertRaises(BundleError):
            loads_bundle(b'{"schema":"jolight-delivery-v1","schema":"jolight-delivery-v1"}')
        for field in ("action", "mode"):
            bundle = sample_bundle()
            bundle["files"][0][field] = []
            with self.assertRaises(BundleError):
                validate_bundle(bundle)
        bundle = sample_bundle()
        bundle["files"][0]["content_utf8"] = "\ud800"
        with self.assertRaises(BundleError):
            validate_bundle(bundle)

    def test_capsule_oversize_and_invalid_expected_digest_rejected(self):
        raw = json.dumps(sample_bundle()).encode()
        capsule = render_capsule(raw)
        with self.assertRaises(CapsuleError):
            decode_capsule("a" * 100000 + "\n" + capsule)
        with self.assertRaises(CapsuleError):
            decode_capsule(capsule, expected_sha256=123)

    def test_readonly_exact_index_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            subprocess.run(["git", "-C", tmp, "commit", "--allow-empty", "-qm", "seed"], check=True)
            bundle = sample_bundle()
            bundle["parent_sha"] = subprocess.check_output(
                ["git", "-C", tmp, "rev-parse", "HEAD"], text=True).strip()
            (root / "demo.txt").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "-C", tmp, "add", "demo.txt"], check=True)
            before = (root / ".git/index").read_bytes()
            verify_index(bundle, root)
            self.assertEqual((root / ".git/index").read_bytes(), before)
            self.assertEqual((root / "demo.txt").read_text(), "hello\n")
            (root / "demo.txt").write_text("bad\n", encoding="utf-8")
            subprocess.run(["git", "-C", tmp, "add", "demo.txt"], check=True)
            with self.assertRaises(CapsuleError):
                verify_index(bundle, root)
            # Even a correct staged blob is invalid against a stale parent.
            bundle["parent_sha"] = "a" * 40
            with self.assertRaises((CapsuleError, BundleError)):
                verify_index(bundle, root)

    def test_index_comparison_does_not_hide_undeclared_gitlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            subprocess.run(["git", "-C", tmp, "commit", "--allow-empty", "-qm", "seed"], check=True)
            bundle = sample_bundle()
            parent = subprocess.check_output(
                ["git", "-C", tmp, "rev-parse", "HEAD"], text=True).strip()
            bundle["parent_sha"] = parent
            (root / "demo.txt").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "-C", tmp, "add", "demo.txt"], check=True)
            subprocess.run(["git", "-C", tmp, "config", "diff.ignoreSubmodules", "all"], check=True)
            subprocess.run(["git", "-C", tmp, "update-index", "--add", "--cacheinfo",
                            f"160000,{parent},hidden-submodule"], check=True)
            with self.assertRaises(CapsuleError):
                verify_index(bundle, root)

    @unittest.skipUnless(__import__("os").name == "posix", "requires byte filenames")
    def test_unchanged_non_utf8_filename_does_not_invalidate_index(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            foreign_path = os.fsencode(tmp) + b"/old-\xff.txt"
            with open(foreign_path, "wb") as handle:
                handle.write(b"unchanged")
            subprocess.run(["git", "-C", tmp, "add", "-A"], check=True)
            subprocess.run(["git", "-C", tmp, "commit", "-qm", "seed"], check=True)
            bundle = sample_bundle()
            bundle["parent_sha"] = subprocess.check_output(
                ["git", "-C", tmp, "rev-parse", "HEAD"], text=True).strip()
            (root / "demo.txt").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "-C", tmp, "add", "demo.txt"], check=True)
            verify_index(bundle, root)
            with open(foreign_path, "wb") as handle:
                handle.write(b"changed")
            subprocess.run(["git", "-C", tmp, "add", "-A"], check=True)
            with self.assertRaises(CapsuleError):
                verify_index(bundle, root)

    def test_public_codec_cannot_overwrite_output_or_apply(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "existing.json"
            output.write_bytes(b"keep")
            receipt = root / "capsule.txt"
            raw = json.dumps(sample_bundle()).encode()
            receipt.write_text(render_capsule(raw), encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["decode", "--comment-file", str(receipt), "--output", str(output)]), 2)
                with self.assertRaises(SystemExit):
                    main(["apply", str(output), "--root", tmp])
            self.assertEqual(output.read_bytes(), b"keep")

if __name__ == "__main__":
    unittest.main()
