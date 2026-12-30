# SPDX-License-Identifier: EUPL-1.2
"""Offline API002 safety contracts; network and secrets are artificial."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
try:
    from JoPrint import joprint_upload as api
except ModuleNotFoundError:
    api = None

DUMMY = "aB0_" * 10 + "-_A"
PAYLOAD = b"; explicitly approved harmless fixture\nM117 OFFLINE_FIXTURE\n"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
RIGHTS = ["FILES_UPLOAD", "FILES_LIST", "FILES_DOWNLOAD"]

class Availability(unittest.TestCase):
    def test_api002_exists(self):
        self.assertIsNotNone(api, "separate safe upload preparation is not implemented")

@unittest.skipIf(api is None, "API002 module missing")
class UploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "approved.gcode"
        self.source.write_bytes(PAYLOAD)
        self.record = {"schema":1, "scope":"one-file-upload-only",
                       "basename":"approved.gcode", "sha256":DIGEST, "print_released":False}
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        self.key = self.private / "upload-api-key"
        self.key.write_text(DUMMY + "\n")
        self.key.chmod(0o600)
        self.calls = []
        self.responses = []
        self.net = patch("JoPrint.joprint_upload.http.client.HTTPSConnection", self.connection)
        self.net.start()
        self.addCleanup(self.net.stop)
        self.no_plain = patch("JoPrint.joprint_upload.http.client.HTTPConnection",
                              side_effect=AssertionError("plaintext forbidden"))
        self.no_plain.start()
        self.addCleanup(self.no_plain.stop)

    def connection(self, host, port, timeout, context):
        self.assertEqual((host, port, timeout), ("printer.example.invalid", 443, 4.0))
        self.assertTrue(context.check_hostname)
        owner = self
        class Connection:
            def request(self, method, path, body=None, headers=None):
                owner.calls.append((method, path, body, headers))
            def getresponse(self):
                code, payload, headers = owner.responses.pop(0)
                class Response:
                    status = code
                    def __init__(self):
                        self.raw = io.BytesIO(payload if isinstance(payload, bytes)
                                              else json.dumps(payload).encode())
                    def getheader(self, name, default=None):
                        return headers.get(name, default)
                    def read1(self, size):
                        return self.raw.read(size)
                return Response()
            def close(self):
                pass
        return Connection()

    def queue(self, data, status=200, content_type="application/json", **headers):
        self.responses.append((status,data,{"Content-Type":content_type, **headers}))

    def account(self, **changes):
        data = {"name":"JoPrint Upload", "permissions":RIGHTS, "groups":[]}
        data.update(changes)
        self.queue(data)

    def storage(self, files=None, **changes):
        data = {"key":"local", "capabilities":{"read_file":True,"write_file":True},
                "files":[] if files is None else files}
        data.update(changes)
        self.queue(data)

    def client(self, **kwargs):
        kwargs.setdefault("endpoint", "https://printer.example.invalid")
        return api.Client(key_file=self.key, **kwargs)

    def approved(self):
        return api.approve_file(self.source, self.record)

    def entry(self):
        return {"name":"approved.gcode","path":"approved.gcode","origin":"local",
                "type":"machinecode","size":len(PAYLOAD),
                "refs":{"resource":"https://printer.example.invalid/api/files/local/approved.gcode",
                        "download":"https://printer.example.invalid/downloads/files/local/approved.gcode"}}

    def test_release_record_has_bounded_fd_read_and_no_symlink_parents(self):
        manifest = self.root / "release.json"
        manifest.write_text(json.dumps(self.record))
        with patch("JoPrint.joprint_upload.os.read",wraps=os.read) as read:
            self.assertEqual(api._release_record(manifest),self.record)
        self.assertTrue(read.called,"release record must use a bounded descriptor read")
        self.assertTrue(all(call.args[1] <= api.MAX_JSON+1 for call in read.call_args_list))
        alias = self.root / "alias"
        alias.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(api.ReleaseError):
            api._release_record(alias/"release.json")

    def test_explicit_one_file_release_required(self):
        approved = self.approved()
        self.assertEqual((approved.basename, approved.sha256, approved.data),
                         ("approved.gcode", DIGEST, PAYLOAD))
        for change in ({"sha256":"0"*64},{"basename":"other.gcode"},{"scope":"all"},
                       {"print_released":True},{"schema":True},{"extra":True}):
            record = {**self.record, **change}
            with self.subTest(change=change), self.assertRaises(api.ReleaseError):
                api.approve_file(self.source,record)
        self.assertEqual(self.calls, [])

    def test_markers_candidates_and_disabled_files_never_release(self):
        for name, data in [("bad.gcode.disabled",PAYLOAD),("NOT_PRINT_RELEASED.gcode",PAYLOAD),
                           ("ok.gcode",b"; NOT PRINT RELEASED\n"),
                           ("ok.gcode",b"; T005 CANDIDATE\n")]:
            source = self.root / name
            source.write_bytes(data)
            record = {**self.record,"basename":name,"sha256":hashlib.sha256(data).hexdigest()}
            with self.subTest(name=name,data=data), self.assertRaises(api.ReleaseError):
                api.approve_file(source,record)
        with patch.object(api,"REPO_ROOT",self.root):
            candidate = self.root / "candidates" / "hidden.gcode"
            candidate.parent.mkdir()
            candidate.write_bytes(PAYLOAD)
            with self.assertRaises(api.ReleaseError):
                api.approve_file(candidate,{**self.record,"basename":candidate.name})
        self.assertEqual(self.calls, [])

    def test_safe_basename_and_regular_bounded_source_only(self):
        for name in ("../x.gcode","a/b.gcode","x\\y.gcode",".hidden.gcode",
                     "a\r\nX.gcode","x;bad.gcode","UPPER.GCODE","a%20.gcode","x.gcode.disabled"):
            with self.subTest(name=name), self.assertRaises(api.ReleaseError):
                api.safe_basename(name)
        link = self.root / "link.gcode"
        link.symlink_to(self.source)
        with self.assertRaises(api.ReleaseError):
            api.approve_file(link,{**self.record,"basename":link.name})
        self.source.write_bytes(b"")
        with self.assertRaises(api.ReleaseError):
            self.approved()
        self.source.write_bytes(PAYLOAD)
        with patch.object(api,"MAX_FILE",10), self.assertRaises(api.ReleaseError):
            self.approved()

    def test_prepared_multipart_has_no_select_or_start_and_is_not_sent(self):
        request = api.prepare_request(self.approved())
        self.assertEqual((request.method,request.path),("POST","/api/files/local"))
        self.assertIn(b'name="select"\r\n\r\nfalse',request.body)
        self.assertIn(b'name="print"\r\n\r\nfalse',request.body)
        self.assertIn(b'name="noOverwrite"\r\n\r\ntrue',request.body)
        self.assertIn(b'filename="approved.gcode"',request.body)
        self.assertNotIn(DUMMY.encode(),request.body)
        self.assertNotIn("X-Api-Key",request.headers)
        self.assertFalse(request.executable)
        self.assertEqual(self.calls, [])

    def test_stock_upload_is_hard_blocked_before_secret_or_network(self):
        approved = self.approved()
        with patch("JoPrint.joprint_upload.load_upload_key",side_effect=AssertionError("key read")), \
                self.assertRaises(api.AtomicCreateUnavailable):
            self.client().upload(approved)
        self.assertEqual(self.calls, [])
        with self.assertRaises(TypeError):
            self.client().upload(approved,force=True)

    def test_readonly_preflight_requires_exact_minimal_current_rights(self):
        self.account()
        self.storage()
        result = self.client().preflight(self.approved())
        self.assertFalse(result["upload_allowed"])
        self.assertEqual(result["blocker"],"atomic_create_unavailable")
        self.assertEqual([x[:3] for x in self.calls],
                         [("GET","/api/currentuser",None),
                          ("GET","/api/files/local?force=true&recursive=false",None)])
        self.assertTrue(all(c[3]["X-OctoPrint-Api-Version"]=="2.0.2" for c in self.calls))
        self.assertTrue(all(c[3]["X-Api-Key"]==DUMMY for c in self.calls))
        for permissions in (RIGHTS+["STATUS"],RIGHTS+["ADMIN"],["FILES_UPLOAD"],
                            RIGHTS+["FILES_UPLOAD"],["FILE_UPLOAD","FILE_LIST","FILE_DOWNLOAD"]):
            self.calls.clear()
            self.responses.clear()
            self.account(permissions=permissions)
            with self.subTest(permissions=permissions), self.assertRaises(api.PrivilegeError):
                self.client().preflight(self.approved())
            self.assertEqual(len(self.calls),1)

    def test_unknown_account_group_or_malformed_permissions_fail(self):
        for changes in ({"name":"JoPrint Status"},{"groups":["users"]},
                        {"permissions":"FILES_UPLOAD"},{"permissions":[{}]},{"name":None}):
            self.calls.clear()
            self.responses.clear()
            self.account(**changes)
            with self.subTest(changes=changes), self.assertRaises(api.PrivilegeError):
                self.client().preflight(self.approved())
            self.assertEqual(len(self.calls),1)

    def test_existing_file_downloaded_and_hashed_but_never_overwritten(self):
        self.account()
        self.storage([self.entry()])
        self.queue(PAYLOAD,content_type="application/octet-stream")
        result = self.client().preflight(self.approved())
        self.assertTrue(result["remote_exists"])
        self.assertTrue(result["remote_sha256_matches"])
        self.assertFalse(result["upload_allowed"])
        self.assertEqual(result["blocker"],"file_exists")
        self.assertEqual(self.calls[-1][1],"/downloads/files/local/approved.gcode")
        self.assertTrue(all(c[0]=="GET" for c in self.calls))

    def test_existing_mismatch_or_wrong_size_fails_closed(self):
        self.account()
        self.storage([self.entry()])
        self.queue(b"x"*len(PAYLOAD),content_type="application/octet-stream")
        with self.assertRaises(api.IntegrityError):
            self.client().preflight(self.approved())

    def test_no_response_url_is_followed(self):
        self.account()
        entry = self.entry()
        entry["refs"]["download"]="https://evil.invalid/secret"
        self.storage([entry])
        with self.assertRaises(api.ProtocolError):
            self.client().preflight(self.approved())
        self.assertEqual(len(self.calls),2)

    def test_malformed_listing_or_missing_capabilities_fail(self):
        for change in ({"files":{}},{"key":"printer"},
                       {"capabilities":{"write_file":True,"read_file":False}},
                       {"files":[{"name":"approved.gcode"}]}):
            self.calls.clear()
            self.responses.clear()
            self.account()
            self.storage(**change)
            with self.subTest(change=change), self.assertRaises(api.ProtocolError):
                self.client().preflight(self.approved())

    def test_auth_redirect_errors_and_invalid_json_fail_without_retry(self):
        for status in (301,302,307,308,401,403,404,409,500):
            self.calls.clear()
            self.responses.clear()
            self.queue({"secret":DUMMY},status=status)
            with self.subTest(status=status), self.assertRaises(api.UploadError) as caught:
                self.client().preflight(self.approved())
            self.assertNotIn(DUMMY,str(caught.exception))
            self.assertEqual(len(self.calls),1)
        for payload in (b"{}",b'{"permissions":NaN}',b'{"name":"a","name":"b"}',
                        b"[1]",b"x",b"x"*262145):
            self.calls.clear()
            self.responses.clear()
            self.queue(payload)
            with self.subTest(payload=payload[:20]), self.assertRaises(api.UploadError):
                self.client().preflight(self.approved())
            self.assertEqual(len(self.calls),1)

    def test_content_encoding_type_length_or_network_error_fails(self):
        for headers in ({"Content-Encoding":"gzip"},{"Content-Type":"text/html"},
                        {"Content-Length":"-1"},{"Content-Length":"2"},
                        {"Content-Length":"999999999"}):
            self.responses.clear()
            self.queue({"name":"ok"},**headers)
            with self.subTest(headers=headers), self.assertRaises(api.ProtocolError):
                self.client().preflight(self.approved())
        with patch("JoPrint.joprint_upload.http.client.HTTPSConnection",
                   side_effect=OSError(DUMMY)), self.assertRaises(api.NetworkError) as caught:
            self.client().preflight(self.approved())
        self.assertNotIn(DUMMY,str(caught.exception))

    def test_body_deadline_and_direct_tls_have_no_proxy_or_retry(self):
        self.account()
        with patch("JoPrint.joprint_upload.time.monotonic",side_effect=[0.0,21.0]), \
                self.assertRaises(api.NetworkError):
            self.client().preflight(self.approved())
        self.assertEqual(len(self.calls),1)
        self.calls.clear()
        self.responses.clear()
        self.account()
        self.storage()
        with patch.dict(os.environ,{"HTTPS_PROXY":"http://evil.invalid:9",
                                    "HTTP_PROXY":"http://evil.invalid:9"}):
            result = self.client().preflight(self.approved())
        self.assertFalse(result["upload_allowed"])
        self.assertEqual(len(self.calls),2)

    def test_shutdown_guard_interrupts_header_or_body_and_always_cancels(self):
        owner = self
        events = []
        class ActiveSocket:
            def shutdown(self,mode):
                events.append(("shutdown",mode))
        class Connection:
            sock = ActiveSocket()
            def request(self,*args,**kwargs):
                pass
            def getresponse(self):
                owner.guard_callback()
                raise OSError("artificial stalled response")
            def close(self):
                events.append(("close",))
        class Guard:
            def __init__(self,deadline,callback):
                owner.assertEqual(deadline,20.0)
                owner.guard_callback = callback
            def start(self):
                events.append(("start",))
            def cancel(self):
                events.append(("cancel",))
        with patch("JoPrint.joprint_upload.http.client.HTTPSConnection",return_value=Connection()), \
                patch("JoPrint.joprint_upload.threading.Timer",Guard), \
                self.assertRaises(api.NetworkError):
            self.client().preflight(self.approved())
        self.assertEqual(events,[("start",),("shutdown",api.socket.SHUT_RDWR),
                                 ("cancel",),("close",)])

    def test_immutable_verified_bytes_not_a_later_replaced_source_are_prepared(self):
        approved = self.approved()
        self.source.write_bytes(b"; NOT PRINT RELEASED\n")
        request = api.prepare_request(approved)
        self.assertIn(PAYLOAD,request.body)
        self.assertNotIn(b"NOT PRINT RELEASED",request.body)
        with self.assertRaises(api.ReleaseError):
            self.approved()
        with self.assertRaises(api.ReleaseError):
            api.prepare_request(api.ApprovedFile("approved.gcode",DIGEST,b"changed"))

    def test_tls_verification_and_target_cannot_be_weakened(self):
        for kwargs in ({"endpoint":"http://printer.example.invalid"},
                       {"endpoint":None},
                       {"endpoint":"https://printer.example.invalid/path"},
                       {"endpoint":"https://u:p@printer.example.invalid"},
                       {"timeout":0},{"timeout":float("inf")},{"timeout":True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.client(**kwargs)
        self.assertEqual(self.calls, [])

    def test_key_separation_permissions_and_exclusive_import(self):
        self.assertEqual(api.DEFAULT_KEY_FILE.name,"upload-api-key")
        with self.assertRaises(api.UnsafeSecret):
            api.load_upload_key(self.private/"status-api-key")
        self.key.chmod(0o644)
        with self.assertRaises(api.UnsafeSecret):
            api.load_upload_key(self.key)
        self.key.chmod(0o600)
        self.assertEqual(api.load_upload_key(self.key),DUMMY)
        with self.assertRaises(api.UnsafeSecret):
            api.install_upload_key(DUMMY,self.key)
        self.assertEqual(self.key.read_text(),DUMMY+"\n")

    def test_official_2_0_2_upload_schema_allows_only_null_folder(self):
        # files.py: model_dump(by_alias=True) includes UploadResponse.folder=None.
        # ApiAddedEntry contains these five fields, and local read_file adds download.
        entry = self.entry()
        entry.pop("size")
        entry.pop("type")
        entry["display"] = "approved.gcode"
        official = {"file":entry,"folder":None,"done":True,
                    "effectiveSelect":False,"effectivePrint":False}
        try:
            result = api.validate_upload_response(official,self.approved(),endpoint="https://printer.example.invalid")
        except api.ProtocolError:
            self.fail("Official 2.0.2 serialized file upload includes folder:null")
        self.assertTrue(result["validated_contract"])
        with self.assertRaises(api.ProtocolError):
            api.validate_upload_response({**official,"folder":entry},self.approved(),endpoint="https://printer.example.invalid")
        self.assertFalse(result["implicit_reselect_excluded"])

    def test_upload_response_contract_is_strict_and_uses_no_raw_output(self):
        payload = {"file":self.entry(),"done":True,"effectiveSelect":False,"effectivePrint":False}
        result = api.validate_upload_response(payload,self.approved(),endpoint="https://printer.example.invalid")
        self.assertFalse(result["print_released"])
        for changes in ({"effectiveSelect":True},{"effectivePrint":True},{"done":False},
                        {"effectivePrint":0},{"file":{**self.entry(),"origin":"printer"}},
                        {"file":{**self.entry(),"name":"other.gcode"}},{"secret":DUMMY}):
            with self.subTest(changes=changes), self.assertRaises(api.ProtocolError):
                api.validate_upload_response({**payload,**changes},self.approved(),endpoint="https://printer.example.invalid")
        self.assertEqual(self.calls, [])

    def test_cli_default_is_offline_and_key_import_requires_masked_tty(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(api.main([]),0)
        self.assertFalse(json.loads(out.getvalue())["upload_available"])
        self.assertEqual(self.calls, [])
        with patch("JoPrint.joprint_upload.sys.stdin.isatty",return_value=False), \
                patch("JoPrint.joprint_upload.getpass.getpass",side_effect=AssertionError("prompt")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(api.main(["configure-key"]),2)
        def warn(*args):
            import warnings
            warnings.warn("no masking",api.getpass.GetPassWarning)
        with patch("JoPrint.joprint_upload.sys.stdin.isatty",return_value=True), \
                patch("JoPrint.joprint_upload.sys.stderr.isatty",return_value=True), \
                patch("JoPrint.joprint_upload.getpass.getpass",side_effect=warn), \
                patch("JoPrint.joprint_upload.install_upload_key") as install, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(api.main(["configure-key"]),2)
            install.assert_not_called()

if __name__ == "__main__":
    unittest.main()
