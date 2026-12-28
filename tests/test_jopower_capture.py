import json
from pathlib import Path
import tempfile
import threading
import subprocess
import sys
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from JoPower.telemetry_record import validate_record
from JoPower.telemetry_summary import summarize_telemetry_file


class CaptureTest(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.dest=self.root/"capture"
        self.config=self.root/"config.json"
        self.paths=[]
        self.device="example-meter"
        self.status={"id":0,"apower":0,"aenergy":{"total":23}}
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                owner.paths.append(self.path)
                if self.path=="/rpc/Shelly.GetDeviceInfo":
                    result={"id":owner.device,"gen":2}
                else:
                    result=owner.status
                status,body=result if isinstance(result,tuple) else (200,json.dumps(result).encode())
                self.send_response(status)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)
        self.source=dict(source_id="first",domain="HOUSE_MAIN",backend="shelly_switch",
                         device_id="example-meter",channel_id="switch:0",
                         base_url=f"http://127.0.0.1:{self.server.server_port}")
        self.write_config([self.source])

    def write_config(self,sources,**extra):
        self.config.write_text(json.dumps(dict(format_version=1,sources=sources,**extra)))

    def capture(self,**kwargs):
        from JoPower.capture import capture
        return capture(self.config,self.dest,**kwargs)

    def test_actual_capture_and_provenance(self):
        r=self.capture()
        self.assertEqual(r["samples_written"],1)
        self.assertEqual(r["online_samples"],1)
        self.assertTrue(r["capture_complete"])
        manifest=json.loads((self.dest/"source-manifest.json").read_text())
        record=json.loads((self.dest/"source-0001.jsonl").read_text())
        validate_record(record)
        self.assertEqual(record["software_fingerprint"],manifest["software_fingerprint"])
        self.assertEqual(record["config_fingerprint"],manifest["config_fingerprint"])
        summary=summarize_telemetry_file(self.dest/"source-0001.jsonl")
        self.assertEqual(summary["active_power_w"]["mean"],0)
        self.assertEqual(self.paths,["/rpc/Shelly.GetDeviceInfo","/rpc/Switch.GetStatus?id=0","/rpc/Shelly.GetDeviceInfo"])
        self.assertNotIn(str(self.root),json.dumps(r))

    def test_failed_identity_is_recorded_as_gap(self):
        self.device="other"
        r=self.capture()
        row=json.loads((self.dest/"source-0001.jsonl").read_text())
        self.assertEqual(row["metrics"],{})
        self.assertFalse(row["online"])
        self.assertEqual(row["quality"],"unavailable")
        self.assertEqual(r["online_samples"],0)
        self.assertEqual(r["unavailable_samples"],1)
        self.assertEqual(self.paths,["/rpc/Shelly.GetDeviceInfo"])
        self.assertIsNone(summarize_telemetry_file(self.dest/"source-0001.jsonl")["active_power_w"])

    def test_invalid_second_source_prevents_any_network_or_write(self):
        self.write_config([self.source,dict(self.source,source_id="second",base_url="http://8.8.8.8")])
        with self.assertRaises(ValueError):
            self.capture()
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.paths,[])

    def test_duplicate_physical_meter_is_rejected(self):
        self.write_config([self.source,dict(self.source,source_id="duplicate",domain="EV_CHARGING")])
        with self.assertRaises(ValueError):
            self.capture()
        self.assertEqual(self.paths,[])
        self.assertFalse(self.dest.exists())

    def test_destination_existing_never_touched(self):
        self.dest.mkdir()
        (self.dest/"source-0001.jsonl").write_text("preserve")
        with self.assertRaises(FileExistsError):
            self.capture()
        self.assertEqual((self.dest/"source-0001.jsonl").read_text(),"preserve")
        self.assertEqual(self.paths,[])

    def test_disabled_source_not_called_and_finite_series(self):
        self.write_config([self.source,dict(self.source,source_id="disabled",
                          enabled=False,channel_id="switch:1")],interval_s=1)
        with patch("JoPower.capture.time.sleep") as pause:
            r=self.capture(samples=2)
        self.assertEqual(r["samples_written"],2)
        self.assertEqual(len(self.paths),6)
        self.assertEqual(pause.call_count,1)
        self.assertFalse((self.dest/"source-0002.jsonl").exists())
        self.assertEqual(summarize_telemetry_file(self.dest/"source-0001.jsonl")["samples"],2)

    def test_no_retry_or_error_record_after_storage_failure(self):
        with patch("JoPower.capture.PowerTelemetryRecorder.append",side_effect=OSError("disk")) as append:
            with self.assertRaises(OSError):
                self.capture()
        self.assertEqual(append.call_count,1)
        self.assertEqual(len(self.paths),3)
        self.assertFalse((self.dest/"capture-result.json").exists())

    def test_unknown_config_keys_and_bool_sample_count_rejected(self):
        self.write_config([dict(self.source,api_key="not permitted")])
        with self.assertRaises(ValueError):
            self.capture()
        self.write_config([self.source])
        with self.assertRaises(ValueError):
            self.capture(samples=True)
        self.assertEqual(self.paths,[])
        self.assertFalse(self.dest.exists())

    def test_missing_power_is_not_a_valid_zero(self):
        self.status={"id":0,"voltage":230}
        result=self.capture()
        self.assertEqual(result["online_samples"],1)
        self.assertEqual(result["power_samples"],0)
        self.assertFalse(result["all_power_samples_valid"])

    def test_cli_writes_series_with_explicit_quality(self):
        self.status={"id":0}
        cmd=[sys.executable,"-B","-m","JoPower.capture","--config",str(self.config),
             "--destination",str(self.dest)]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,1,result.stderr)
        row=json.loads(result.stdout)
        self.assertEqual(row["quality_counts"],{"no_metrics":1})
        self.assertTrue(row["capture_complete"])
        self.assertFalse(row["all_power_samples_valid"])
