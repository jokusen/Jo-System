"""Real owner/child pipe integration; synthetic responses, no inference."""
from dataclasses import replace
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

import ai_software
import codex_jobs
import jotasks
import chatgpt_plan_owner as direct
import chatgpt_plan_transport as transport
import test_http_diagnostic_claim as fixtures
import test_chatgpt_plan_responses as response_fixtures
from diagnostics.offline_http_metadata import response_metadata_claim as claim


def child_args(raw, body, metadata, *, delay=0):
    # The same local child writes the separate inherited header pipe and the
    # standard response/metadata streams. Only test data, no network.
    source = (
        "import os,sys,time\n"
        "sys.stdin.buffer.read()\n"
        "p=sys.argv[sys.argv.index('--dump-header')+1]\n"
        "with open(p,'wb') as f:f.write("+repr(raw)+")\n"
        "time.sleep("+repr(delay)+")\n"
        "sys.stdout.buffer.write("+repr(body)+");sys.stdout.buffer.flush()\n"
        "sys.stderr.buffer.write("+repr(metadata)+");sys.stderr.buffer.flush()\n")
    return [sys.executable,"-I","-B","-c",source,"synthetic-endpoint"]


class OwnerCaptureTests(unittest.TestCase):
    def setUp(self):
        fixtures.ClaimTests.setUp(self)
        parent=direct.intervals_ci_contract.BASELINE_SHA
        self.task=replace(self.task,parent_sha=parent)
        self.runtime=direct.Runtime(self.root,parent,self.task.external_grant_id,
            "gpt-6.2-sol",int(time.time())-1,int(time.time())+300)
        with jotasks.db() as c:
            c.execute("UPDATE codex_tasks SET contract=?,phase='QUEUED' WHERE job_id=?",
                      (json.dumps(self.task.__dict__,sort_keys=True,separators=(',',':')),self.job))

    def test_owner_failure_preserves_private_diagnostic_no_replay(self):
        @contextmanager
        def fake_store(path):
            yield 1
        raw=b"HTTP/2 200\r\nX-Request-ID: req_0123456789abcdef\r\nSet-Cookie: PRIVATE\r\n\r\n"
        args=child_args(raw,b"data: synthetic\n\n",b"200\t\n")
        real_popen=subprocess.Popen
        with patch.object(direct.renewal,"renew_if_due",return_value={"state":"NOT_DUE"}), \
             patch.object(direct.catalog,"existing_store",side_effect=fake_store), \
             patch.object(direct.catalog,"session",return_value="fixture-token"), \
             patch.object(transport,"_version"),patch.object(transport,"_arguments",return_value=args), \
             patch.object(transport.subprocess,"Popen",wraps=real_popen) as spawn:
            value=json.loads(codex_jobs.execute(jotasks.db,self.job,self.runtime,jotasks.now))
            self.assertEqual(value["phase"],"UNCERTAIN")
            self.assertFalse(value["model_call_verified"])
            self.assertEqual(value["transfer_diagnostic"],
                "STREAM_JSON")
            path=self.diag/f"job-{self.job}.json";saved=path.read_bytes()
            record=json.loads(saved)
            marker=json.loads((self.diag/f"claim-{self.job}.json").read_text())
            self.assertEqual(record["client_request_id"],marker["client_request_id"])
            self.assertEqual(record["header_content_type_state"],"MISSING")
            self.assertEqual(record["request_id_state"],"PRESENT")
            self.assertNotIn(b"PRIVATE",saved)
            self.assertNotIn(record["client_request_id"],json.dumps(value))
            self.assertNotIn(record["x_request_id"],json.dumps(value))
            with jotasks.db() as conn:
                codex_jobs.recover(conn,jotasks.now())
                self.assertEqual(conn.execute("SELECT count(*) FROM codex_external_grants").fetchone()[0],1)
            self.assertEqual(json.loads(codex_jobs.execute(jotasks.db,self.job,self.runtime,jotasks.now)),value)
            self.assertEqual(path.read_bytes(),saved)
            spawn.assert_called_once()

    def test_capture_does_not_change_successful_parser_result(self):
        with jotasks.db() as conn:
            conn.execute("UPDATE codex_tasks SET phase='STARTING' WHERE job_id=?",(self.job,))
        bound=claim.begin(jotasks.db,self.job,self.task,self.runtime)
        self.assertIsNotNone(bound);self.addCleanup(bound.close)
        fixture=response_fixtures.ResponsesTests();fixture.setUp()
        # Existing complete synthetic stream is already validated by parser tests.
        wire=fixture.wire(fixture.events).replace(
            fixture.bound["parent_sha"].encode(),self.task.parent_sha.encode()).replace(
            fixture.model.encode(),self.runtime.model.encode())
        exact_request=ai_software.request(self.task.request_id,self.task.parent_sha)
        args=child_args(self.raw,wire,b"200\ttext/event-stream\n")
        with patch.object(transport,"_version"),patch.object(transport,"_arguments",return_value=args):
            got=transport._exchange(exact_request,self.runtime.model,"fixture-token",diagnostic=bound)
        self.assertEqual(got["state"],"TRANSCRIPT_PARSED")
        self.assertFalse(got["dispatch_authorized"])
        self.assertFalse(got["candidate"]["model_call_verified"])
        self.assertTrue((self.diag/f"job-{self.job}.json").is_file())

    def test_cancelled_child_is_reaped_without_second_transfer(self):
        with jotasks.db() as conn:
            conn.execute("UPDATE codex_tasks SET phase='STARTING' WHERE job_id=?",(self.job,))
        bound=claim.begin(jotasks.db,self.job,self.task,self.runtime)
        self.assertIsNotNone(bound);self.addCleanup(bound.close)
        cancel=threading.Event()
        args=child_args(self.raw,b"unused",b"200\ttext/event-stream\n",delay=30)
        timer=threading.Timer(.25,cancel.set);timer.start()
        start=time.monotonic()
        real_popen=subprocess.Popen
        try:
            with patch.object(transport.subprocess,"Popen",wraps=real_popen) as spawn:
                self.assertIsNone(transport._run_transfer(args,b"fixture",cancel,diagnostic=bound))
                spawn.assert_called_once()
            self.assertLess(time.monotonic()-start,4)
        finally:
            timer.cancel();timer.join(timeout=1)
        self.assertFalse((self.diag/f"job-{self.job}.json").exists())
        self.assertTrue((self.diag/f"claim-{self.job}.json").is_file())

    def test_wrong_request_or_model_never_spawns(self):
        with jotasks.db() as conn:
            conn.execute("UPDATE codex_tasks SET phase='STARTING' WHERE job_id=?",(self.job,))
        bound=claim.begin(jotasks.db,self.job,self.task,self.runtime)
        self.assertIsNotNone(bound);self.addCleanup(bound.close)
        request=ai_software.request(self.task.request_id,self.task.parent_sha)
        with patch.object(transport,"_version") as version, \
             patch.object(transport,"_arguments") as args, \
             patch.object(transport,"_run_transfer") as call:
            for wrong,model in ((request,"wrong-model"),(request|{"task_id":"f"*32},self.runtime.model)):
                got=transport._exchange(wrong,model,"fixture-token",diagnostic=bound)
                self.assertEqual(got["diagnostic"],"AUTHORITY_RECHECK")
                self.assertIsNone(got["candidate"])
            version.assert_not_called();args.assert_not_called();call.assert_not_called()
        self.assertFalse((self.diag/f"job-{self.job}.json").exists())

    def test_consumed_context_cannot_start_second_transfer_after_preflight_failure(self):
        with jotasks.db() as conn:
            conn.execute("UPDATE codex_tasks SET phase='STARTING' WHERE job_id=?",(self.job,))
        bound=claim.begin(jotasks.db,self.job,self.task,self.runtime)
        self.assertIsNotNone(bound);self.addCleanup(bound.close)
        request=ai_software.request(self.task.request_id,self.task.parent_sha)
        with patch.object(transport,"_version",side_effect=ValueError("synthetic")) as version, \
             patch.object(transport,"_run_transfer") as call:
            first=transport._exchange(request,self.runtime.model,"fixture-token",diagnostic=bound)
            second=transport._exchange(request,self.runtime.model,"fixture-token",diagnostic=bound)
            self.assertEqual(first["diagnostic"],"CURL_PREFLIGHT")
            self.assertEqual(second["diagnostic"],"AUTHORITY_RECHECK")
            version.assert_called_once();call.assert_not_called()
        self.assertFalse((self.diag/f"job-{self.job}.json").exists())


class MissingHeaderCompatibilityTests(unittest.TestCase):
    """Same local child and inherited header pipe, no provider or credentials."""
    def setUp(self):
        f=response_fixtures.ResponsesTests();f.setUp()
        self.f=f;self.wire=f.wire(f.events)
        self.raw=b"HTTP/2 200\r\nDate: synthetic\r\n\r\n"

    def run_fixture(self,raw,body,meta=b"200\t\n"):
        from unittest.mock import Mock
        diag=Mock()
        diag.claim_for_transfer.return_value=True
        args=child_args(raw,body,meta)
        with patch.object(transport,"_version"),patch.object(transport,"_arguments",return_value=args), \
             patch.object(transport.subprocess,"Popen",wraps=subprocess.Popen) as spawn:
            result=transport._exchange(self.f.bound,self.f.model,"synthetic-token",diagnostic=diag)
        spawn.assert_called_once()
        diag.record.assert_called_once()
        return result

    def test_complete_missing_header(self):
        result=self.run_fixture(self.raw,self.wire)
        self.assertEqual(result["state"],"TRANSCRIPT_PARSED")
        self.assertFalse(result["dispatch_authorized"])
        self.assertFalse(result["candidate"]["model_call_verified"])

    def test_unavailable_invalid_duplicate_or_conflicting_headers(self):
        for raw in (b"",self.raw[:-1],b"HTTP/2 201\r\n\r\n",
                    self.raw+self.raw,b"HTTP/2 200\r\nContent-Type:\r\n\r\n",
                    b"HTTP/2 200\r\nContent-Type: text/html\r\n\r\n",
                    b"HTTP/2 200\r\nContent-Type: text/event-stream\r\nContent-Type: text/event-stream\r\n\r\n"):
            with self.subTest(raw=raw):
                result=self.run_fixture(raw,self.wire)
                self.assertEqual(result["state"],"TRANSFER_UNVERIFIED")
                self.assertIsNone(result["candidate"])

    def test_wrong_status_explicit_wrong_type_and_extra_stderr(self):
        for meta in (b"201\t\n",b"200\ttext/html\n",b"200\tapplication/json\n",b"extra\n200\t\n"):
            with self.subTest(meta=meta):
                self.assertIsNone(self.run_fixture(self.raw,self.wire,meta)["candidate"])

    def test_body_invalid_partial_or_non_sse(self):
        for body in (b"",b"<!doctype html>PRIVATE",b'{"error":"PRIVATE"}',
                     b"data: synthetic\n\n",self.wire[:-1],self.f.wire(self.f.events[:-1]),
                     self.wire+self.wire):
            with self.subTest(body=body[:20]):
                result=self.run_fixture(self.raw,body)
                self.assertIsNone(result["candidate"])
                self.assertNotIn("PRIVATE",str(result))

    def test_mismatched_response_policy_model_usage_and_text(self):
        import copy
        for key,value in (("id","wrong"),("model","wrong"),("store",True),
                          ("tools",[{"type":"web_search"}]),
                          ("usage",{"input_tokens":1,"output_tokens":769,"total_tokens":770})):
            events=copy.deepcopy(self.f.events);events[-1]["response"][key]=value
            with self.subTest(key=key):
                self.assertIsNone(self.run_fixture(self.raw,self.f.wire(events))["candidate"])

    def test_usage_limit_in_stream_not_success(self):
        events=[self.f.events[0],{"type":"response.failed","response":{
            "id":"resp_fixture","model":self.f.model,"status":"failed",
            "error":{"code":"subscription_sharing_usage_limit_exceeded"}}}]
        result=self.run_fixture(self.raw,self.f.wire(events))
        self.assertEqual(result["state"],"RATE_LIMITED")
        self.assertIsNone(result["candidate"])

    def test_missing_header_without_capture_still_denied(self):
        with patch.object(transport,"_version"),patch.object(transport.subprocess,"run") as run:
            run.return_value=subprocess.CompletedProcess([],0,self.wire,b"200\t\n")
            result=transport._exchange(self.f.bound,self.f.model,"synthetic-token")
        self.assertEqual(result["state"],"TRANSFER_UNVERIFIED")
        self.assertIsNone(result["candidate"])
