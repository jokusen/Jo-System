import http.client
import json
import os
from pathlib import Path
import tempfile
import unittest

from JoLight.mobile_monitor import (
    MobileMonitorServer, MobileMonitorState, _dashboard_html,
    load_or_create_monitor_token,
)

TOKEN="synthetic-monitor-token-123456"
JPEG=b"\xff\xd8synthetic\xff\xd9"


class MobileMonitorTests(unittest.TestCase):
    def test_state_keeps_latest_metrics_and_explicit_frame(self):
        state=MobileMonitorState(allow_frames=True)
        state.update(status="Synthetic run",cycle=3,completed_runs=8)
        state.update_frame(JPEG)
        self.assertEqual(state.snapshot()["completed_runs"],8)
        self.assertTrue(state.snapshot()["frame_available"])
        self.assertEqual(state.frame(),JPEG)
        state.update_frame(b"")
        self.assertFalse(state.snapshot()["frame_available"])
        self.assertEqual(state.frame(),b"")

    def test_state_rejects_unknown_fields_and_typed_values(self):
        state=MobileMonitorState()
        for values in ({"token":"private"}, {"cycle":True}, {"progress_percent":float("nan")},
                       {"running":"false"}, {"status":"x"*5000}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                state.update(**values)
        self.assertNotIn("token",state.snapshot())
        self.assertIsNone(state.snapshot()["completed_runs"])
        with self.assertRaises(PermissionError): state.update_frame(JPEG)

    def test_frame_age_is_independent_of_status_updates(self):
        current=[100.]
        state=MobileMonitorState(allow_frames=True,frame_max_age=2,clock=lambda:current[0],frame_clock=lambda:current[0])
        state.update_frame(JPEG)
        current[0]=103
        state.update(status="new status")
        self.assertFalse(state.snapshot()["frame_available"])
        self.assertEqual(state.frame(),b"")

    def test_token_persists_privately_and_corruption_is_not_silently_overwritten(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"mobile.json"
            first=load_or_create_monitor_token(path)
            self.assertEqual(first,load_or_create_monitor_token(path))
            self.assertGreaterEqual(len(first),20)
            if os.name=="posix": self.assertEqual(path.stat().st_mode & 0o777,0o600)
            path.write_text('{"token":"bad"}')
            with self.assertRaises(ValueError): load_or_create_monitor_token(path)
            self.assertEqual(path.read_text(),'{"token":"bad"}')

    def test_default_local_binding_and_invalid_token(self):
        server=MobileMonitorServer(port=0)
        self.assertEqual(server.host,"127.0.0.1")
        self.assertGreaterEqual(len(server.token),20)
        for kwargs in ({"host":"0.0.0.0"}, {"host":"192.168.11.3"}, {"host":"8.8.8.8","allow_lan":True},
                       {"token":"secret/path"}, {"port":True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                MobileMonitorServer(**kwargs)

    def test_bind_and_token_cannot_be_replaced_after_validation(self):
        server=MobileMonitorServer(port=0,token=TOKEN)
        for key,value in (("host","0.0.0.0"),("token","short"),("port",-1)):
            with self.subTest(key=key),self.assertRaises(AttributeError):
                setattr(server,key,value)

    def test_invalid_frame_clears_previous_candidate(self):
        state=MobileMonitorState(allow_frames=True)
        state.update_frame(JPEG)
        with self.assertRaises(ValueError): state.update_frame(b"not jpeg")
        self.assertFalse(state.snapshot()["frame_available"])

    def test_duplicate_token_file_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"token.json"
            path.write_text('{"version":1,"port":8765,"token":"synthetic-monitor-token-123456","token":"synthetic-other-token-123456"}')
            os.chmod(path,0o600)
            with self.assertRaises(ValueError): load_or_create_monitor_token(path)

    def test_dashboard_contains_no_control_endpoint(self):
        html=_dashboard_html().decode("utf-8")
        self.assertIn("Nur Lesen",html)
        self.assertIn("api/status",html)
        self.assertIn("frame.jpg",html)
        self.assertNotIn("/stop",html); self.assertNotIn("/control",html)

    def _request(self, server, method, path, headers=None):
        conn=http.client.HTTPConnection("127.0.0.1",server.bound_port,timeout=2)
        try:
            conn.request(method,path,headers=headers or {})
            response=conn.getresponse()
            return response.status,dict(response.getheaders()),response.read()
        finally: conn.close()

    def test_actual_loopback_get_only_and_token_protection(self):
        state=MobileMonitorState(allow_frames=True)
        state.update(status="Synthetic",completed_runs=0)
        state.update_frame(JPEG)
        server=MobileMonitorServer(state,token=TOKEN,port=0)
        try:
            url=server.start()
            self.assertTrue(url.startswith("http://127.0.0.1:"))
            status,headers,body=self._request(server,"GET",f"/{TOKEN}/api/status")
            self.assertEqual(status,200)
            data=json.loads(body)
            self.assertEqual(data["completed_runs"],0)
            self.assertFalse(data["frame_available"])
            self.assertIsNone(data["accepted_runs"])
            self.assertEqual(headers["Cache-Control"],"no-store")
            self.assertEqual(headers["Referrer-Policy"],"no-referrer")
            self.assertEqual(self._request(server,"GET",f"/{TOKEN}/frame.jpg")[0],404)
            self.assertEqual(self._request(server,"GET","/incorrect/api/status")[0],404)
            self.assertEqual(self._request(server,"POST",f"/{TOKEN}/api/status")[0],405)
            self.assertEqual(self._request(server,"GET",f"/{TOKEN}/api/status",
                                           {"Host":"foreign.example"})[0],404)
            self.assertEqual(self._request(server,"GET",f"/{TOKEN}/")[0],200)
        finally: server.stop()
        self.assertFalse(server.running)

    def test_actual_loopback_frame_requires_both_flags_and_clears(self):
        state=MobileMonitorState(allow_frames=True)
        state.update_frame(JPEG)
        server=MobileMonitorServer(state,port=0,token=TOKEN,share_frames=True)
        try:
            server.start()
            status,_,body=self._request(server,"GET",f"/{TOKEN}/frame.jpg")
            self.assertEqual((status,body),(200,JPEG))
            state.update_frame(b"")
            self.assertEqual(self._request(server,"GET",f"/{TOKEN}/frame.jpg")[0],503)
        finally: server.stop()

if __name__=="__main__": unittest.main()
