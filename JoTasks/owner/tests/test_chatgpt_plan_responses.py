"""Synthetic Responses transcripts: no provider, network, token or job."""
import copy
import json
import unittest
from unittest.mock import patch

import ai_software
import chatgpt_plan_responses as r


class ResponsesTests(unittest.TestCase):
    def setUp(self):
        self.bound = ai_software.request("a"*32, "b"*40)
        self.model = "fixture-model"
        self.text = json.dumps({k:self.bound[k] for k in
            ("task_id","parent_sha","spec_sha256")} |
            {"path":"intervals.py","content":"def merge_intervals(intervals):\n    return []\n"})
        start = {"id":"resp_fixture","model":self.model,"status":"in_progress",
                 "tools":[],"store":False}
        message = {"id":"msg_fixture","type":"message","role":"assistant",
                   "status":"completed","content":[{"type":"output_text","text":self.text}]}
        self.events = [
            {"type":"response.created","response":start},
            {"type":"response.output_item.added","item":{"id":"msg_fixture","type":"message","role":"assistant"}},
            {"type":"response.output_text.delta","item_id":"msg_fixture","content_index":0,"delta":self.text[:40]},
            {"type":"response.output_text.delta","item_id":"msg_fixture","content_index":0,"delta":self.text[40:]},
            {"type":"response.output_text.done","item_id":"msg_fixture","content_index":0,"text":self.text},
            {"type":"response.output_item.done","item":message},
            {"type":"response.completed","response":start | {"status":"completed",
              "output":[{"type":"reasoning","id":"rs_fixture"},message],
              "usage":{"input_tokens":400,"output_tokens":500,"total_tokens":900}}}]

    def wire(self, events):
        return b"".join(("event: "+e["type"]+"\r\ndata: "+json.dumps(e)+"\r\n\r\n").encode()
                        for e in events)

    def parse(self, events=None):
        data = self.wire(self.events if events is None else events)
        return r.parse_transcript((data[i:i+17] for i in range(0,len(data),17)),self.bound,self.model)

    def test_request_is_fixed_and_not_dispatchable(self):
        body=r.request_body(self.bound,self.model)
        self.assertEqual(body,{"model":self.model,"input":[{"role":"user","content":ai_software.prompt(self.bound)}],
                               "store":False,"stream":True})
        self.assertFalse(r.readiness(self.bound,self.model)["dispatch_authorized"])
        self.assertEqual(r.readiness(self.bound,self.model)["model_calls"],0)
        with self.assertRaises(ValueError):r.request_body(self.bound | {"allowed_files":["other.py"]},self.model)
        with self.assertRaises(ValueError):r.request_body(self.bound,"bad model")

    def test_complete_fragmented_transcript_is_not_live_evidence(self):
        got=self.parse()
        self.assertEqual(got["status"],"OFFLINE_TRANSCRIPT_VALID")
        self.assertEqual(got["candidate"],ai_software.candidate(self.text,self.bound))
        self.assertFalse(got["candidate"]["model_call_verified"])
        self.assertFalse(got["candidate"]["model_identity_verified"])
        self.assertIsNone(got["candidate"]["cost_cents"])
        self.assertFalse(got["dispatch_authorized"])
        self.assertFalse(got["hard_generation_cap_verified"])
        self.assertFalse(got["credit_policy_verified"])

    def test_no_terminal_failure_or_extra_events(self):
        for events in (self.events[:-1],
                       self.events[:-1]+[{"type":"response.failed","response":{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}}],
                       self.events[:-1]+[{"type":"response.incomplete"}],
                       self.events+[self.events[0]]):
            with self.subTest(events=len(events)),self.assertRaises(ValueError):self.parse(events)

    def test_wrong_response_model_text_or_usage(self):
        for field,value in (("id","different"),("model","different"),("store",True),
                            ("tools",[{"type":"web_search"}]),("status","incomplete"),
                            ("usage",{"input_tokens":1,"output_tokens":769,"total_tokens":770}),
                            ("usage",{"input_tokens":True,"output_tokens":1,"total_tokens":2})):
            events=copy.deepcopy(self.events)
            events[-1]["response"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):self.parse(events)
        events=copy.deepcopy(self.events)
        events[-1]["response"]["output"][1]["content"][0]["text"]="changed"
        with self.assertRaises(ValueError):self.parse(events)

    def test_tool_refusal_or_mismatched_message_is_rejected(self):
        for kind in ("function_call","computer_call","web_search_call"):
            events=copy.deepcopy(self.events)
            events[1]["item"]["type"]=kind
            with self.subTest(kind=kind),self.assertRaises(ValueError):self.parse(events)
        events=copy.deepcopy(self.events)
        events[-1]["response"]["output"][1]["content"][0]["type"]="refusal"
        with self.assertRaises(ValueError):self.parse(events)
        events=copy.deepcopy(self.events);events[2]["item_id"]="other"
        with self.assertRaises(ValueError):self.parse(events)

    def test_malformed_duplicate_truncated_and_bounded_streams(self):
        for wire in (b'data: {"type":"response.created","type":"error"}\n\n',
                     self.wire(self.events)[:-1], b"x"*(r.MAX_LINE+1),
                     b"x"*(r.MAX_STREAM+1), b"event: mismatch\ndata: {\"type\":\"response.created\"}\n\n"):
            with self.assertRaises(ValueError):r.parse_transcript([wire],self.bound,self.model)
        events=copy.deepcopy(self.events);events[2]["delta"]="a"*(r.MAX_TEXT+1)
        with self.assertRaises(ValueError):self.parse(events)
        with patch.object(r,"MAX_EVENTS",1),self.assertRaises(ValueError):self.parse()

    def test_deadline_is_local_only(self):
        with self.assertRaises(ValueError):
            r.parse_transcript([self.wire(self.events)],self.bound,self.model,clock=iter([0,121]).__next__)


class DocumentedEventsTests(unittest.TestCase):
    wire = ResponsesTests.wire
    parse = ResponsesTests.parse
    def setUp(self):
        ResponsesTests.setUp(self)
        self.queued={"type":"response.queued","response":self.events[0]["response"]|{"status":"queued"}}
        self.reason={"type":"response.output_item.added","output_index":0,"item":{"id":"rs_fixture","type":"reasoning"}}
        self.delta={"type":"response.reasoning_text.delta","item_id":"rs_fixture","output_index":0,"content_index":0,"delta":"synthetic private"}
        self.done={"type":"response.reasoning_text.done","item_id":"rs_fixture","output_index":0,"content_index":0,"text":"synthetic private"}

    def test_documented_queued_after_created(self):
        got=self.parse([self.events[0],self.queued,*self.events[1:]])
        self.assertFalse(got["candidate"]["model_call_verified"])

    def test_documented_reasoning_text_is_not_output(self):
        got=self.parse([self.events[0],self.reason,self.delta,self.done,*self.events[1:]])
        self.assertEqual(got["candidate"],ai_software.candidate(self.text,self.bound))
        self.assertNotIn("synthetic private",str(got))

    def test_queued_wrong_binding_or_status_rejected(self):
        for changed in ({"id":"other"},{"model":"other"},{"status":"completed"},{"tools":[{"type":"web_search"}]},{"store":True}):
            with self.subTest(changed=changed),self.assertRaises(r.Rejected):
                self.parse([self.events[0],self.queued|{"response":self.queued["response"]|changed},*self.events[1:]])
        with self.assertRaises(r.Rejected):self.parse([self.queued,*self.events])

    def test_reasoning_events_require_matching_item(self):
        for changed in ({"item_id":"other"},{"output_index":1},{"content_index":True},{"delta":None}):
            with self.subTest(changed=changed),self.assertRaises(r.Rejected):
                self.parse([self.events[0],self.reason,self.delta|changed,*self.events[1:]])
        with self.assertRaises(r.Rejected):self.parse([self.events[0],self.delta,*self.events[1:]])
        events=copy.deepcopy(self.events)
        events[-1]["response"]["output"][0]["id"]="other"
        with self.assertRaises(r.Rejected):self.parse([events[0],self.reason,self.delta,self.done,*events[1:]])

    def test_no_terminal_and_extra_events_still_reject(self):
        for events in ([self.events[0],self.reason,self.delta,*self.events[1:-1]], self.events+[self.queued]):
            with self.assertRaises(r.Rejected):self.parse(events)
