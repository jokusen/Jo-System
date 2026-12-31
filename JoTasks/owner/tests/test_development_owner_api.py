"""JoControl migration regressions: JoTasks owner stays sole writer/auth boundary."""
import io
import json
import time
import unittest
from unittest.mock import Mock, patch
import jotasks

RID="0123456789abcdef0123456789abcdef"
PAYLOAD={"kind":"system","title":"Probe","priority":50,
         "repeat_seconds":0,"request_id":RID}

def handler(path, data=None, *, authorized=True, origin=True):
    h=object.__new__(jotasks.Handler)
    h.path=path
    h.headers={"Content-Type":"application/json","Content-Length":"0"}
    if data is not None:
        raw=json.dumps(data).encode()
        h.headers["Content-Length"]=str(len(raw))
        h.rfile=io.BytesIO(raw)
    h.authorized=lambda:authorized
    h.check_origin=lambda:origin
    result=[]
    h.reply=lambda code, body, cookie=None: result.append((code,body))
    return h,result

class DevelopmentOwnerApiTests(unittest.TestCase):
    def test_development_requires_separate_jotasks_session(self):
        h,out=handler("/api/development",authorized=False)
        with patch("jocontrol_tasks.tasks_snapshot") as read:
            h.do_GET()
        self.assertEqual(out[0][0],401)
        read.assert_not_called()
        old=object.__new__(jotasks.Handler)
        old.headers={"Cookie":"johome_session=old-home-token"}
        with patch.object(jotasks,"SESSIONS",{"old-home-token":time.time()+100}):
            self.assertFalse(old.authorized())

    def test_development_status_uses_moved_existing_adapter(self):
        h,out=handler("/api/development")
        snapshot={"source":"jotasks_sqlite_read_only","jobs":[]}
        with patch("jocontrol_tasks.tasks_snapshot",return_value=snapshot) as read:
            h.do_GET()
        self.assertEqual(out,[(200,snapshot)])
        read.assert_called_once_with(jotasks.DB)

    def test_development_provider_status_never_claims_external_ready(self):
        h,out=handler("/api/development/providers")
        h.do_GET()
        self.assertEqual(out[0][0],200)
        statuses={p["provider"]:p["status"] for p in out[0][1]["providers"]}
        for provider in ("codex","chatgpt_work","gemini"):
            self.assertEqual(statuses[provider],"UNAVAILABLE_NO_VERIFIED_ADAPTER")

    def test_planner_unavailable_is_visible_not_faked(self):
        h,out=handler("/api/development/planner")
        with patch("jocontrol_planner.planner_snapshot",side_effect=RuntimeError("unavailable")):
            h.do_GET()
        self.assertEqual(out[0][0],503)

    def test_valid_development_queue_reuses_existing_owner(self):
        h,out=handler("/api/development/queue",PAYLOAD)
        with patch.object(jotasks,"DEVELOPMENT_QUEUE_ATTEMPTS",[]), \
             patch.object(jotasks,"route_control_job",return_value=43) as writer:
            h.do_POST()
        self.assertEqual(out,[(201,{"ok":True,"id":43})])
        writer.assert_called_once_with("system","Probe",50,0,
            origin="jocontrol",source_ref="jocontrol:"+RID)

    def test_invalid_or_cross_origin_requests_never_reach_owner(self):
        examples=[({**PAYLOAD,"command":"shell"},True,400),
                  ({**PAYLOAD,"kind":"custom"},True,400),
                  ({**PAYLOAD,"priority":True},True,400),
                  (PAYLOAD,False,403)]
        for data,origin,status in examples:
            with self.subTest(data=data,origin=origin):
                h,out=handler("/api/development/queue",data,origin=origin)
                with patch.object(jotasks,"DEVELOPMENT_QUEUE_ATTEMPTS",[]), \
                     patch.object(jotasks,"route_control_job") as writer:
                    h.do_POST()
                self.assertEqual(out[0][0],status)
                writer.assert_not_called()

    def test_request_limit_does_not_call_owner(self):
        h,out=handler("/api/development/queue",PAYLOAD)
        with patch.object(jotasks,"DEVELOPMENT_QUEUE_ATTEMPTS",[time.monotonic()]*5), \
             patch.object(jotasks,"route_control_job") as writer:
            h.do_POST()
        self.assertEqual(out[0][0],429)
        writer.assert_not_called()

if __name__=="__main__":
    unittest.main()
