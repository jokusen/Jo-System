"""No host service, disk, network or hardware access: all subprocesses mocked."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import autopilot_v1 as ap


class ReadOnlyPreflightTests(unittest.TestCase):
    @staticmethod
    def fake(args, **kwargs):
        return "$ " + " ".join(args) + "\nExit 0\nOK\n"

    def test_01_success_seven_steps_and_summary(self):
        cmd = Mock(side_effect=self.fake)
        result = json.loads(ap.run_preflight(cmd))
        self.assertEqual(result["schema"], ap.SCHEMA)
        self.assertEqual(result["summary"], {"verified": 7, "total": 7})
        self.assertEqual(result["hardware_action"], "NONE")
        self.assertEqual([x["check"] for x in result["checks"]],
                         [x.name for x in ap.CHECKS])
        self.assertEqual(cmd.call_count, 7)

    def test_02_fixed_command_allowlist_and_no_shell(self):
        for entry in ap.CHECKS:
            self.assertIsInstance(entry.argv, tuple)
            self.assertIn(entry.argv[0], {"uptime", "free", "uname", "systemctl", "ss"})
            self.assertNotIn(entry.argv[0], {"sh", "bash", "sudo", "dd", "smartctl", "find", "du"})
            self.assertTrue(0 < entry.timeout <= 6)
        cmd = Mock(side_effect=self.fake)
        ap.run_preflight(cmd)
        for call, check in zip(cmd.call_args_list, ap.CHECKS):
            self.assertEqual(call.args, (list(check.argv),))
            self.assertEqual(call.kwargs, {"timeout": 6, "required_success": True})

    def test_03_mismatch_output_fails_closed(self):
        cmd = Mock(return_value="$ bogus\nExit 0\nall good")
        with self.assertRaisesRegex(ap.PreflightFailure, "gestoppt"):
            ap.run_preflight(cmd)
        self.assertEqual(cmd.call_count, 1)

    def test_04_nonzero_exit_fails_closed(self):
        cmd = Mock(return_value="$ uptime -p\nExit 3\nproblem")
        with self.assertRaises(ap.PreflightFailure): ap.run_preflight(cmd)
        self.assertEqual(cmd.call_count, 1)

    def test_05_command_exception_not_leaked(self):
        cmd = Mock(side_effect=RuntimeError("secret-token=PRIVATE"))
        try: ap.run_preflight(cmd)
        except ap.PreflightFailure as ex:
            self.assertNotIn("PRIVATE", str(ex))
            self.assertNotIn("token", str(ex))
        else: self.fail("must fail")

    def test_06_stops_on_intermediate_failed_check(self):
        count = 0
        def fake(args, **kwargs):
            nonlocal count
            count += 1
            if count == 4: raise RuntimeError("temporary error")
            return self.fake(args, **kwargs)
        with self.assertRaisesRegex(ap.PreflightFailure, "3/7"):
            ap.run_preflight(fake)
        self.assertEqual(count, 4)

    def test_07_does_not_accept_extra_commands_or_paths(self):
        with self.assertRaises(TypeError): ap.run_preflight(self.fake, ["rm", "-rf", "/"])

    def test_08_bounded_output(self):
        cmd = Mock(side_effect=lambda args, **kw:
                   "$ " + " ".join(args) + "\nExit 0\n" + ("A" * 3000))
        result = json.loads(ap.run_preflight(cmd))
        self.assertLess(len(result["checks"][0]["output"]), 1100)
        self.assertLess(len(json.dumps(result)), ap.OUTPUT_LIMIT)

    def test_09_rejects_excessive_result(self):
        cmd = Mock(side_effect=lambda args, **kw:
                   "$ " + " ".join(args) + "\nExit 0\n" + ("A" * 50000))
        with self.assertRaisesRegex(ap.PreflightFailure, "gestoppt"):
            ap.run_preflight(cmd)

    def test_10_rejects_result_without_exit_metadata(self):
        cmd = Mock(return_value="healthy")
        with self.assertRaises(ap.PreflightFailure): ap.run_preflight(cmd)

    def test_11_nonprintable_output_sanitized(self):
        result = json.loads(ap.run_preflight(lambda args, **kw:
                            "$ " + " ".join(args) + "\nExit 0\nhello\x1b[31m"))
        self.assertNotIn("\x1b", result["checks"][0]["output"])

    def test_12_no_imports_for_disk_or_network_operations(self):
        source = Path(ap.__file__).read_text()
        for name in ("subprocess", "socket", "requests", "urllib", "shutil", "os.system"):
            self.assertNotIn("import " + name, source)

    def test_13_no_github_payload_execution(self):
        # Fixed checks are the complete execution surface, not user titles.
        self.assertEqual(len(ap.CHECKS), 7)
        self.assertNotIn("git", [x.argv[0] for x in ap.CHECKS])


if __name__ == "__main__":
    unittest.main()
