"""Existing ONVIF/RTSP selection and preview; no real sockets/devices."""
import time
import unittest
from unittest.mock import Mock, patch
import numpy as np
from JoLight import network_camera as discovery
try:
    from JoLight import network_capture as net
except ImportError:
    net=None

NS='xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tds="http://www.onvif.org/ver10/device/wsdl" xmlns:trt="http://www.onvif.org/ver10/media/wsdl" xmlns:tt="http://www.onvif.org/ver10/schema"'

def xml(body):
    return f'<s:Envelope {NS}><s:Body>{body}</s:Body></s:Envelope>'.encode()

def caps(host="192.168.0.3"):
    return xml(f'<tds:GetCapabilitiesResponse><tds:Capabilities><tt:Media><tt:XAddr>http://{host}/onvif/media</tt:XAddr></tt:Media></tds:Capabilities></tds:GetCapabilitiesResponse>')

def profiles():
    return xml('<trt:GetProfilesResponse><trt:Profiles token="p&amp;1"><tt:Name>Main</tt:Name></trt:Profiles></trt:GetProfilesResponse>')

def stream(host="192.168.0.3"):
    return xml(f'<trt:GetStreamUriResponse><trt:MediaUri><tt:Uri>rtsp://{host}:554/stream?private=1</tt:Uri></trt:MediaUri></trt:GetStreamUriResponse>')


class NetworkPreviewTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(net,"ONVIF/RTSP adapter absent")

    def test_explicit_local_rtsp_and_redaction(self):
        uri=net.with_rtsp_credentials("192.168.0.3:554/secret?token=hidden","u@name","p:word")
        self.assertEqual(uri,"rtsp://u%40name:p%3Aword@192.168.0.3:554/secret?token=hidden")
        self.assertEqual(net.sanitize_rtsp_url(uri),"rtsp://192.168.0.3:554")
        self.assertNotIn("hidden",net.sanitize_rtsp_url(uri))
        self.assertNotIn("password",net.sanitize_rtsp_url("rtsp://u:password@outside.example"))
        for bad in ("rtsp://8.8.8.8/live","file:///tmp/secret","rtsp://camera.local/live",
                    "rtsp://192.168.0.3:0/live","rtsp://192.168.0.3/live#fragment",
                    "rtsp://u:pass@evil.example@192.168.0.3/live","rtsp://192.168.0.3/\nlive"):
            with self.assertRaises(net.NetworkCameraError):
                net.normalize_rtsp_url(bad)

    def test_manual_candidates_no_network(self):
        with patch.object(net,"HTTPConnection") as conn:
            c=net.common_rtsp_candidates("192.168.0.3","user","pass")
            self.assertEqual(len(c),5)
            self.assertTrue(all(x[1].startswith("rtsp://user:pass@192.168.0.3:554/") for x in c))
            conn.assert_not_called()

    def test_onvif_same_host_uses_strict_parsers_and_escaped_token(self):
        dev=discovery.OnvifDevice(("http://192.168.0.3/onvif/device",),())
        with patch.object(net,"_soap_request",side_effect=[caps(),profiles(),stream()]) as call:
            result=net.resolve_onvif_profiles(dev,"user","pass")
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].token,"p&1")
        self.assertIn("p&amp;1",call.call_args_list[2].args[1])
        self.assertNotIn("pass",repr(result[0]))
        self.assertNotIn("private",result[0].label)
        self.assertTrue(all(x.args[0].startswith("http://192.168.0.3/") for x in call.call_args_list))

    def test_onvif_foreign_media_or_stream_rejected(self):
        dev=discovery.OnvifDevice(("http://192.168.0.3/onvif/device",),())
        with patch.object(net,"_soap_request",return_value=caps("192.168.0.4")) as call:
            self.assertRaises(net.NetworkCameraError,net.resolve_onvif_profiles,dev,"u","p")
            self.assertEqual(call.call_count,1)
        with patch.object(net,"_soap_request",side_effect=[caps(),profiles(),stream("192.168.0.4")]) as call:
            self.assertRaises(net.NetworkCameraError,net.resolve_onvif_profiles,dev,"u","p")
            self.assertEqual(call.call_count,3)

    def test_onvif_wsse_digest_uses_original_standard_uris(self):
        import base64, hashlib, xml.etree.ElementTree as ET
        raw=net._soap_envelope("<trt:GetProfiles/>","u<&","a-secret")
        self.assertNotIn(b"a-secret",raw)
        root=ET.fromstring(raw)
        ns={"wsse":net._WSSE,"wsu":net._WSU}
        pw=root.find(".//wsse:Password",ns)
        nonce=root.find(".//wsse:Nonce",ns)
        created=root.find(".//wsu:Created",ns).text
        self.assertEqual(root.find(".//wsse:Username",ns).text,"u<&")
        self.assertEqual(pw.get("Type"),"http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest")
        self.assertEqual(nonce.get("EncodingType"),"http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary")
        digest=hashlib.sha1(base64.b64decode(nonce.text)+created.encode()+b"a-secret").digest()
        self.assertEqual(base64.b64decode(pw.text),digest)

    def test_no_foreign_or_embedded_credential_soap_call(self):
        with patch.object(net,"HTTPConnection") as conn:
            for url in ("http://192.168.0.4/onvif","http://u:p@192.168.0.3/onvif",
                        "http://example.org/onvif"):
                self.assertRaises(net.NetworkCameraError,net._soap_request,url,"<x/>","u","p",1,"192.168.0.3")
            conn.assert_not_called()

    def test_rtsp_requires_bounded_backend_and_releases(self):
        fake=Mock(CAP_FFMPEG=7,CAP_PROP_OPEN_TIMEOUT_MSEC=8,CAP_PROP_READ_TIMEOUT_MSEC=9,
                  CAP_PROP_BUFFERSIZE=10)
        handle=Mock();handle.isOpened.return_value=True
        image=np.zeros((2,2,3),dtype=np.uint8)
        handle.read.side_effect=lambda:(time.sleep(.02) or True,image)
        fake.VideoCapture.return_value=handle
        with patch.object(net,"cv2",fake):
            cam=net.open_rtsp_camera("rtsp://u:p@192.168.0.3/live",timeout=1)
            try:
                self.assertTrue(cam.read()[0])
                self.assertNotIn("u:p",cam.network_summary)
                self.assertEqual(fake.VideoCapture.call_args.args[1],7)
                self.assertEqual(fake.VideoCapture.call_args.args[2],[8,5000,9,3000])
            finally:cam.release()
        self.assertFalse(cam.read()[0])
        handle.release.assert_called_once()

if __name__=="__main__":
    unittest.main()
