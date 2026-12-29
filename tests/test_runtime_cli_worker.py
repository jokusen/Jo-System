"""Public CLI and original worker regression coverage; no hardware."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from JoLight import test_cli as cli, test_worker as worker
from JoLight.lab_control import report_session
from JoLight.test_reporting import TestReportStore

class PublicWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = TestReportStore(Path(self.temp.name) / "reports")

    def create(self):
        return cli._create_run("synthetic-rig", self.store)

    def test_public_profile_only(self):
        self.assertEqual(cli._list_profiles("list")["data"]["profiles"][0]["profile_id"], "synthetic-rig")
        for value in ("../synthetic-rig", "attic", "../patch"):
            with self.assertRaises(ValueError):
                worker._profile_and_patch(value)

    def test_actual_real_modes_block(self):
        with patch.object(cli, "_spawn_worker", side_effect=AssertionError):
            code, payload = cli._run_many("synthetic-rig", self.store, command="run", repeat=1, detach=False, real=True)
        self.assertEqual(code, 3)
        self.assertFalse(payload["ok"])
        self.assertFalse(list(self.store.root.iterdir()))
        preflight = cli._preflight("synthetic-rig", real=True, inspect_local=True)
        self.assertFalse(preflight["ok"])
        self.assertEqual(preflight["data"]["io_mode"], "static_only")
        self.assertIn("REAL_LOCAL_INSPECTION_UNAVAILABLE", preflight["errors"])

    def test_identity_does_not_trust_environment(self):
        with patch.dict(os.environ, {"JOLIGHT_SOURCE_SHA": "a"*40}):
            identity = worker._build_identity(Path(self.temp.name))
        self.assertEqual(identity.commit_sha, "")
        self.assertTrue(identity.dirty)

    def test_spec_belongs_to_session(self):
        sid, spec = self.create()
        payload = json.loads(spec.read_text())
        payload["session_id"] = "different"
        spec.write_text(json.dumps(payload))
        self.assertEqual(worker.main([str(spec)]), 5)
        self.assertFalse((spec.parent / "worker.lock").exists())

    def test_real_spec_rejected(self):
        sid, spec = self.create()
        payload = json.loads(spec.read_text())
        payload["dry_run"] = False
        spec.write_text(json.dumps(payload))
        self.assertEqual(worker.main([str(spec)]), 5)

    def test_run_config_mismatch_preserves_failure_marker(self):
        sid, spec = self.create()
        payload = json.loads(spec.read_text())
        payload["repeat_count"] = 2
        spec.write_text(json.dumps(payload))
        self.assertEqual(worker.main([str(spec)]), 5)
        self.assertTrue((spec.parent / "worker.lock").is_file())
        self.assertEqual(self.store.read_session(sid)["state"], "pending")
        self.assertEqual(worker.main([str(spec)]), 5)

    def test_recover_stale_marker_with_valid_spec(self):
        sid, spec = self.create()
        marker = worker._claim_lock(spec.parent)
        cli._recover_stale_sessions(self.store, sid)
        self.assertFalse(marker.exists())
        self.assertEqual(report_session(self.store, sid)["state"], "recovery_required")
        self.assertEqual(worker.main([str(spec)]), 5)

    def test_active_gate_prevents_recovery(self):
        sid, spec = self.create()
        with worker._worker_gate(spec.parent):
            marker = worker._claim_lock(spec.parent)
            cli._recover_stale_sessions(self.store, sid)
            self.assertTrue(marker.exists())
            self.assertEqual(self.store.read_session(sid)["state"], "pending")
            result = cli._request_control("abort", sid, self.store)
            self.assertTrue(result["ok"])
            self.assertEqual(worker._control_poll(spec.parent), "abort_request")

    def test_foreign_worker_marker_is_not_recovered_or_controlled(self):
        sid, spec = self.create()
        marker = spec.parent / "worker.lock"
        marker.write_text('{"pid": 1}')
        cli._recover_stale_sessions(self.store, sid)
        self.assertTrue(marker.exists())
        self.assertFalse(cli._request_control("abort", sid, self.store)["ok"])
        self.assertFalse((spec.parent / ".worker.lock.lock").exists())
        self.assertEqual(self.store.read_session(sid)["state"], "pending")

    def test_stale_marker_does_not_accept_control(self):
        sid, spec = self.create()
        worker._claim_lock(spec.parent)
        self.assertFalse(cli._request_control("safe-dark", sid, self.store)["ok"])
        self.assertFalse((spec.parent / "safe-dark.request").exists())

    def test_stale_marker_after_commit_only_cleans_marker(self):
        sid, spec = self.create()
        worker._claim_lock(spec.parent)
        cli._recover_stale_sessions(self.store, sid)
        original = (spec.parent / "manifest.json").read_bytes()
        marker = worker._claim_lock(spec.parent)
        cli._recover_stale_sessions(self.store)
        self.assertFalse(marker.exists())
        self.assertEqual((spec.parent / "manifest.json").read_bytes(), original)

    def test_tampered_manifest_is_not_completion(self):
        sid, spec = self.create()
        worker._claim_lock(spec.parent)
        cli._recover_stale_sessions(self.store, sid)
        self.assertTrue(cli._terminal_committed(spec.parent, self.store.read_session(sid)))
        (spec.parent / "errors.json").write_text("{}")
        with self.assertRaises(ValueError):
            cli._terminal_committed(spec.parent, self.store.read_session(sid))

    def test_detach_acknowledges_worker_finalizing(self):
        class LiveWorker:
            pid = 123
            def poll(self):
                return None
        def spawn(spec):
            sid = spec.parent.name
            worker._claim_lock(spec.parent)
            payload = self.store.read_session(sid)
            payload.update(state="complete", result="pass")
            self.store.write_json(sid, "session.json", payload)
            return LiveWorker()
        with patch.object(cli, "_spawn_worker", side_effect=spawn):
            code, payload = cli._run_command("synthetic-rig", self.store, detach=True)
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["state"], "finalizing")
        self.assertIsNone(payload["result"])

    def test_invalid_timeout_no_spawn(self):
        for timeout in ("NaN", "inf", "0", "-1"):
            with patch.dict(os.environ, {"JOLIGHT_TEST_WAIT_TIMEOUT": timeout}), patch.object(cli, "_spawn_worker", side_effect=AssertionError):
                with self.assertRaises(ValueError):
                    cli._run_many("synthetic-rig", self.store, command="run", repeat=1, detach=False, real=False)

    def test_traversal_control_rejected(self):
        with self.assertRaises(ValueError):
            cli._request_control("abort", "../unrelated", self.store)

    @unittest.skipUnless(shutil.which("git"), "git is needed for an actual source identity")
    def test_actual_subprocess_repeat(self):
        checkout = Path(self.temp.name) / "checkout"
        checkout.mkdir()
        source = Path(worker.__file__).resolve().parent
        shutil.copytree(source, checkout / "JoLight", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env["JOLIGHT_TEST_REPORT_DIR"] = str(self.store.root.absolute())
        env["JOLIGHT_TEST_WAIT_TIMEOUT"] = "120"
        for command in (["git", "init", "-q"], ["git", "add", "."],
                        ["git", "-c", "user.name=Test", "-c", "user.email=synthetic@example.invalid",
                         "-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic source fixture"]):
            subprocess.run(command, cwd=checkout, env=env, check=True, capture_output=True, timeout=30)
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "JoLight.test_cli", "data-run",
             "--profile", "synthetic-rig", "--wait", "--repeat", "2", "--json"],
            cwd=checkout, env=env, text=True, capture_output=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertTrue(result["data"]["comparison"]["consistent"])
        self.assertEqual(len(result["data"]["run_ids"]), 2)
        for sid in result["data"]["run_ids"]:
            report = report_session(self.store, sid)
            self.assertEqual(report["result"], "pass")
            self.assertEqual(len(report["build"]["commit_sha"]), 40)
            self.assertFalse((self.store.root / sid / "worker.lock").exists())

    def test_terminal_unfinalized_never_replayed(self):
        sid, spec = self.create()
        payload = self.store.read_session(sid)
        payload["state"] = "complete"
        self.store.write_json(sid, "session.json", payload)
        self.assertEqual(worker.main([str(spec)]), 5)
        self.assertFalse(cli._payload_for_session("status", sid, self.store)["ok"])

if __name__ == "__main__":
    unittest.main()
