"""Issue #27: never call a partially failed Git inventory 'done'."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import jotasks


def result(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr=err)


class GitInventoryTests(unittest.TestCase):
    def run_inventory(self, samples):
        with patch.object(jotasks.subprocess, "run", side_effect=samples) as proc:
            try:
                return jotasks.git_status_inventory()
            finally:
                self.assertEqual(proc.call_count, 3)
                self.assertEqual(
                    [call.args[0] for call in proc.call_args_list],
                    [["git", "-C", f"/home/jo-operator/{name}", "status", "--short"]
                     for name in ("JoHome", "JoStage/JoLightAI", "JoTasks")])
                for call in proc.call_args_list:
                    self.assertEqual(call.kwargs["timeout"], 8)
                    self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
                    self.assertFalse(call.kwargs["check"])
                    self.assertEqual(call.kwargs["env"]["GIT_OPTIONAL_LOCKS"], "0")
                    self.assertEqual(call.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")

    def test_all_clean_produces_sanitized_success(self):
        report = self.run_inventory([result(), result(), result()])
        self.assertEqual(report.count("clean (exit=0)"), 3)

    def test_exit_128_never_claims_done_and_keeps_other_results(self):
        with self.assertRaisesRegex(RuntimeError, "not_git_repository") as err:
            self.run_inventory([
                result(), result(128, err="fatal: not a git repository (or any of the parent directories): .git"),
                result()])
        self.assertIn("JoHome: clean", str(err.exception))
        self.assertIn("JoStage: not_git_repository (exit=128)", str(err.exception))
        self.assertIn("JoTasks: clean", str(err.exception))
        self.assertNotIn("fatal:", str(err.exception))

    def test_dirty_worktree_is_not_an_unqualified_success(self):
        with self.assertRaisesRegex(RuntimeError, "dirty_worktree"):
            self.run_inventory([result(out=" M secret_filename.py\n"), result(), result()])

    def test_private_git_output_never_leaks_into_report(self):
        with self.assertRaises(RuntimeError) as err:
            self.run_inventory([result(), result(1, err="token=SECRET-VALUE failed"), result()])
        self.assertIn("command_failed", str(err.exception))
        self.assertNotIn("SECRET-VALUE", str(err.exception))

    def test_authentication_and_permissions_classified(self):
        with self.assertRaises(RuntimeError) as err:
            self.run_inventory([
                result(128, err="fatal: Authentication failed for <private URL>"),
                result(128, err="fatal: Permission denied"),
                result()])
        self.assertIn("authentication_failed", str(err.exception))
        self.assertIn("permission_denied", str(err.exception))
        self.assertNotIn("private URL", str(err.exception))

    def test_missing_path_and_timeouts_fail_closed(self):
        with self.assertRaises(RuntimeError) as err:
            self.run_inventory([
                result(128, err="fatal: cannot change to '/missing': No such file or directory"),
                subprocess.TimeoutExpired(["git"], 8),
                result()])
        self.assertIn("path_missing", str(err.exception))
        self.assertIn("timeout", str(err.exception))

    def test_os_error_and_stderr_warning_fail_closed(self):
        with self.assertRaises(RuntimeError) as err:
            self.run_inventory([
                OSError("secret path"),
                result(err="warning: private context"),
                result()])
        self.assertIn("execution_error", str(err.exception))
        self.assertIn("warning", str(err.exception))
        self.assertNotIn("secret path", str(err.exception))

    def test_worker_persists_failed_status_for_exit_128(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            with (patch.object(jotasks, "DATA", base),
                  patch.object(jotasks, "DB", base / "jobs.sqlite3"),
                  patch.object(jotasks, "CFG", base / "cfg"),
                  patch.object(jotasks, "CONF", base / "cfg/config.json"),
                  patch.object(jotasks, "BOOT", base / "cfg/pairing-code.txt")):
                jotasks.init()
                job_id = jotasks.add_job("git", "synthetic Issue27 regression")
                with patch.object(jotasks.subprocess, "run", side_effect=[
                        result(), result(128, err="fatal: not a git repository"), result()]):
                    self.assertTrue(jotasks.run_next())
                row = next(x for x in jotasks.list_jobs() if x["id"] == job_id)
                self.assertEqual(row["status"], "failed")
                self.assertEqual(row["last_outcome"], "failed")
                self.assertIn("JoStage: not_git_repository", row["result"])
                self.assertEqual(row["attempts"], 1)


if __name__ == "__main__":
    unittest.main()
