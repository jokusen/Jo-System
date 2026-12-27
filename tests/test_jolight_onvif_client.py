import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
import xml.etree.ElementTree as ET
from JoLight.onvif_client import OnvifClient, NetworkCameraError
from JoLight.onvif_metadata import NS


def envelope(body):
    return ('<s:Envelope '+ ' '.join(f'xmlns:{k}="{v}"' for k,v in NS.items()) +'><s:Body>'+body+'</s:Body></s:Envelope>').encode()


class OnvifClientTests(unittest.TestCase):
    def setUp(self):
        outer=self; self.requests=[]; self.responses={}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                raw=self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((self.path,raw,self.headers["Content-Type"]))
                value=outer.responses[self.path]
                if callable(value):value=value(raw)
                if isinstance(value,tuple):
                    self.send_response(value[0]);self.send_header("Location",value[1]);self.end_headers();return
                self.send_response(200);self.send_header("Content-Length",str(len(value)));self.end_headers();self.wfile.write(value)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.addCleanup(server.server_close)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        self.addCleanup(server.shutdown)
        self.origin=f"http://127.0.0.1:{server.server_port}"
        self.device=self.origin+"/onvif/device_service"
        self.media=self.origin+"/onvif/media"
        self.responses["/onvif/device_service"]=self.caps(self.media)
        self.responses["/onvif/media"]=self.media_reply

    def caps(self,addr):
        return envelope(f"<tds:GetCapabilitiesResponse><tds:Capabilities><tt:Media><tt:XAddr>{addr}</tt:XAddr></tt:Media></tds:Capabilities></tds:GetCapabilitiesResponse>")

    def media_reply(self,raw):
        if b"GetProfiles" in raw:
            return envelope('<trt:GetProfilesResponse><trt:Profiles token="a&amp;b"><tt:Name>Demo</tt:Name></trt:Profiles></trt:GetProfilesResponse>')
        return envelope('<trt:GetStreamUriResponse><trt:MediaUri><tt:Uri>rtsp://127.0.0.1:554/demo</tt:Uri></trt:MediaUri></trt:GetStreamUriResponse>')

    def test_real_http_three_read_only_soap_operations(self):
        r=OnvifClient(self.device).resolve()
        self.assertEqual(len(r),1)
        self.assertEqual(r[0].rtsp_uri,"rtsp://127.0.0.1:554/demo")
        self.assertEqual(r[0].token,"a&b")
        self.assertEqual([x[0] for x in self.requests],["/onvif/device_service","/onvif/media","/onvif/media"])
        self.assertIn(b"a&amp;b",self.requests[-1][1])
        self.assertNotIn("rtsp://",repr(r))

    def test_advertised_other_host_or_origin_rejected_without_contact(self):
        for endpoint in ("http://10.0.0.99/onvif/media","http://127.0.0.1:1/onvif/media"):
            self.responses["/onvif/device_service"]=self.caps(endpoint)
            with self.assertRaises(NetworkCameraError):OnvifClient(self.device).resolve()
        self.assertTrue(all(x[0]=="/onvif/device_service" for x in self.requests))

    def test_no_guessed_media_and_redirect_not_followed(self):
        self.responses["/onvif/device_service"]=envelope("<tds:GetCapabilitiesResponse><tds:Capabilities/></tds:GetCapabilitiesResponse>")
        with self.assertRaises(NetworkCameraError):OnvifClient(self.device).resolve()
        self.responses["/onvif/device_service"]=(302,self.media)
        with self.assertRaises(NetworkCameraError):OnvifClient(self.device).resolve()
        self.assertEqual(len(self.requests),2)

    def test_username_token_uses_digest_and_escapes(self):
        OnvifClient(self.device,username="demo&user",password="demo-password",allow_plain_http_credentials=True).resolve()
        self.assertEqual(len(self.requests),3)
        ns={"wsse":"http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd","wsu":"http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"}
        nonces=set()
        for _,raw,_ in self.requests:
            self.assertNotIn(b"demo-password",raw)
            root=ET.fromstring(raw)
            token=root.find(".//wsse:UsernameToken",ns)
            self.assertEqual(token.find("wsse:Username",ns).text,"demo&user")
            nonce=base64.b64decode(token.find("wsse:Nonce",ns).text)
            nonces.add(nonce)
            created=token.find("wsu:Created",ns).text
            expected=base64.b64encode(hashlib.sha1(nonce+created.encode()+b"demo-password").digest()).decode()
            self.assertEqual(token.find("wsse:Password",ns).text,expected)
        self.assertEqual(len(nonces),3)

    def test_plain_http_credential_opt_in_and_explicit_local_endpoint(self):
        with self.assertRaises(ValueError):OnvifClient(self.device,username="user",password="secret")
        for endpoint in ("http://example.org/onvif","http://8.8.8.8/onvif","http://user@127.0.0.1/onvif"):
            with self.assertRaises(ValueError):OnvifClient(endpoint)
        self.assertEqual(self.requests,[])

    def test_stream_error_kept_as_profile_failure(self):
        prior=self.media_reply
        self.responses["/onvif/media"]=lambda raw: prior(raw) if b"GetProfiles" in raw else envelope("<s:Fault/>")
        result=OnvifClient(self.device).resolve()[0]
        self.assertIsNone(result.rtsp_uri)
        self.assertEqual(result.status,"stream_unavailable")

    def test_no_profile_requests_for_oversized_inventory(self):
        self.responses["/onvif/media"]=envelope("<trt:GetProfilesResponse>"+''.join(f'<trt:Profiles token="p{i}"/>' for i in range(33))+"</trt:GetProfilesResponse>")
        with self.assertRaises(NetworkCameraError):OnvifClient(self.device).resolve()
        self.assertEqual(len(self.requests),2)

    def test_cross_host_rtsp_is_metadata_only_and_rejected(self):
        prior=self.media_reply
        self.responses["/onvif/media"]=lambda raw:prior(raw) if b"GetProfiles" in raw else envelope('<trt:GetStreamUriResponse><trt:MediaUri><tt:Uri>rtsp://10.0.0.9/demo</tt:Uri></trt:MediaUri></trt:GetStreamUriResponse>')
        result=OnvifClient(self.device).resolve()[0]
        self.assertIsNone(result.rtsp_uri)
        self.assertEqual(result.status,"stream_unavailable")

    def test_explicit_service_trailing_slashes_preserved(self):
        # Both endpoints deliberately accept only the trailing-slash version.
        self.responses["/onvif/device_service/"]=self.caps(self.media+"/")
        self.responses["/onvif/media/"]=self.media_reply
        result=OnvifClient(self.device+"/",media_url=self.media+"/").resolve()
        self.assertEqual(result[0].status,"uri_reported")
        self.assertEqual([x[0] for x in self.requests],
                         ["/onvif/device_service/","/onvif/media/","/onvif/media/"])
