from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import threading
import unittest

from JoPower.telemetry_record import PowerSourceDescriptor
from JoPower.telemetry_summary import summarize_telemetry_file

class ThermondoLocalTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.point={"v":2,"t":datetime.now(timezone.utc).isoformat(),"cW":0,"pW":42,
                    "iWh":2,"eWh":0}
        self.devices=[{"_id":"example-meter","signal":"connected"}]
        self.reply=None
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                owner.calls.append((self.path,self.headers.get("X-API-Key")))
                payload = owner.devices if self.path=="/v2/devices" else owner.point
                if self.path=="/rpc/Shelly.GetDeviceInfo":
                    payload={"id":"example-shelly","gen":2}
                if self.path=="/rpc/Switch.GetStatus?id=0":
                    payload={"id":0,"apower":25}
                status,body,headers=owner.reply or (200,json.dumps(payload).encode(),{})
                self.send_response(status)
                for k,v in headers.items(): self.send_header(k,v)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=self.server.serve_forever)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.address=f"127.0.0.1:{self.server.server_port}"
        self.source=PowerSourceDescriptor("example-hems","HEMS","thermondo_local",
                                          "example-manager","site",True)

    def client(self,**kwargs):
        from JoPower.thermondo_local import ThermondoSmartLocalSource
        return ThermondoSmartLocalSource("http://"+self.address,source=self.source,**kwargs)

    def test_explicit_header_and_get_only_paths(self):
        c=self.client(api_key="synthetic-key")
        self.assertEqual(self.calls,[])
        sample=c.read()
        self.assertEqual(sample.metrics["consumption_w"],0)
        self.assertEqual(sample.metrics["production_w"],42)
        self.assertEqual(sample.metrics["grid_import_interval_wh"],2)
        self.assertFalse(sample.extra["capture_only"])
        self.assertFalse(sample.extra["device_identity_verified"])
        self.assertFalse(sample.extra["device_authenticated"])
        self.assertEqual(c.read_devices(),self.devices)
        self.assertEqual(self.calls,[("/v2/point","synthetic-key"),("/v2/devices","synthetic-key")])
        self.assertNotIn("synthetic-key",json.dumps(sample.to_dict()))

    def test_redirect_not_followed_and_no_retry(self):
        self.reply=(302,b"",{"Location":"http://"+self.address+"/other"})
        with self.assertRaises((OSError,ValueError)):
            self.client(api_key="synthetic-key").read()
        self.assertEqual(self.calls,[("/v2/point","synthetic-key")])

    def test_reject_unsafe_origin_wrong_role_or_bad_key_before_io(self):
        from JoPower.thermondo_local import ThermondoSmartLocalSource
        for url in ("http://8.8.8.8","http://example.test","http://user@"+self.address,
                    "http://"+self.address+"/path","http://"+self.address+"?key=x"):
            with self.subTest(url=url),self.assertRaises(ValueError):
                ThermondoSmartLocalSource(url,source=self.source)
        with self.assertRaises(ValueError):
            ThermondoSmartLocalSource("http://"+self.address,source=PowerSourceDescriptor(
                "example","HOUSE_MAIN","thermondo_local","example","site"))
        with self.assertRaises(ValueError):
            self.client(api_key="bad\r\nheader")
        self.assertEqual(self.calls,[])

    def test_invalid_or_missing_provider_time_never_fabricated(self):
        self.point.pop("t")
        with self.assertRaises(ValueError):
            self.client().read()
        self.point["t"]="2999-01-01T00:00:00Z"
        with self.assertRaises(ValueError):
            self.client().read()

    def test_stale_live_point_retains_value_but_not_valid_capture(self):
        self.point["t"]="2020-01-01T00:00:00Z"
        row=self.client().read()
        self.assertEqual(row.metrics["consumption_w"],0)
        self.assertEqual(row.quality,"stale_provider_timestamp")
        from JoPower.capture import capture
        from JoPower.daily_summary import summarize_capture
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            cfg=root/"config.json"
            cfg.write_text(json.dumps({"format_version":1,"sources":[
                {**self.source.to_dict(),"base_url":"http://"+self.address}]}))
            destination=root/"capture"
            receipt=capture(cfg,destination)
            self.assertEqual(receipt["power_samples"],0)
            self.assertFalse(receipt["all_power_samples_valid"])
            report=summarize_capture(destination,datetime.now(timezone.utc).date().isoformat())
            self.assertTrue(report["capture_receipt_consistent"])
            self.assertIsNone(report["sources"][0]["summary"]["hems"]["consumption_w"])

    def test_response_bounds_and_duplicate_key(self):
        for body in (b'{"v":2,"v":2}',b"x"*(256*1024+1),b'{"v":NaN}'):
            with self.subTest(size=len(body)):
                self.reply=(200,body,{})
                with self.assertRaises((OSError,ValueError)):
                    self.client().read()

    def test_mixed_capture_receipt_and_separate_hems_summary(self):
        from JoPower.capture import capture
        from JoPower.daily_summary import summarize_capture
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            cfg=root/"config.json"
            cfg.write_text(json.dumps({"format_version":1,"sources":[
                {**self.source.to_dict(),"base_url":"http://"+self.address},
                {"source_id":"meter","domain":"HOUSE_MAIN","backend":"shelly_switch",
                 "device_id":"example-shelly","channel_id":"switch:0","base_url":"http://"+self.address}
            ]}))
            dest=root/"capture"
            receipt=capture(cfg,dest,thermondo_key_source="example-hems",thermondo_api_key="synthetic-key")
            self.assertTrue(receipt["all_power_samples_valid"])
            self.assertEqual(receipt["power_samples"],2)
            result=summarize_capture(dest,datetime.now(timezone.utc).date().isoformat())
            self.assertTrue(result["capture_receipt_consistent"])
            h=result["sources"][0]["summary"]
            self.assertIsNone(h["active_power_w"])
            self.assertEqual(h["hems"]["consumption_w"]["mean"],0)
            self.assertEqual(h["hems"]["production_w"]["mean"],42)
            self.assertIsNone(h["energy_import_delta_wh"])
            self.assertEqual(result["sources"][1]["summary"]["active_power_w"]["mean"],25)
            for p in dest.iterdir():
                self.assertNotIn("synthetic-key",p.read_text())
            self.assertEqual(self.calls,[("/v2/point","synthetic-key"),
                    ("/rpc/Shelly.GetDeviceInfo",None),("/rpc/Switch.GetStatus?id=0",None),
                    ("/rpc/Shelly.GetDeviceInfo",None)])

    def test_cli_key_requires_explicit_opt_in(self):
        env={**os.environ,"JOPOWER_THERMONDO_API_KEY":"synthetic-key"}
        argv=[sys.executable,"-B","-m","JoPower.thermondo_local","--base-url",
              "http://"+self.address,"--source-id","example-hems","--device-id","example-manager"]
        for option in ([],["--api-key-env"]):
            result=subprocess.run(argv+option,env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["metrics"]["consumption_w"],0)
            self.assertNotIn("synthetic-key",result.stdout+result.stderr)
        self.assertEqual(self.calls,[("/v2/point",None),("/v2/point","synthetic-key")])

    def test_offline_hems_summary_rejects_mismatched_role(self):
        from JoPower.telemetry_record import PowerTelemetryRecord, PowerTelemetryRecorder
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"test.jsonl"
            wrong=PowerSourceDescriptor("wrong","HOUSE_MAIN","thermondo_local","example","site")
            with PowerTelemetryRecorder(p) as recorder:
                recorder.append(PowerTelemetryRecord(wrong,"2020-01-01T04:00:00Z",1,
                    {"consumption_w":50},True,"raw"))
            with self.assertRaises(ValueError):
                summarize_telemetry_file(p)

    def test_key_binding_must_match_enabled_hems_source(self):
        from JoPower.capture import capture
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            cfg=root/"config.json"
            cfg.write_text(json.dumps({"format_version":1,"sources":[
                {**self.source.to_dict(),"base_url":"http://"+self.address}]}))
            for source,key in (("other","synthetic-key"),("example-hems",None),(None,"synthetic-key")):
                with self.assertRaises(ValueError):
                    capture(cfg,root/"capture",thermondo_key_source=source,thermondo_api_key=key)
            self.assertFalse((root/"capture").exists())
            self.assertEqual(self.calls,[])

if __name__=="__main__":
    unittest.main()
