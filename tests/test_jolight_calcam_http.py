import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from JoLight.calcam_http import CalCamReader, CalCamError
from test_jolight_calcam_stream import candidate


class CalCamHTTPTests(unittest.TestCase):
    def setUp(self):
        self.requests=[]
        self.image=candidate()
        self.status={"protocol":"jolight-calcam-v1","camera_ready":True}
        self.responses={"/api/v1/status":self.status,"/capture.jpg":self.image}
        self.control=self.server(self.responses)
        self.reader=CalCamReader("127.0.0.1",status_port=self.control.server_port)

    def server(self,responses):
        outer=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                outer.requests.append((self.server.server_port,self.path))
                value=responses[self.path]
                if isinstance(value,tuple):
                    self.send_response(value[0]);self.send_header("Location",value[1]);self.end_headers();return
                is_json=isinstance(value,dict)
                raw=json.dumps(value).encode() if is_json else value
                self.send_response(200);self.send_header("Content-Type","application/json" if is_json else "image/jpeg")
                self.send_header("Content-Length",str(len(raw)));self.end_headers()
                self.wfile.write(raw)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.addCleanup(server.server_close)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        self.addCleanup(server.shutdown)
        return server

    def test_snapshot_compatibility_and_no_device_identity_claim(self):
        result=self.reader.capture()
        self.assertEqual(result.jpeg,self.image)
        self.assertEqual(result.transport,"snapshot")
        self.assertFalse(result.summary()["device_identity_verified"])
        self.assertFalse(result.summary()["image_decoded"])
        self.assertEqual([x[1] for x in self.requests],["/api/v1/status","/capture.jpg"])
        self.assertLessEqual(result.request_monotonic_ns,result.receive_monotonic_ns)

    def test_dedicated_stream_extracts_first_candidate_and_closes(self):
        stream=self.server({"/stream":b"--boundary\r\n"+self.image+b"\r\n"+candidate(b"y"*160)})
        self.status["stream_port"]=stream.server_port
        result=self.reader.capture()
        self.assertEqual(result.jpeg,self.image)
        self.assertEqual(result.transport,"mjpeg")
        self.assertEqual(self.requests,[(self.control.server_port,"/api/v1/status"),
                                        (stream.server_port,"/stream")])

    def test_snapshot_rejects_leading_or_multiple_frames(self):
        self.responses["/capture.jpg"]=self.image+self.image
        with self.assertRaises(CalCamError):self.reader.capture()
        self.responses["/capture.jpg"]=b"noise"+self.image
        with self.assertRaises(CalCamError):self.reader.capture()

    def test_wrong_protocol_and_camera_not_ready_no_capture(self):
        self.status["protocol"]="wrong"
        with self.assertRaises(CalCamError):self.reader.capture()
        self.status.update(protocol="jolight-calcam-v1",camera_ready=False)
        with self.assertRaises(CalCamError):self.reader.capture()
        self.assertTrue(all(path=="/api/v1/status" for _,path in self.requests))

    def test_malformed_stream_port_never_falls_back(self):
        self.status["stream_port"]="81"
        with self.assertRaises(CalCamError):self.reader.capture()
        self.assertEqual(len(self.requests),1)

    def test_redirect_is_not_followed(self):
        self.responses["/api/v1/status"]=(302,"http://127.0.0.1:1/other")
        with self.assertRaises(CalCamError):self.reader.capture()
        self.assertEqual(len(self.requests),1)

    def test_truncated_snapshot_rejected(self):
        self.responses["/capture.jpg"]=self.image[:-1]
        with self.assertRaises(CalCamError):self.reader.capture()

    def test_host_does_not_follow_advertised_address(self):
        self.status["ip"]="10.0.0.99"
        self.assertEqual(self.reader.capture().jpeg,self.image)
        self.assertTrue(all(port==self.control.server_port for port,_ in self.requests))

    def test_duplicate_status_fields_rejected(self):
        self.responses["/api/v1/status"]=b'{"protocol":"wrong","protocol":"jolight-calcam-v1"}'
        with self.assertRaises(CalCamError):self.reader.capture()
        self.assertEqual(len(self.requests),1)

    def test_unsupported_remote_hostname_and_timeout(self):
        for host in ("example.org","8.8.8.8","http://127.0.0.1","127.0.0.01"):
            with self.subTest(host=host),self.assertRaises(ValueError): CalCamReader(host)
        with self.assertRaises(ValueError): CalCamReader("127.0.0.1",timeout=float("nan"))
