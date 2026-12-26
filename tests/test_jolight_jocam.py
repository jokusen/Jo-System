import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from JoLight.jocam_endpoints import EndpointRegistry
from JoLight.jocam_protocol import _parse_event, _decode_jpeg, JoCamProtocolError


class EndpointTests(unittest.TestCase):
    def test_roundtrip_normalized_and_immutable(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"endpoints.json"
            registry = EndpointRegistry(p)
            self.assertEqual(dict(registry.load().endpoints),{})
            registry.set_endpoint("cam-b","HTTPS://Camera.Example:443/base/")
            registry.set_endpoint("cam-a","http://other.example:80")
            self.assertEqual(dict(registry.load().endpoints),
                             {"cam-a":"http://other.example","cam-b":"https://camera.example/base"})
            registry.set_endpoint("cam-a",None)
            self.assertEqual(set(registry.load().endpoints),{"cam-b"})
            if os.name=="posix":
                self.assertEqual(p.stat().st_mode & 0o777,0o600)

    def test_invalid_urls_leave_registry_intact(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"endpoints.json"; reg = EndpointRegistry(p)
            reg.set_endpoint("good","http://camera.example")
            before = p.read_bytes()
            for url in ("http://user:marker@camera.example", "http://camera.example?",
                        "http://camera.example#", "http://camera.example:0",
                        "http://camera.example/a/../b", "http://cam era.example",
                        "http://camera.example/abc%2fdef", "http://camera.example/abc\\def",
                        "http://camera.example\n", "http://[::1]junk",
                        "http://127.0.0.0x1"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    reg.set_endpoint("bad",url)
                self.assertEqual(p.read_bytes(),before)

    def test_duplicate_keys_and_ids_not_silently_overwritten(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"endpoints.json"; reg=EndpointRegistry(p)
            p.write_text('{"schema":"jocam-endpoints-v1","endpoints":{"cam":{"network_url":"http://a.example"},"cam":{"network_url":"http://b.example"}}}')
            self.assertTrue(reg.load().errors)
            p.write_text(json.dumps({"schema":"jocam-endpoints-v1","endpoints":{
                " cam":{"network_url":"http://a.example"},"cam":{"network_url":"http://b.example"}}}))
            self.assertTrue(reg.load().errors)
            p.write_text(json.dumps({"schema":"jocam-endpoints-v1","endpoints":{
                "cam":{"network_url":"http://a.example","role":"private"}}}))
            before=p.read_bytes()
            with self.assertRaises(ValueError):
                reg.set_endpoint("other","http://b.example")
            self.assertEqual(before,p.read_bytes())

    def test_registry_cli_only_counts(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"endpoints.json"
            EndpointRegistry(p).set_endpoint("demo-id","http://private.example")
            before=p.read_bytes()
            r=subprocess.run([sys.executable,"-B","-m","JoLight.jocam_endpoints",str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            report=json.loads(r.stdout)
            self.assertEqual(report["valid_entries"],1)
            self.assertFalse(report["network_checked"])
            self.assertNotIn("private.example",r.stdout)
            self.assertNotIn("demo-id",r.stdout)
            self.assertEqual(p.read_bytes(),before)

    def test_existing_unrelated_temp_file_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"endpoints.json"
            old_temp=p.with_suffix(".json.tmp")
            old_temp.write_text("unrelated")
            EndpointRegistry(p).set_endpoint("cam","http://camera.example")
            self.assertEqual(old_temp.read_text(),"unrelated")

    def test_oversized_registry_and_link_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"endpoints.json"; reg=EndpointRegistry(p)
            p.write_bytes(b" "*262145)
            self.assertTrue(reg.load().errors)
            if os.name=="posix":
                target=Path(td)/"target.json"
                target.write_text('{"schema":"jocam-endpoints-v1","endpoints":{}}')
                p.unlink(); p.symlink_to(target)
                with self.assertRaises(ValueError):
                    reg.set_endpoint("cam","http://camera.example")
                self.assertTrue(p.is_symlink())


class ProtocolTests(unittest.TestCase):
    def valid(self):
        return {"type":1,"name":"SAMPLE","code":0,"data":{"image":base64.b64encode(b"\xff\xd8synthetic\xff\xd9\x00").decode()}}

    def test_original_event_and_jpeg_marker_padding(self):
        event=_parse_event(json.dumps(self.valid()),0)
        self.assertEqual(event.receive_monotonic_ns,0)
        self.assertEqual(event.name,"SAMPLE")
        self.assertEqual(_decode_jpeg(event.data["image"]),b"\xff\xd8synthetic\xff\xd9")

    def test_malformed_events_not_success(self):
        for bad in ({"code":False},{"type":1.5},{"code":"0"},{"type":-1},{"name":None}):
            with self.subTest(bad=bad), self.assertRaises(JoCamProtocolError):
                _parse_event(json.dumps({**self.valid(),**bad}),1)
        for raw in ('{"type":1,"name":"SAMPLE","code":1,"code":0,"data":{}}',
                    '{"type":1,"name":"SAMPLE","code":0,"data":{"v":NaN}}'):
            with self.assertRaises(JoCamProtocolError):
                _parse_event(raw,1)

    def test_marker_invalid_or_padding_too_long(self):
        for value in (b"\xff\xd8missing",b"\xff\xd8synthetic\xff\xd9X",
                      b"\xff\xd8synthetic\xff\xd9"+b"\x00"*257):
            with self.assertRaises(JoCamProtocolError):
                _decode_jpeg(base64.b64encode(value).decode())
        with self.assertRaises(JoCamProtocolError):
            _decode_jpeg("é")

    def test_cli_reports_marker_only_not_raw_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"capture.json"
            event=self.valid(); event["data"]["private"]="synthetic-private-marker"
            p.write_text(json.dumps(event))
            before=p.read_bytes()
            r=subprocess.run([sys.executable,"-B","-m","JoLight.jocam_protocol",str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            report=json.loads(r.stdout)
            self.assertTrue(report["jpeg_markers_valid"])
            self.assertFalse(report["image_decoded"])
            self.assertFalse(report["device_identity_verified"])
            self.assertNotIn("synthetic-private-marker",r.stdout)
            self.assertEqual(p.read_bytes(),before)
