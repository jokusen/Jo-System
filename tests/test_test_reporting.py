import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from JoLight.test_reporting import TestReportStore


class TestReportingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TestReportStore(self.root)
        self.session = "session-1"

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_and_events_are_sanitized(self):
        home = str(Path.home())
        path = self.store.create(self.session, {"token": "secret", "path": home + "/x"})
        self.store.append_event(self.session, {"kind": "start", "password": "pw"})
        session = json.loads((path / "session.json").read_text(encoding="utf-8"))
        event = json.loads((path / "events.jsonl").read_text(encoding="utf-8").strip())
        self.assertEqual(session["token"], "<REDACTED>")
        self.assertIn("<HOME>", session["path"])
        self.assertEqual(event["password"], "<REDACTED>")
    def test_finalize_hashes_every_final_report_except_manifest_itself(self):
        self.store.create(self.session, {"state": "running"})
        self.store.write_json(self.session, "fixtures.json", {"fixtures": []})
        self.store.write_summary(self.session, "done")
        manifest_path = self.store.finalize(self.session, {"state": "complete", "result": "pass"})
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], "jolight.test-report/v1")
        self.assertNotIn("manifest.json", manifest["files"])
        for name, digest in manifest["files"].items():
            data = (manifest_path.parent / name).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest)

    def test_report_member_cannot_escape_through_dot_dot_or_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            outer=Path(td);store=TestReportStore(outer/"reports")
            with self.assertRaises(ValueError):
                store.write_json("..","synthetic.json",{"test":True})
            self.assertFalse((outer/"synthetic.json").exists())
            folder=store.create("synthetic",{"state":"running"})
            outside=outer/"external.json";outside.write_text("unchanged")
            try:(folder/"events.jsonl").unlink();(folder/"events.jsonl").symlink_to(outside)
            except (OSError,NotImplementedError):self.skipTest("local symlinks unavailable")
            with self.assertRaises(ValueError):
                store.append_event("synthetic",{"event":"test"})
            self.assertEqual(outside.read_text(),"unchanged")

    def test_atomic_write_retries_transient_windows_sharing_violation(self):
        import JoLight.test_reporting as reporting
        self.store.create(self.session, {"state": "running"})
        original = reporting.os.replace
        calls = {"count": 0}

        def flaky(source, target):
            calls["count"] += 1
            if calls["count"] == 1:
                raise PermissionError(13, "sharing violation")
            return original(source, target)

        with patch("JoLight.test_reporting.os.replace", side_effect=flaky):
            path = self.store.write_json(self.session, "fixtures.json", {"x": 1})
        self.assertEqual(calls["count"], 2)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"x": 1})

    def test_failed_atomic_replace_leaves_no_false_manifest_entry(self):
        self.store.create(self.session, {"state": "running"})
        with patch("JoLight.test_reporting.os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                self.store.write_json(self.session, "fixtures.json", {"x": 1})
        self.assertFalse((self.root / self.session / "manifest.json").exists())

    def test_unfinished_session_remains_discoverable_after_partial_write(self):
        self.store.create(self.session, {"state": "fixture_tests"})
        self.store.append_event(self.session, {"kind": "transition"})
        self.assertEqual(self.store.unfinished_sessions(), (self.session,))

    def test_manifest_schema_is_jolight_test_report_v1(self):
        self.store.create(self.session, {"state": "running"})
        manifest = json.loads(self.store.finalize(self.session, {"state": "complete"}).read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], "jolight.test-report/v1")


if __name__ == "__main__":
    unittest.main()
