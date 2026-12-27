import base64
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from JoLight.kicam_transport import KiCamNetworkTransport, FallbackKiCamTransport, UnifiedFrame

JPEG = b"\xff\xd8example\xff\xd9"
ROLE = "kicam_left"
ID = "synthetic-camera"


class Source:
    def __init__(self, *, identity=ID, health=None, frame=None):
        self.identity = identity
        self.health_value = {"state":"OK"} if health is None else health
        self.frame_value = frame or UnifiedFrame(ID, ROLE, "2026-01-01T00:00:00Z", 1, 2, JPEG)
        self.calls = []
    def identify(self):
        self.calls.append("identify")
        if isinstance(self.identity, Exception): raise self.identity
        return {"device_id":self.identity}
    def health(self):
        self.calls.append("health")
        return self.health_value
    def capabilities(self): return {}
    def snapshot(self):
        self.calls.append("snapshot")
        return self.frame_value
    inference = snapshot
    def close(self): self.calls.append("close")


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.responses = {"/v1/identify":{"device_id":ID,"role":ROLE},
                          "/v1/health":{"state":"OK"},
                          "/v1/capabilities":{"snapshot":True},
                          "/v1/snapshot":{"jpeg":base64.b64encode(JPEG).decode(),"width":16,"height":16,"device_id":ID}}
        outer=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                outer.requests.append(self.path)
                value=outer.responses[self.path]
                if isinstance(value,tuple):
                    self.send_response(value[0]); self.send_header("Location",value[1]); self.end_headers(); return
                raw=value if isinstance(value,bytes) else json.dumps(value).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.addCleanup(server.server_close)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        self.addCleanup(server.shutdown)
        self.camera=KiCamNetworkTransport(f"http://127.0.0.1:{server.server_port}",ID,ROLE)

    def test_actual_http_frame_and_identity_bracketing(self):
        frame=self.camera.snapshot()
        self.assertEqual(self.requests,["/v1/identify","/v1/snapshot","/v1/identify"])
        self.assertEqual(frame.jpeg,JPEG)
        self.assertTrue(frame.frame_identity_reported)
        self.assertFalse(frame.device_authenticated)
        self.assertGreaterEqual(frame.receive_monotonic_ns,frame.request_monotonic_ns)

    def test_wrong_identity_no_capture(self):
        self.responses["/v1/identify"]={"device_id":"other"}
        with self.assertRaises(ValueError): self.camera.snapshot()
        self.assertEqual(self.requests,["/v1/identify"])

    def test_conflicting_frame_identity_rejected(self):
        self.responses["/v1/snapshot"]["device_id"]="wrong"
        with self.assertRaises(ValueError): self.camera.snapshot()

    def test_no_frame_identity_is_not_invented(self):
        del self.responses["/v1/snapshot"]["device_id"]
        frame=self.camera.snapshot()
        self.assertFalse(frame.frame_identity_reported)
        self.assertFalse(frame.device_authenticated)

    def test_redirect_not_followed(self):
        self.responses["/v1/identify"]=(302,"http://127.0.0.1:1/other")
        with self.assertRaises(ConnectionError): self.camera.identify()
        self.assertEqual(self.requests,["/v1/identify"])

    def test_invalid_dimensions_and_duplicate_keys(self):
        self.responses["/v1/snapshot"]["width"]=True
        with self.assertRaises(ValueError): self.camera.snapshot()
        self.responses["/v1/identify"]=b'{"device_id":"wrong","device_id":"synthetic-camera"}'
        with self.assertRaises(ValueError): self.camera.identify()

    def test_public_and_ambiguous_origins_rejected(self):
        for url in ("http://example.org","http://8.8.8.8","http://user@127.0.0.1","http://127.0.0.1/?q=1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                KiCamNetworkTransport(url,ID,ROLE)


class FallbackTests(unittest.TestCase):
    def test_primary_healthy_and_usb_unused(self):
        n,u=Source(),Source()
        mixed=FallbackKiCamTransport(n,u,ID,ROLE)
        mixed.snapshot()
        self.assertEqual(mixed.route_state,"network_primary")
        self.assertEqual(u.calls,[])

    def test_conflicting_health_response_uses_usb(self):
        n=Source(health={"device_id":"wrong"});u=Source()
        mixed=FallbackKiCamTransport(n,u,ID,ROLE)
        self.assertEqual(mixed.health()["transport_state"],"usb_fallback")
        self.assertEqual(u.calls,["identify","health","identify"])

    def test_invalid_frame_type_and_wrong_fallback_identity(self):
        n=Source(frame={"bad":True});u=Source(identity="wrong")
        mixed=FallbackKiCamTransport(n,u,ID,ROLE)
        with self.assertRaises(RuntimeError): mixed.snapshot()
        self.assertNotIn("snapshot",u.calls)
        self.assertEqual(mixed.route_state,"unavailable")

    def test_closed_transport_not_reused(self):
        n=Source(); mixed=FallbackKiCamTransport(n,n,ID,ROLE)
        mixed.close();mixed.close()
        self.assertEqual(n.calls,["close"])
        with self.assertRaises(RuntimeError): mixed.health()
        self.assertEqual(n.calls,["close"])

    def test_no_fallback_same_source_twice(self):
        n=Source(identity=ConnectionError("private secret"))
        mixed=FallbackKiCamTransport(n,n,ID,ROLE)
        with self.assertRaises(RuntimeError): mixed.health()
        self.assertEqual(n.calls,["identify"])
        self.assertEqual(mixed.last_primary_error,"network unavailable")

    def test_injected_adapter_reconnect_during_read_rejected(self):
        class Reconnect(Source):
            def health(self):
                self.identity="other"
                return {"state":"OK"}
        mixed=FallbackKiCamTransport(None,Reconnect(),ID,ROLE)
        with self.assertRaises(RuntimeError):
            mixed.health()
        self.assertEqual(mixed.route_state,"unavailable")
