from __future__ import annotations

import json
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from JoLight.lab_device_readiness import (
    CameraEvidence, ReadinessDenied, ReadOnlyShellyObserver, verify_camera_evidence,
)

def good_cameras():
    return (
        CameraEvidence("calcam", "cc1", 99.5, 1, True, True),
        CameraEvidence("kicam_left", "kl1", 99.3, 2, True, True),
        CameraEvidence("kicam_right", "kr1", 99.0, 5, True, True),
    )



class ReadOnlyReadinessTests(unittest.TestCase):
    def test_camera_ids_with_whitespace_are_rejected(self):
        base = good_cameras()
        for invalid in (
            replace(base[0], device_id=" cc1"),
            replace(base[1], device_id="kl1 "),
            replace(base[2], device_id="kl1 "),
        ):
            with self.subTest(invalid=invalid):
                samples = tuple(invalid if c.role == invalid.role else c for c in base)
                with self.assertRaises(ReadinessDenied):
                    verify_camera_evidence(samples, now_monotonic=100.0)

    def test_camera_evidence_rejects_nonreal_time_and_invalid_age(self):
        for now, age in ((float("nan"), 2), (100, 0), (100, 60)):
            with self.subTest(now=now, age=age):
                with self.assertRaises(ReadinessDenied):
                    verify_camera_evidence(
                        good_cameras(), now_monotonic=now, max_age_s=age,
                    )

    def test_camera_three_distinct_fresh_calibrated_frames(self):
        devices = verify_camera_evidence(
            good_cameras(), now_monotonic=100.0, max_age_s=2.0
        )
        self.assertEqual(set(devices), {"calcam", "kicam_left", "kicam_right"})
        self.assertEqual(devices["kicam_right"], "kr1")

    def test_missing_stale_wrong_identity_or_uncalibrated_camera_fails(self):
        base = good_cameras()
        bad_cases = (
            base[:2],
            (base[0], base[1], replace(base[2], frame_monotonic=90.0)),
            (base[0], base[1], replace(base[2], device_id="kl1")),
            (base[0], base[1], replace(base[2], calibrated=False)),
            (base[0], base[1], replace(base[2], connected="true")),
            (base[0], base[1], replace(base[2], capture_generation=0)),
            (base[0], base[1], replace(base[2], frame_monotonic=101.0)),
        )
        for bad in bad_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ReadinessDenied):
                    verify_camera_evidence(
                        bad, now_monotonic=100.0, max_age_s=2.0
                    )


    def test_real_loopback_rpc_only_get_identity_brackets_status(self):
        requests = []
        response = {"id": 0, "output": False, "apower": 0.0}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                requests.append(self.path)
                data = {"id": "test-shelly-plug", "gen": 3} if self.path.endswith("GetDeviceInfo") else response
                raw = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            address = f"127.0.0.1:{server.server_port}"
            observer = ReadOnlyShellyObserver(address, "test-shelly-plug")
            self.assertEqual(requests, [])
            report = observer.confirm_off()
            self.assertTrue(report.output_off)
            self.assertEqual(report.active_power_w, 0)
            self.assertFalse(report.physical_isolation_verified)
            self.assertEqual(requests, ["/rpc/Shelly.GetDeviceInfo", "/rpc/Switch.GetStatus?id=0", "/rpc/Shelly.GetDeviceInfo"])
            self.assertFalse(hasattr(observer, "set_power"))
            for status in ({"output": True, "apower": 0}, {"output": False, "apower": 8},
                           {"output": False, "apower": "0"}, {"output": False, "apower": 0, "errors": ["fault"]}):
                response.clear()
                response.update({"id": 0, **status})
                with self.assertRaises(ReadinessDenied):
                    observer.confirm_off()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_invalid_origin_rejected_before_connection(self):
        for host in ("example.invalid", "8.8.8.8", "192.168.1.100/rpc/Switch.Set"):
            with self.subTest(host=host), self.assertRaises(ReadinessDenied):
                ReadOnlyShellyObserver(host, "test-id")

    def test_timeout_retires_observer_and_never_retries(self):
        started = threading.Event()
        release = threading.Event()
        def blocked(*_):
            started.set()
            release.wait(1)
            return {"id": 0, "output": False, "apower": 0}
        try:
            with patch("JoPower.shelly_switch.HttpShellyRpcTransport.call", side_effect=blocked) as call:
                observer = ReadOnlyShellyObserver("127.0.0.1", "test-id", request_timeout_s=.05)
                start = time.monotonic()
                with self.assertRaises(ReadinessDenied):
                    observer.confirm_off()
                self.assertTrue(started.is_set())
                self.assertLess(time.monotonic()-start, .5)
                with self.assertRaises(ReadinessDenied):
                    observer.confirm_off()
                self.assertEqual(call.call_count, 1)
        finally:
            release.set()

if __name__ == "__main__":
    unittest.main()
