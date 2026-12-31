"""Offline security and behavior tests for the JoControl planner adapter."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import jocontrol_planner


class PlannerAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "planner_preview.py"
        self.path.write_text("# Synthetic placeholder, not executed\n")

    @staticmethod
    def payload():
        return {"schema": "jocontrol-preview-v1",
                "mode": "read_only_dry_run",
                "host_verified_stable": False, "rescue_state": "unknown",
                "jobs": [{"job_id": 12, "kind": "system", "priority": 50,
                          "status": "queued", "recommendation": "defer",
                          "reason": "Host nicht verifiziert"}], "history": []}

    def test_fails_closed_if_module_missing(self):
        with self.assertRaises(RuntimeError):
            jocontrol_planner.planner_snapshot(self.path.with_name("missing.py"))

    def test_refuses_symlink(self):
        link = self.path.with_name("linked.py")
        link.symlink_to(self.path)
        with self.assertRaises(RuntimeError):
            jocontrol_planner.planner_snapshot(link)

    def test_parses_only_allowlisted_metadata(self):
        payload = self.payload()
        payload["jobs"][0]["secret"] = "DO_NOT_RENDER"
        payload["other"] = "DO_NOT_RENDER"
        with patch.object(jocontrol_planner.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0, json.dumps(payload).encode())) as run:
            result = jocontrol_planner.planner_snapshot(self.path)
        run.assert_called_once()
        self.assertEqual(result["jobs"][0]["recommendation"], "defer")
        self.assertNotIn("DO_NOT_RENDER", json.dumps(result))
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertEqual(run.call_args.args[0][1], str(self.path))

    def test_history_row_count_is_not_tap_closeout_dictionary_size(self):
        payload = self.payload()
        for count in (0, 3):
            with self.subTest(count=count):
                payload["history"] = [{} for _ in range(count)]
                with patch.object(jocontrol_planner.subprocess, "run",
                        return_value=subprocess.CompletedProcess([], 0, json.dumps(payload).encode())):
                    result = jocontrol_planner.planner_snapshot(self.path)
                self.assertEqual(result["history_rows_seen"], count)

    def test_invalid_route_rejected(self):
        payload = self.payload()
        payload["jobs"][0]["recommendation"] = "execute"
        with patch.object(jocontrol_planner.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0, json.dumps(payload).encode())):
            with self.assertRaises(RuntimeError):
                jocontrol_planner.planner_snapshot(self.path)

    def test_fails_closed_on_subprocess_errors_and_timeouts(self):
        with patch.object(jocontrol_planner.subprocess, "run",
                          side_effect=subprocess.TimeoutExpired("python", 3)):
            with self.assertRaises(RuntimeError):
                jocontrol_planner.planner_snapshot(self.path)
        with patch.object(jocontrol_planner.subprocess, "run",
                          return_value=subprocess.CompletedProcess([], 1, b"")):
            with self.assertRaises(RuntimeError):
                jocontrol_planner.planner_snapshot(self.path)

    def test_oversized_and_wrong_schema_are_rejected(self):
        with patch.object(jocontrol_planner.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0, b"x"*48_001)):
            with self.assertRaises(RuntimeError):
                jocontrol_planner.planner_snapshot(self.path)
        with patch.object(jocontrol_planner.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0, b'{"schema":"unknown"}')):
            with self.assertRaises(RuntimeError):
                jocontrol_planner.planner_snapshot(self.path)


if __name__ == "__main__":
    unittest.main()
