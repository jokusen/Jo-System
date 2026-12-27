import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoLight.onvif_metadata import (NetworkCameraError, parse_probe_response,
    parse_media_endpoint, parse_media_profiles, parse_stream_uri)

def soap(body):
    return ('''<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
      xmlns:a="http://www.w3.org/2005/08/addressing"
      xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
      xmlns:tds="http://www.onvif.org/ver10/device/wsdl"
      xmlns:trt="http://www.onvif.org/ver10/media/wsdl"
      xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>'''
      + body + '</s:Body></s:Envelope>').encode()

def probe(addr="http://camera.example.test/onvif/device_service"):
    return soap('<d:ProbeMatches><d:ProbeMatch><a:EndpointReference>'
      '<a:Address>urn:uuid:fictional</a:Address></a:EndpointReference>'
      '<d:Scopes>onvif://www.onvif.org/name/Fictional%20Camera</d:Scopes>'
      '<d:XAddrs>'+addr+'</d:XAddrs></d:ProbeMatch></d:ProbeMatches>')

def profiles(content):
    return soap('<trt:GetProfilesResponse>'+content+'</trt:GetProfilesResponse>')

def stream(uri):
    return soap('<trt:GetStreamUriResponse><trt:MediaUri><tt:Uri>'+uri+
                '</tt:Uri></trt:MediaUri></trt:GetStreamUriResponse>')

class OnvifTests(unittest.TestCase):
    def test_discovery_original_fields(self):
        item,=parse_probe_response(probe())
        self.assertEqual(item.host,"camera.example.test")
        self.assertEqual(item.friendly_name,"Fictional Camera")
        self.assertEqual(item.endpoint_reference,"urn:uuid:fictional")

    def test_standard_discovery_addressing(self):
        raw=probe().replace(b"http://www.w3.org/2005/08/addressing",
                            b"http://schemas.xmlsoap.org/ws/2004/08/addressing")
        item,=parse_probe_response(raw)
        self.assertEqual(item.endpoint_reference,"urn:uuid:fictional")

    def test_empty_profile_name_uses_token(self):
        item,=parse_media_profiles(profiles('<trt:Profiles token="main"><tt:Name/></trt:Profiles>'))
        self.assertEqual(item.name,"main")

    def test_explicit_empty_discovery(self):
        self.assertEqual(parse_probe_response(soap('<d:ProbeMatches/>')),[])

    def test_wrong_namespace_and_fault(self):
        for raw in (soap('<ProbeMatches><ProbeMatch><XAddrs>http://camera.example.test</XAddrs></ProbeMatch></ProbeMatches>'),
                    soap('<s:Fault><s:Reason>private</s:Reason></s:Fault>')):
            with self.assertRaises(NetworkCameraError):parse_probe_response(raw)

    def test_ambiguous_xaddr_and_bad_url(self):
        for raw in (probe("http://user:password@camera.example.test"),probe("http://camera.example.test:99999"),
          soap('<d:ProbeMatches><d:ProbeMatch><d:XAddrs>http://camera.example.test</d:XAddrs>'
               '<d:XAddrs>http://other.example.test</d:XAddrs></d:ProbeMatch></d:ProbeMatches>')):
            with self.assertRaises(NetworkCameraError):parse_probe_response(raw)

    def test_media_no_fallback_to_unrelated_service(self):
        raw=soap('<tds:GetCapabilitiesResponse><tds:Capabilities><tt:Events>'
                 '<tt:XAddr>http://camera.example.test/events</tt:XAddr></tt:Events>'
                 '</tds:Capabilities></tds:GetCapabilitiesResponse>')
        self.assertIsNone(parse_media_endpoint(raw))
        good=soap('<tds:GetCapabilitiesResponse><tds:Capabilities><tt:Media>'
                  '<tt:XAddr>http://camera.example.test/media</tt:XAddr></tt:Media>'
                  '</tds:Capabilities></tds:GetCapabilitiesResponse>')
        self.assertEqual(parse_media_endpoint(good),"http://camera.example.test/media")

    def test_profiles_only_direct_name(self):
        raw=profiles('<trt:Profiles token="sub"><tt:VideoSourceConfiguration>'
                     '<tt:Name>Nested name</tt:Name></tt:VideoSourceConfiguration></trt:Profiles>'
                     '<trt:Profiles token="main"><tt:Name>Main</tt:Name></trt:Profiles>')
        items=parse_media_profiles(raw)
        self.assertEqual([(i.token,i.name) for i in items],[("sub","sub"),("main","Main")])

    def test_duplicate_profile(self):
        raw=profiles('<trt:Profiles token="a"/><trt:Profiles token="a"/>')
        with self.assertRaises(NetworkCameraError):parse_media_profiles(raw)

    def test_stream_uri(self):
        self.assertEqual(parse_stream_uri(stream("rtsp://[2001:db8::1]:554/live")),
                         "rtsp://[2001:db8::1]:554/live")
        for uri in ("http://camera.example.test/live","rtsp://camera.example.test:99999",
                    "rtsp://user:secret@camera.example.test/live"):
            with self.assertRaises(NetworkCameraError):parse_stream_uri(stream(uri))

    def test_xml_entities_and_oversize(self):
        for raw in (b'<!DOCTYPE x [<!ENTITY z "secret">]><x>&z;</x>',b' '*300000):
            with self.assertRaises(NetworkCameraError):parse_probe_response(raw)

    def test_cli_no_raw_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"probe.xml";p.write_bytes(probe())
            r=subprocess.run([sys.executable,"-B","-m","JoLight.onvif_metadata","discovery",str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)["records"],1)
            self.assertNotIn("camera.example.test",r.stdout)
            self.assertNotIn("Fictional",r.stdout)
            p.write_bytes(soap('<s:Fault><s:Reason>private</s:Reason></s:Fault>'))
            r=subprocess.run([sys.executable,"-B","-m","JoLight.onvif_metadata","discovery",str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertNotIn("private",r.stderr)
