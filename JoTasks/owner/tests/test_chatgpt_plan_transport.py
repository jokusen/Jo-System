"""Transport contract and fail-closed routing; no real inference."""
import json
import subprocess
import unittest
from unittest.mock import patch

import chatgpt_plan_transport as t
import test_chatgpt_plan_responses as fixtures


class TransportTests(unittest.TestCase):
    def setUp(self):
        fixture=fixtures.ResponsesTests()
        fixture.setUp()
        self.bound,self.model=fixture.bound,fixture.model
        self.wire=fixture.wire(fixture.events)

    def test_public_gate_never_reads_or_contacts_provider(self):
        with patch.object(t,"_exchange") as exchange, patch.object(t.subprocess,"run") as run:
            self.assertEqual(t.execute(self.bound,self.model)["reason"],"HARD_GENERATION_LIMIT_UNSUPPORTED")
            exchange.assert_not_called();run.assert_not_called()

    def test_single_fixed_post_secret_only_in_stdin(self):
        with patch.object(t,"_version"), patch.object(t.subprocess,"run") as run:
            run.return_value=subprocess.CompletedProcess([],0,self.wire,b"200\ttext/event-stream\n")
            got=t._exchange(self.bound,self.model,"synthetic-token")
        self.assertEqual(got["state"],"TRANSCRIPT_PARSED")
        self.assertFalse(got["candidate"]["model_call_verified"])
        self.assertFalse(got["dispatch_authorized"])
        run.assert_called_once()
        args=run.call_args.args[0]; kw=run.call_args.kwargs
        self.assertEqual(args[:2],["/usr/bin/curl","-q"])
        self.assertEqual(args[-1],"https://api.openai.com/v1/responses")
        self.assertNotIn("synthetic-token",str(args))
        self.assertEqual(kw["input"],b"Authorization: Bearer synthetic-token\n")
        self.assertEqual(kw["env"],{"PATH":"/usr/bin:/bin","LANG":"C"})
        self.assertEqual(kw["timeout"],121)
        for option,value in (("--max-time","120"),("--max-filesize","262144"),
                             ("--retry","0"),("--proto","=https"),("--proxy","")):
            self.assertEqual(args[args.index(option)+1],value)
        body=json.loads(args[args.index("--data-binary")+1])
        self.assertFalse(body["store"]);self.assertTrue(body["stream"])
        self.assertNotIn("tools",body);self.assertNotIn("max_output_tokens",body)

    def test_failed_or_non_sse_transfers_never_return_candidate(self):
        for rc,err,want in ((22,b"429\tapplication/json\n","RATE_LIMITED"),
                (22,b"401\tapplication/json\n","ACCESS_UNAVAILABLE"),
                (28,b"200\ttext/event-stream\n","TRANSFER_UNCERTAIN"),
                (63,b"200\ttext/event-stream\n","TRANSFER_UNCERTAIN"),
                (0,b"302\ttext/html\n","TRANSFER_UNVERIFIED"),
                (0,b"200\tapplication/json\n","TRANSFER_UNVERIFIED")):
            with self.subTest(rc=rc,err=err),patch.object(t,"_version"),patch.object(t.subprocess,"run") as run:
                run.return_value=subprocess.CompletedProcess([],rc,self.wire,err)
                result=t._exchange(self.bound,self.model,"synthetic-token")
                self.assertEqual(result["state"],want)
                self.assertIsNone(result["candidate"])
                self.assertEqual(t.diagnostic(result["diagnostic"]),result["diagnostic"])
                run.assert_called_once()

    def test_rejected_format_diagnostics_never_accept_or_copy_raw_data(self):
        cases=(
            (b"200\tapplication/json\n",b'{"error":{"code":"subscription_sharing_usage_limit_exceeded","message":"PRIVATE"}}',
             "EXACT_HTTP_200_TYPE_JSON_BODY_JSON_ERROR_ERROR_USAGE_LIMIT"),
            (b"200\tapplication/json\n",b'{"detail":"PRIVATE"}',
             "EXACT_HTTP_200_TYPE_JSON_BODY_JSON_DETAIL_ERROR_NONE"),
            (b"200\tapplication/json\n",b'{"object":"response","output":"PRIVATE"}',
             "EXACT_HTTP_200_TYPE_JSON_BODY_JSON_RESPONSE_ERROR_NONE"),
            (b"200\ttext/html\n",b'<!DOCTYPE html>PRIVATE',
             "EXACT_HTTP_200_TYPE_HTML_BODY_HTML_ERROR_NONE"),
            (b"302\t\n",b'',
             "EXACT_HTTP_302_TYPE_ABSENT_BODY_EMPTY_ERROR_NONE"),
            (b"PRIVATE\n200\ttext/event-stream\n",b'data: PRIVATE',
             "EXTRA_STDERR_HTTP_200_TYPE_SSE_BODY_SSE_ERROR_NONE"),
            (b"200\tPRIVATE\n",b'{"error":{"code":"PRIVATE"}}',
             "EXACT_HTTP_200_TYPE_OTHER_BODY_JSON_ERROR_ERROR_OTHER"),
            (b"PRIVATE",b'{"broken":PRIVATE}',
             "UNPARSED_HTTP_000_TYPE_UNKNOWN_BODY_JSON_INVALID_ERROR_NONE"),
        )
        for metadata,body,suffix in cases:
            with self.subTest(suffix=suffix),patch.object(t,"_version"), \
                 patch.object(t.subprocess,"run") as run, \
                 patch.object(t.protocol,"parse_transcript") as parser:
                run.return_value=subprocess.CompletedProcess([],0,body,metadata)
                result=t._exchange(self.bound,self.model,"synthetic-token")
                code="RESPONSE_FORMAT_"+suffix
                self.assertEqual(result,{"state":"TRANSFER_UNVERIFIED","candidate":None,
                                         "diagnostic":code})
                self.assertEqual(t.diagnostic(code),code)
                self.assertNotIn("PRIVATE",str(result))
                run.assert_called_once();parser.assert_not_called()
        self.assertEqual(t.diagnostic("RESPONSE_FORMAT_EXACT_HTTP_200_TYPE_PRIVATE_BODY_OTHER_ERROR_NONE"),"UNKNOWN")
        self.assertEqual(t.diagnostic("RESPONSE_FORMAT_EXACT_HTTP_999_TYPE_JSON_BODY_OTHER_ERROR_NONE"),"UNKNOWN")

    def test_leading_stderr_blank_line_is_not_exact_metadata(self):
        for prefix in (b"\n", b"\n\n", b"\r\n"):
            with self.subTest(prefix=prefix), patch.object(t,"_version"), \
                 patch.object(t,"_run_transfer") as transfer, \
                 patch.object(t.protocol,"parse_transcript") as parser:
                transfer.return_value=subprocess.CompletedProcess(
                    [],0,b"data: PRIVATE",prefix+b"200\ttext/event-stream\n")
                result=t._exchange(self.bound,self.model,"synthetic-token")
                self.assertEqual(result,{"state":"TRANSFER_UNVERIFIED","candidate":None,
                    "diagnostic":"RESPONSE_FORMAT_EXTRA_STDERR_HTTP_200_TYPE_SSE_BODY_SSE_ERROR_NONE"})
                transfer.assert_called_once()
                parser.assert_not_called()

    def test_partial_timeout_and_invalid_token(self):
        with patch.object(t,"_version"),patch.object(t.subprocess,"run") as run:
            run.return_value=subprocess.CompletedProcess([],0,self.wire[:-1],b"200\ttext/event-stream\n")
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token")["state"],"TRANSFER_UNCERTAIN")
            run.side_effect=subprocess.TimeoutExpired("synthetic",121)
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token")["state"],"TRANSFER_UNCERTAIN")
            run.reset_mock()
            self.assertEqual(t._exchange(self.bound,self.model,"bad\r\nheader")["state"],"INVALID_SESSION")
            run.assert_not_called()

    def test_authority_rechecked_after_transport_preflight(self):
        with patch.object(t,"_version"),patch.object(t.subprocess,"run") as run:
            def expired():
                raise ValueError("expired")
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token",
                                         before_post=expired)["state"],"TRANSFER_UNCERTAIN")
            run.assert_not_called()

    def test_untrusted_or_old_transport_blocks_before_post(self):
        with patch.object(t,"_version",side_effect=ValueError),patch.object(t.subprocess,"run") as run:
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token")["state"],"TRANSFER_UNCERTAIN")
            run.assert_not_called()

    def test_sanitized_diagnostics_do_not_replay_or_accept_failures(self):
        for rc, status, expected in (
                (6,b"000", "DNS"), (7,b"000", "CONNECT"),
                (28,b"200", "TIMEOUT"), (60,b"000", "TLS"),
                (63,b"200", "SIZE_LIMIT"), (22,b"400","HTTP_400"),
                (22,b"500","HTTP_500")):
            with self.subTest(rc=rc,status=status),patch.object(t,"_version"), \
                 patch.object(t.subprocess,"run") as run:
                run.return_value=subprocess.CompletedProcess([],rc,b"PRIVATE_RESPONSE",
                    status+b"\tapplication/json\n")
                result=t._exchange(self.bound,self.model,"synthetic-token")
                self.assertEqual(result,{"state":"TRANSFER_UNCERTAIN","candidate":None,
                                         "diagnostic":expected})
                self.assertNotIn("PRIVATE_RESPONSE",str(result))
                run.assert_called_once()

    def test_stream_failures_and_preflight_have_fixed_diagnostics(self):
        with patch.object(t,"_version"),patch.object(t.subprocess,"run") as run:
            run.return_value=subprocess.CompletedProcess([],0,self.wire[:-1],b"200\ttext/event-stream\n")
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token")["diagnostic"],
                             "SSE_INCOMPLETE_STREAM")
            run.assert_called_once()
            for reason,expected in (("OUTPUT_USAGE_EXCEEDS_ACCEPTANCE","SSE_OUTPUT_USAGE_EXCEEDS_ACCEPTANCE"),
                                    ("RESPONSE_BINDING","SSE_RESPONSE_BINDING"),
                                    ("PRIVATE_PROVIDER_STRING","STREAM_REJECTED")):
                run.reset_mock()
                with patch.object(t.protocol,"parse_transcript",side_effect=t.protocol.Rejected(reason)):
                    run.return_value=subprocess.CompletedProcess([],0,self.wire,b"200\ttext/event-stream\n")
                    result=t._exchange(self.bound,self.model,"synthetic-token")
                    self.assertEqual(result,{"state":"TRANSFER_UNCERTAIN","candidate":None,
                                             "diagnostic":expected})
                    run.assert_called_once()
        with patch.object(t,"_version",side_effect=ValueError("PRIVATE_LOCAL_STRING")), \
             patch.object(t.subprocess,"run") as run:
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token")["diagnostic"],
                             "CURL_PREFLIGHT")
            run.assert_not_called()
        self.assertEqual(t.diagnostic("PRIVATE_PROVIDER_STRING"),"UNKNOWN")
        self.assertEqual(t.diagnostic({"TLS":True}),"UNKNOWN")

    def test_real_curl_tls_stream_size_deadline_and_redirect(self):
        import http.server
        from pathlib import Path
        import socket
        import ssl
        import tempfile
        import threading
        import time

        try:
            t._version()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
        except (OSError,ValueError,subprocess.SubprocessError):
            self.skipTest("Trusted curl or loopback unavailable")
        if not Path("/usr/bin/openssl").is_file():
            self.skipTest("OpenSSL unavailable")
        with tempfile.TemporaryDirectory() as root:
            cert,key=Path(root)/"cert.pem",Path(root)/"key.pem"
            subprocess.run(["/usr/bin/openssl","req","-x509","-newkey","rsa:2048","-nodes",
                "-keyout",str(key),"-out",str(cert),"-days","1","-subj","/CN=localhost",
                "-addext","subjectAltName=IP:127.0.0.1"],check=True,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
            fixture=self
            class Peer(http.server.BaseHTTPRequestHandler):
                protocol_version="HTTP/1.1"
                def log_message(self,*args):pass
                def do_POST(self):
                    self.server.posts.append((self.path,self.headers.get("Authorization")))
                    self.rfile.read(int(self.headers["Content-Length"]))
                    if self.path=="/redirect":
                        self.send_response(302);self.send_header("Location","/normal")
                        self.send_header("Content-Length","0");self.end_headers();return
                    self.send_response(200);self.send_header("Content-Type","text/event-stream")
                    self.send_header("Transfer-Encoding","chunked");self.end_headers()
                    if self.path=="/slow":time.sleep(.6)
                    raw=b"x"*4096 if self.path=="/large" else fixture.wire
                    try:
                        self.wfile.write(("%x\r\n"%len(raw)).encode()+raw+b"\r\n0\r\n\r\n")
                        self.wfile.flush()
                    except OSError:pass
                def do_GET(self):
                    self.server.posts.append(("UNEXPECTED_GET",None))
                    self.send_response(500);self.send_header("Content-Length","0");self.end_headers()
            class Server(http.server.ThreadingHTTPServer):
                def handle_error(self,*args):pass
            with Server(("127.0.0.1",0),Peer) as server:
                server.posts=[]
                context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(cert,key)
                server.socket=context.wrap_socket(server.socket,server_side=True)
                worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
                try:
                    def invoke(path,*,trust=True,seconds=2,size=262144):
                        with patch.object(t.protocol,"MAX_SECONDS",seconds),patch.object(t.protocol,"MAX_STREAM",size):
                            args=t._arguments(self.bound,self.model)
                        args[-1]=f"https://127.0.0.1:{server.server_port}"+path
                        if trust:args[2:2]=["--cacert",str(cert)]
                        return subprocess.run(args,input=b"Authorization: Bearer synthetic-token\n",
                                              env=t.ENV,capture_output=True,timeout=4)
                    good=invoke("/normal")
                    self.assertEqual(good.returncode,0)
                    self.assertEqual(good.stdout,self.wire)
                    self.assertEqual(good.stderr,b"200\ttext/event-stream\n")
                    self.assertNotEqual(invoke("/untrusted",trust=False).returncode,0)
                    large=invoke("/large",size=1024)
                    self.assertEqual(large.returncode,63)
                    self.assertLessEqual(len(large.stdout),1024)
                    slow=invoke("/slow",seconds=.2)
                    self.assertEqual(slow.returncode,28)
                    redirected=invoke("/redirect")
                    self.assertTrue(redirected.stderr.startswith(b"302\t"))
                    self.assertEqual(server.posts,[(p,"Bearer synthetic-token") for p in
                                     ("/normal","/large","/slow","/redirect")])
                finally:
                    server.shutdown();worker.join(timeout=3)

    def test_cancelled_transfer_stops_real_child_and_does_not_replay(self):
        import sys
        import threading
        import time
        cancel=threading.Event()
        # Real local subprocess only, not a network transfer or a real token.
        timer=threading.Timer(.25,cancel.set);timer.start()
        start=time.monotonic()
        try:
            result=t._run_transfer([sys.executable,"-I","-B","-c",
              "import sys,time;sys.stdin.buffer.read();time.sleep(30)"],
              b"synthetic-token",cancel)
            self.assertIsNone(result)
            self.assertLess(time.monotonic()-start,3)
        finally:
            timer.cancel();timer.join(timeout=1)

    def test_pre_cancel_never_spawns(self):
        import threading
        cancel=threading.Event();cancel.set()
        with patch.object(t.subprocess,"Popen") as spawn:
            self.assertIsNone(t._run_transfer(["unused"],b"synthetic-token",cancel))
            spawn.assert_not_called()

    def test_bound_streamed_usage_denial_is_paused_without_retry(self):
        fixture=fixtures.ResponsesTests();fixture.setUp()
        start=fixture.events[0]
        terminal={"type":"response.failed","response":{
            "id":"resp_fixture","model":self.model,"status":"failed",
            "error":{"code":"subscription_sharing_usage_limit_exceeded"}}}
        with patch.object(t,"_version"),patch.object(t.subprocess,"run") as run:
            run.return_value=subprocess.CompletedProcess([],0,fixture.wire([start,terminal]),
                                                          b"200\ttext/event-stream\n")
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token"),
                             {"state":"RATE_LIMITED","candidate":None,
                              "diagnostic":"HTTP_RATE_LIMIT"})
            run.assert_called_once()
            terminal["response"]["id"]="other"
            run.return_value=subprocess.CompletedProcess([],0,fixture.wire([start,terminal]),
                                                          b"200\ttext/event-stream\n")
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token")["state"],
                             "TRANSFER_UNCERTAIN")


    def test_fixed_unsupported_event_diagnostics_never_accept(self):
        f=fixtures.ResponsesTests();f.setUp()
        for kind,expected in (("response.output_text.annotation.added","SSE_UNSUPPORTED_EVENT_ANNOTATION"),
                ("response.refusal.delta","SSE_UNSUPPORTED_EVENT_REFUSAL"),
                ("response.function_call_arguments.delta","SSE_UNSUPPORTED_EVENT_TOOL"),
                ("response.compaction.compacting","SSE_UNSUPPORTED_EVENT_COMPACTION"),
                ("response.audio.delta","SSE_UNSUPPORTED_EVENT_AUDIO"),
                ("PRIVATE_PROVIDER_VALUE","SSE_UNSUPPORTED_EVENT")):
            with self.subTest(kind=kind),patch.object(t,"_version"),patch.object(t.subprocess,"run") as run:
                wire=f.wire([f.events[0],{"type":kind,"delta":"PRIVATE_BODY"},*f.events[1:]])
                run.return_value=subprocess.CompletedProcess([],0,wire,b"200\ttext/event-stream\n")
                # Use real exact curl metadata, never a provider call.
                result=t._exchange(f.bound,f.model,"synthetic-token")
                self.assertEqual(result["diagnostic"],expected)
                self.assertIsNone(result["candidate"])
                self.assertNotIn("PRIVATE",str(result))
                run.assert_called_once()

    def test_public_event_names_have_distinct_fixed_rejection_codes(self):
        f=fixtures.ResponsesTests();f.setUp()
        self.assertEqual(len(t.protocol.OTHER_EVENT_CODES),46)
        self.assertEqual(len(set(t.protocol.OTHER_EVENT_CODES.values())),46)
        for kind,reason in t.protocol.OTHER_EVENT_CODES.items():
            with self.subTest(kind=kind),patch.object(t,"_version"),patch.object(t.subprocess,"run") as run:
                wire=f.wire([f.events[0],{"type":kind,"delta":"PRIVATE_BODY"},*f.events[1:]])
                run.return_value=subprocess.CompletedProcess([],0,wire,b"200\ttext/event-stream\n")
                result=t._exchange(f.bound,f.model,"synthetic-token")
                self.assertEqual(result,{"state":"TRANSFER_UNCERTAIN","candidate":None,"diagnostic":"SSE_"+reason})
                self.assertEqual(t.diagnostic(result["diagnostic"]),result["diagnostic"])
                self.assertNotIn("PRIVATE_BODY",str(result))
                run.assert_called_once()

    def test_unknown_protocol_event_fingerprint_does_not_retain_name_or_body(self):
        import hashlib
        f=fixtures.ResponsesTests();f.setUp()
        kind="response.synthetic_unknown.delta"
        expected="SSE_UNSUPPORTED_EVENT_FINGERPRINT_"+hashlib.sha256(kind.encode()).hexdigest()
        for value,want in ((kind,expected),("PRIVATE_PROVIDER_VALUE","SSE_UNSUPPORTED_EVENT"),
                           ("response.private_123.delta","SSE_UNSUPPORTED_EVENT"),
                           ("response."+("a"*97)+".delta","SSE_UNSUPPORTED_EVENT")):
            with self.subTest(value=value),patch.object(t,"_version"),patch.object(t.subprocess,"run") as run:
                wire=f.wire([f.events[0],{"type":value,"delta":"PRIVATE_BODY"},*f.events[1:]])
                run.return_value=subprocess.CompletedProcess([],0,wire,b"200\ttext/event-stream\n")
                result=t._exchange(f.bound,f.model,"synthetic-token")
                self.assertEqual(result,{"state":"TRANSFER_UNCERTAIN","candidate":None,"diagnostic":want})
                self.assertEqual(t.diagnostic(want),want)
                self.assertNotIn(value,str(result))
                self.assertNotIn("PRIVATE_BODY",str(result))
                run.assert_called_once()
        for value in (expected+"a",expected[:-1],expected.upper(),"SSE_UNSUPPORTED_EVENT_FINGERPRINT_PRIVATE"):
            self.assertEqual(t.diagnostic(value),"UNKNOWN")
        with patch.object(t,"_version"),patch.object(t.subprocess,"run") as run,patch.object(
                t.protocol,"parse_transcript",side_effect=t.protocol.Rejected(expected.removeprefix("SSE_"))):
            run.return_value=subprocess.CompletedProcess([],0,self.wire,b"200\ttext/event-stream\n")
            self.assertEqual(t._exchange(self.bound,self.model,"synthetic-token")["diagnostic"],"STREAM_REJECTED")
            run.assert_called_once()
