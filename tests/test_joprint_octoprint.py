# SPDX-License-Identifier: EUPL-1.2
"""Offline contract tests. No real sockets or printer access."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import warnings
from unittest.mock import patch
try:
    from JoPrint import joprint_octoprint as api
except ModuleNotFoundError:
    api = None

KEY = "0123456789abcdef" * 2
# Public artificial URL-safe dummy; no real credential is used.
MODERN_KEY = "aB0_" * 10 + "-_A"

class Availability(unittest.TestCase):
    def test_client_exists(self):
        self.assertIsNotNone(api, "local status client is not implemented")

@unittest.skipIf(api is None, "client not implemented yet")
class StatusClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name) / "private"
        self.directory.mkdir(mode=0o700)
        self.key = self.directory / "status-api-key"
        self.key.write_text(KEY + "\n")
        self.key.chmod(0o600)
        self.calls = []
        self.responses = []
        self.network = patch("JoPrint.joprint_octoprint.http.client.HTTPSConnection", self.connection)
        self.network.start()
        self.addCleanup(self.network.stop)

    def connection(self, host, port, timeout, context):
        self.assertTrue(context.check_hostname)
        self.assertEqual((host, port, timeout), ("printer.example.invalid", 443, 4.0))
        owner = self
        class Connection:
            def request(self, method, path, body=None, headers=None):
                owner.calls.append((method, path, body, headers))
            def getresponse(self):
                code, payload = owner.responses.pop(0)
                class Response:
                    status = code
                    def getheader(self, name, default=None):
                        return "application/json" if name == "Content-Type" else default
                    def read(self, size):
                        if isinstance(payload, Exception):
                            raise payload
                        if isinstance(payload, bytes):
                            return payload[:size]
                        return json.dumps(payload).encode()[:size]
                return Response()
            def close(self):
                pass
        return Connection()

    def client(self):
        return api.Client(endpoint="https://printer.example.invalid", key_file=self.key)

    def test_status_uses_only_four_gets_and_safe_summary(self):
        self.responses = [
            (200, {"api":"0.1", "server":"1.11.5", "text":KEY}),
            (200, {"current":{"state":"Operational", "port":"/dev/ttyUSB0", "baudrate":250000}}),
            (200, {"state":{"text":"Operational"}, "temperature":{"tool0":{"actual":19.2,"target":0},"bed":{"actual":19,"target":0}}}),
            (200, {"state":"Operational", "job":{"file":{"name":KEY}}, "progress":{"completion":None}})
        ]
        result = self.client().status()
        self.assertEqual([x[:3] for x in self.calls], [
            ("GET","/api/version",None), ("GET","/api/connection",None),
            ("GET","/api/printer",None), ("GET","/api/job",None)])
        self.assertTrue(all(x[3].get("X-Api-Key") == KEY for x in self.calls))
        self.assertEqual(result["connection_state"], "Operational")
        self.assertEqual(result["temperatures"]["tool0"], {"actual":19.2,"target":0})
        self.assertNotIn(KEY, json.dumps(result))
        self.assertNotIn("job", result)

    @patch("JoPrint.joprint_octoprint.load_key", return_value=KEY)
    def test_print_progress_status_and_time_are_reported_without_job_identity(self, _load_key):
        self.responses = [
            (200, {"server":"2.0.2"}),
            (200, {"current":{"state":"Printing"}}),
            (200, {"state":{"text":"Printing"}}),
            (200, {"state":"Printing","job":{"file":{"name":KEY}},
                   "progress":{"completion":42.5,"printTime":1200,"printTimeLeft":3600}}),
        ]
        result = self.client().status()
        self.assertEqual(result["printer_state"],"Printing")
        self.assertEqual(result["job_state"],"Printing")
        self.assertEqual(result["state_agreement"],"matching")
        self.assertEqual(result["completion_percent"],42.5)
        self.assertEqual(result["elapsed_seconds"],1200)
        self.assertEqual(result["estimated_remaining_seconds"],3600)
        self.assertNotIn(KEY,json.dumps(result))
        self.assertFalse(result["print_released"])
        self.assertEqual(len(self.calls),4)

    @patch("JoPrint.joprint_octoprint.load_key", return_value=KEY)
    def test_sequential_state_disagreement_or_missing_state_visible(self, _load_key):
        for printer, job, expected in (
            ((200,{"state":{"text":"Operational"}}),(200,{"state":"Printing"}),"different"),
            ((409,{}),(200,{"state":"Printing"}),"incomplete"),
            ((409,{}),(409,{}),"incomplete"),
            ((200,{"state":{"text":KEY}}),(200,{"state":KEY}),"incomplete"),
            ((200,{"state":{"text":"Operational"}}),(200,{}),"different"),
            ((200,{"state":{"text":"Printing"}}),(200,{}),"incomplete"),
        ):
            with self.subTest(expected=expected,printer=printer[0],job=job[0]):
                self.responses = [(200, {"server":"2.0.2"}),
                    (200, {"current":{"state":"Printing"}}),printer,job]
                result = self.client().status()
                self.assertEqual(result["state_agreement"],expected)
                self.assertNotIn(KEY,json.dumps(result))
                self.assertIsNone(result["elapsed_seconds"])
                self.assertIsNone(result["estimated_remaining_seconds"])
                self.assertFalse(result["print_released"])

    @patch("JoPrint.joprint_octoprint.load_key", return_value=KEY)
    def test_eta_valid_zero_and_malformed_values(self, _load_key):
        for value, expected in ((0,0),(True,None),(-1,None),(3.25,None),
                                (float("nan"),None),("120",None),(10**400,None)):
            with self.subTest(value=value):
                self.responses = [(200, {}),(200, {"current":{"state":"Paused"}}),
                    (200, {"state":{"text":"Paused"}}),
                    (200, {"state":"Paused","progress":{"printTime":value,"printTimeLeft":value}})]
                result=self.client().status()
                self.assertEqual(result["elapsed_seconds"],expected)
                self.assertEqual(result["estimated_remaining_seconds"],expected)

    def test_explicit_verified_https_origin_required(self):
        for endpoint in (None, "http://printer.example.invalid", "https://u:p@printer.example.invalid",
                         "https://printer.example.invalid/path", "https://printer.example.invalid?x=1",
                         "https://printer.example.invalid#frag", "https://printer.example.invalid\n"):
            with self.subTest(endpoint=endpoint), self.assertRaises((ValueError,TypeError)):
                api.Client(endpoint=endpoint, key_file=self.key)
        self.assertEqual(self.calls, [])

    def test_raw_exchange_rejects_nonstatus_path_before_network(self):
        self.responses = [(200, {})] * 3
        for path in ("/api/printer/command", "//other.invalid/api/version", "/api/job?x=1"):
            with self.subTest(path=path), self.assertRaises(api.DisabledAction):
                self.client()._exchange(path, KEY)
        self.assertEqual(self.calls, [])

    def test_missing_secret_fails_before_network(self):
        self.key.unlink()
        with self.assertRaises(api.AuthenticationRequired):
            self.client().status()
        self.assertEqual(self.calls, [])

    def test_insecure_key_or_parent_rejected(self):
        for target in (self.key, self.directory):
            original = target.stat().st_mode & 0o777
            target.chmod(0o644 if target == self.key else 0o755)
            with self.subTest(target=target), self.assertRaises(api.UnsafeSecret):
                self.client().status()
            target.chmod(original)
        self.assertEqual(self.calls, [])

    def test_symlink_key_rejected(self):
        target = self.directory / "other"
        self.key.rename(target)
        self.key.symlink_to(target)
        with self.assertRaises(api.UnsafeSecret):
            self.client().status()
        self.assertEqual(self.calls, [])

    def test_symlink_parent_rejected(self):
        alias = Path(self.tmp.name) / "alias"
        alias.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaises(api.UnsafeSecret):
            api.Client(endpoint="https://printer.example.invalid", key_file=alias / self.key.name).status()
        self.assertEqual(self.calls, [])

    def test_nonregular_key_rejected_without_opening(self):
        self.key.unlink()
        os.mkfifo(self.key, 0o600)
        with self.assertRaises(api.UnsafeSecret):
            self.client().status()
        self.assertEqual(self.calls, [])

    def test_invalid_key_contents_rejected(self):
        for value in ("", "x", KEY + "\nInjected: header", KEY * 100):
            self.key.write_text(value)
            with self.subTest(length=len(value)), self.assertRaises(api.UnsafeSecret):
                self.client().status()
        self.assertEqual(self.calls, [])

    def test_auth_failure_has_no_fallback_or_secret_leak(self):
        for code in (401, 403):
            self.responses = [(code, {"error":KEY})]
            before = len(self.calls)
            with self.subTest(code=code), self.assertRaises(api.AuthenticationRequired) as caught:
                self.client().status()
            self.assertEqual(len(self.calls), before + 1)
            self.assertNotIn(KEY, str(caught.exception))

    def test_all_redirects_fail_without_following(self):
        for code in (301,302,303,307,308):
            self.responses = [(code, {"location":"https://external.invalid/" + KEY})]
            before = len(self.calls)
            with self.subTest(code=code), self.assertRaises(api.ProtocolError):
                self.client().status()
            self.assertEqual(len(self.calls), before + 1)

    def test_unavailable_printer_is_not_zero_temperature(self):
        self.responses = [(200, {"server":"1.11.5"}), (200, {"current":{"state":"Closed"}}),
                          (409, {}), (200, {"state":"Offline", "progress":None})]
        result = self.client().status()
        self.assertEqual(result["connection_state"], "Closed")
        self.assertIsNone(result["temperatures"])
        self.assertIsNone(result["completion_percent"])
        self.assertFalse(result["print_released"])

    def test_unrecognized_fields_stay_unknown_and_do_not_leak(self):
        self.responses = [(200, {"server":KEY}), (200, {"current":{"state":KEY}}),
                          (200, {"temperature":{"tool0":{"actual":float("nan"),"target":KEY}}}),
                          (200, {"state":KEY,"progress":{"completion":101}})]
        result = self.client().status()
        self.assertEqual(result["connection_state"], "unknown")
        self.assertEqual(result["temperatures"]["tool0"], {"actual":None, "target":None})
        self.assertIsNone(result["completion_percent"])
        self.assertNotIn(KEY, json.dumps(result))

    def test_malformed_or_oversized_response_rejected(self):
        for payload in (b"not json", b"[]", b"null", b"x" * 262145):
            self.responses = [(200, payload)]
            with self.subTest(size=len(payload)), self.assertRaises(api.ProtocolError):
                self.client().status()

    def test_network_failure_has_no_retry_or_error_body(self):
        for exception in (TimeoutError(KEY), OSError(KEY)):
            self.responses = [(200, exception)]
            before = len(self.calls)
            with self.subTest(error=type(exception)), self.assertRaises(api.NetworkError) as caught:
                self.client().status()
            self.assertNotIn(KEY, str(caught.exception))
            self.assertEqual(len(self.calls), before + 1)

    def test_unknown_paths_and_unauthenticated_status_rejected_locally(self):
        for path in ("/api/printer/command","/api/settings","https://external.invalid","/api/version?apikey=x","//external.invalid"):
            with self.subTest(path=path), self.assertRaises(api.DisabledAction):
                self.client()._get(path)
        with self.assertRaises(api.DisabledAction):
            self.client()._get("/api/connection", authenticated=False)
        self.assertEqual(self.calls, [])

    def test_future_actions_always_disabled_even_with_arguments(self):
        client = self.client()
        for name in ("upload","start","connect","command","restart"):
            with self.subTest(name=name), self.assertRaises(api.DisabledAction):
                getattr(client,name)("anything", authorized=True)
        self.assertEqual(self.calls, [])

    def test_huge_json_integers_remain_unknown_without_cli_traceback(self):
        for value in (10**400, -(10**400)):
            self.responses = [
                (200, {"server":"1.11.5"}), (200, {"current":{"state":"Closed"}}),
                (200, {"temperature":{"tool0":{"actual":value,"target":value}}}),
                (200, {"progress":{"completion":value}})
            ]
            output = io.StringIO()
            with patch("JoPrint.joprint_octoprint.DEFAULT_KEY_FILE",self.key), contextlib.redirect_stdout(output):
                code = api.main(["--endpoint","https://printer.example.invalid"])
            self.assertEqual(code,0)
            result = json.loads(output.getvalue())
            self.assertEqual(result["temperatures"]["tool0"],{"actual":None,"target":None})
            self.assertIsNone(result["completion_percent"])

    def test_timeout_must_be_finite_positive_and_bounded(self):
        for value in (0,-1,float("nan"),float("inf"),61,10**400,-(10**400),True,"4"):
            with self.subTest(timeout=value), self.assertRaises(ValueError):
                api.Client(endpoint="https://printer.example.invalid", key_file=self.key,timeout=value)

    def test_probe_is_explicit_unauthenticated_get(self):
        self.key.unlink()
        self.responses = [(403, {})]
        self.assertEqual(self.client().probe()["http_status"], 403)
        self.assertEqual(self.calls[0][:3], ("GET","/api/version",None))
        self.assertNotIn("X-Api-Key", self.calls[0][3])

    def test_default_cli_fails_closed_without_traceback(self):
        output = io.StringIO()
        with patch("JoPrint.joprint_octoprint.DEFAULT_KEY_FILE",self.directory/"missing"), contextlib.redirect_stdout(output):
            code = api.main(["--endpoint","https://printer.example.invalid"])
        self.assertEqual(code, 2)
        self.assertIn("authentication_required",output.getvalue())
        self.assertEqual(self.calls, [])

    def test_key_prompt_aborts_before_unmasked_fallback(self):
        def failed_mask(prompt):
            warnings.warn("Cannot control terminal echo", api.getpass.GetPassWarning)
            return KEY
        output = io.StringIO()
        with patch("JoPrint.joprint_octoprint.sys.stdin.isatty",return_value=True), \
             patch("JoPrint.joprint_octoprint.getpass.getpass",side_effect=failed_mask), \
             patch("JoPrint.joprint_octoprint.install_key") as install, \
             contextlib.redirect_stdout(output):
            code = api.main(["configure-key"])
        self.assertEqual(code,2)
        self.assertEqual(json.loads(output.getvalue())["error"],"unsafe_secret")
        self.assertFalse(install.called)
        self.assertNotIn(KEY,output.getvalue())
        self.assertEqual(self.calls,[])

    def test_secure_install_is_exclusive_and_no_network(self):
        self.key.unlink()
        api.install_key(KEY,self.key)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(api.UnsafeSecret):
            api.install_key(KEY,self.key)
        self.assertEqual(self.calls, [])

    def test_modern_key_configure_stores_privately_without_output_or_network(self):
        self.key.unlink()
        output = io.StringIO()
        with patch("JoPrint.joprint_octoprint.sys.stdin.isatty", return_value=True), \
             patch("JoPrint.joprint_octoprint.getpass.getpass", return_value=MODERN_KEY), \
             patch("JoPrint.joprint_octoprint.DEFAULT_KEY_FILE", self.key), \
             contextlib.redirect_stdout(output):
            code = api.main(["configure-key"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue()), {"configured": True, "network_requests": 0})
        self.assertEqual(api.load_key(self.key), MODERN_KEY)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        self.assertNotIn(MODERN_KEY, output.getvalue())
        self.assertEqual(self.calls, [])

    def test_modern_key_authenticates_only_mocked_status_gets(self):
        self.key.write_text(MODERN_KEY + "\n")
        self.responses = [(200, {"server": "2.0.2", "text": MODERN_KEY}),
                          (200, {"current": {"state": "Closed"}}), (409, {}),
                          (200, {"job": {"file": {"name": MODERN_KEY}}, "progress": None})]
        result = self.client().status()
        self.assertEqual([call[:2] for call in self.calls],
                         [("GET", path) for path in ("/api/version", "/api/connection", "/api/printer", "/api/job")])
        self.assertTrue(all(call[3].get("X-Api-Key") == MODERN_KEY for call in self.calls))
        self.assertEqual(result["server_version"], "2.0.2")
        self.assertFalse(result["print_released"])
        self.assertNotIn(MODERN_KEY, json.dumps(result))

    def test_invalid_modern_key_never_creates_secret(self):
        self.key.unlink()
        for value in (MODERN_KEY[:-1], MODERN_KEY + "A", " " + MODERN_KEY,
                      MODERN_KEY + " ", MODERN_KEY + "=", MODERN_KEY + "\n",
                      MODERN_KEY[:5] + "\r\n" + MODERN_KEY[7:], "é" * 43,
                      MODERN_KEY[:5] + "/" + MODERN_KEY[6:]):
            with self.subTest(case_length=len(value)), self.assertRaises(api.UnsafeSecret):
                api.install_key(value, self.key)
            self.assertFalse(self.key.exists())
        self.assertEqual(self.calls, [])

    def test_install_refuses_repo_and_insecure_parent(self):
        self.key.unlink()
        with self.assertRaises(api.UnsafeSecret):
            api.install_key(KEY,Path(api.__file__).resolve().parent.parent/"unsafe-key")
        self.directory.chmod(0o755)
        with self.assertRaises(api.UnsafeSecret):
            api.install_key(KEY,self.key)
        self.assertFalse(self.key.exists())

if __name__ == "__main__":
    unittest.main()
