import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from JoPower.telemetry_record import PowerSourceDescriptor


class LocalReaderTest(unittest.TestCase):
    def setUp(self):
        self.paths = []
        self.info = {"id":"example-meter", "gen":2}
        self.responses = {
            "/rpc/Shelly.GetDeviceInfo": self.info,
            "/rpc/Switch.GetStatus?id=0": {"id":0, "apower":0, "aenergy":{"total":23}},
            "/rpc/EM.GetStatus?id=0": {"id":0, "total_act_power":-80},
            "/rpc/EMData.GetStatus?id=0": {"id":0, "total_act":23, "total_act_ret":12},
        }
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                owner.paths.append(self.path)
                item = owner.responses.get(self.path, (404,b""))
                if isinstance(item, tuple):
                    code, body = item
                else:
                    code, body = 200,json.dumps(item).encode()
                self.send_response(code)
                if code == 302:
                    self.send_header("Location","/rpc/Switch.Set?id=0&on=true")
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.server = ThreadingHTTPServer(("127.0.0.1",0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addr = f"127.0.0.1:{self.server.server_port}"
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)

    def source(self, backend="shelly_switch", device="example-meter"):
        return PowerSourceDescriptor("example","HOUSE_MAIN",backend,device,
                                     "switch:0" if backend=="shelly_switch" else "em:0")

    def read(self, source=None):
        try:
            from JoPower.shelly_local import read_meter
        except ModuleNotFoundError:
            self.fail("local reader not implemented")
        return read_meter(self.addr, source or self.source())

    def test_switch_zero_and_identity(self):
        record = self.read()
        self.assertEqual(0, record.metrics["active_power_w"])
        self.assertEqual(23, record.metrics["energy_import_wh"])
        self.assertFalse(record.extra["physical_sample_time_verified"])
        self.assertEqual(["/rpc/Shelly.GetDeviceInfo","/rpc/Switch.GetStatus?id=0",
                          "/rpc/Shelly.GetDeviceInfo"],self.paths)

    def test_em_signed_and_separate_counters(self):
        record = self.read(self.source("shelly_em"))
        self.assertEqual(-80,record.metrics["total_active_power_w"])
        self.assertEqual(23,record.metrics["energy_import_wh"])
        self.assertEqual(12,record.metrics["energy_export_wh"])
        self.assertIn("energy_observed_at_utc",record.extra)

    def test_wrong_device_does_not_read_meter(self):
        with self.assertRaises(ValueError):
            self.read(self.source(device="different-meter"))
        self.assertEqual(["/rpc/Shelly.GetDeviceInfo"],self.paths)

    def test_redirect_not_followed(self):
        self.responses["/rpc/Switch.GetStatus?id=0"]=(302,b"")
        with self.assertRaises(OSError):
            self.read()
        self.assertNotIn("/rpc/Switch.Set?id=0&on=true",self.paths)

    def test_invalid_result(self):
        for invalid in [b'{"id":0,"id":1}', b'{"id":0,"apower":NaN}', b'[]', b' '*(65536+1)]:
            self.responses["/rpc/Switch.GetStatus?id=0"]=(200,invalid)
            with self.assertRaises(ValueError):
                self.read()

    def test_public_and_url_targets_are_rejected(self):
        from JoPower.shelly_local import read_meter
        for address in ("example.org", "8.8.8.8", "169.254.169.254", "http://127.0.0.1", "127.0.0.1/path", "127.0.0.1@8.8.8.8"):
            with self.assertRaises(ValueError):
                read_meter(address,self.source())

    def test_unknown_channel_and_writable_source(self):
        from JoPower.shelly_local import read_meter
        for source in [PowerSourceDescriptor("x","HOUSE_MAIN","other","example-meter","em:0"),
                       PowerSourceDescriptor("x","HOUSE_MAIN","shelly_em","example-meter","em:0",False),
                       PowerSourceDescriptor("x","HOUSE_MAIN","shelly_switch","example-meter","switch:01")]:
            with self.assertRaises(ValueError):
                read_meter(self.addr,source)
        self.assertEqual([],self.paths)

    def test_auth_failure_does_not_retry(self):
        self.responses["/rpc/Switch.GetStatus?id=0"]=(401,b"")
        with self.assertRaises(OSError):
            self.read()
        self.assertEqual(["/rpc/Shelly.GetDeviceInfo","/rpc/Switch.GetStatus?id=0"],self.paths)

    def test_component_mismatch_is_rejected(self):
        self.responses["/rpc/EMData.GetStatus?id=0"]={"id":1,"total_act":55}
        with self.assertRaises(ValueError):
            self.read(self.source("shelly_em"))

    def test_identity_change_discards_capture(self):
        # The second identity lookup must also match.
        original = self.responses
        class ChangingResponses(dict):
            def get(self,key,default=None):
                if key == "/rpc/Shelly.GetDeviceInfo" and owner.paths.count(key)>1:
                    return {"id":"different-meter","gen":2}
                return super().get(key,default)
        owner = self
        self.responses = ChangingResponses(original)
        with self.assertRaises(ValueError):
            self.read()
        self.assertEqual(2,self.paths.count("/rpc/Shelly.GetDeviceInfo"))
