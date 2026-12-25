"""Loopback HTTP tests of the existing passive relay capture path."""
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_johome_shelly_inventory import A, B, SENSORS, encoded, page


class RelayCaptureTests(unittest.TestCase):
    def setUp(self):
        self.paths = []
        self.endpoints = []
        self.reply = []
        for i in range(2):
            self.make_server()
        self.config = {"version":1,"gateways":self.endpoints[:],"sensors":SENSORS}

    def make_server(self):
        idx = len(self.reply)
        self.reply.append(lambda: (200,json.dumps(page(
            (A if idx==0 else B,int(time.time())-3,encoded()),
            ts=int(time.time()))).encode()))
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                owner.paths.append((idx,self.path))
                code,body = owner.reply[idx]()
                self.send_response(code)
                if code == 302:
                    self.send_header("Location","/rpc/BLE.CloudRelay.SetConfig")
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.endpoints.append(f"127.0.0.1:{server.server_port}")

    def capture(self, config=None):
        try:
            from JoHome.shelly_relay import capture
        except ModuleNotFoundError:
            self.fail("local relay reader not implemented")
        return capture(self.config if config is None else config)

    def test_existing_gateway_data_merged_without_ids(self):
        result = self.capture()
        self.assertEqual(result["gateway_count"],2)
        self.assertEqual(result["gateways_valid"],2)
        self.assertEqual(result["state"],"ok")
        self.assertEqual([x["temperature_c"] for x in result["devices"]],[22.4,22.4])
        self.assertFalse(result["physical_sample_time_verified"])
        self.assertEqual(result["gateway_results"],["valid","valid"])
        self.assertEqual(self.paths,[(0,"/rpc/BLE.CloudRelay.ListInfos"),(1,"/rpc/BLE.CloudRelay.ListInfos")])
        for private in [A,B,*self.endpoints]:
            self.assertNotIn(private,json.dumps(result))

    def test_failed_gateway_distinct_from_missing_sensor(self):
        self.reply[0]=lambda:(503,b"")
        result=self.capture()
        self.assertEqual(result["state"],"partial")
        self.assertEqual(result["gateway_results"],["transport_unavailable","valid"])
        self.assertEqual(result["devices"][0]["status"],"not_seen")
        self.assertIsNone(result["devices"][0]["temperature_c"])
        self.assertEqual(result["devices"][1]["temperature_c"],22.4)

    def test_redirect_is_never_followed(self):
        self.reply[0]=lambda:(302,b"")
        self.reply[1]=lambda:(401,b"")
        result=self.capture()
        self.assertEqual(result["state"],"gateways_unavailable")
        self.assertEqual(len(self.paths),2)
        self.assertTrue(all(path=="/rpc/BLE.CloudRelay.ListInfos" for _,path in self.paths))

    def test_invalid_page_and_duplicate_keys_are_not_empty_valid_pages(self):
        self.reply[0]=lambda:(200,b'{"count":0,"count":1}')
        self.reply[1]=lambda:(200,json.dumps(page(ts=int(time.time())-500)).encode())
        result=self.capture()
        self.assertEqual(result["gateway_results"],["invalid_response","invalid_page"])
        self.assertEqual(result["gateways_valid"],0)

    def test_oversized_response_rejected(self):
        self.reply[0]=lambda:(200,b" "*64001)
        result=self.capture()
        self.assertEqual(result["gateway_results"][0],"invalid_response")

    def test_invalid_config_fails_before_network(self):
        for config in ({**self.config,"version":True},
                       {**self.config,"gateways":[self.endpoints[0],"8.8.8.8"]},
                       {**self.config,"gateways":[self.endpoints[0],self.endpoints[0]]},
                       {**self.config,"sensors":[SENSORS[0],SENSORS[0]]},
                       {**self.config,"gateways":[self.endpoints[0],"example.invalid"]}):
            with self.assertRaises(ValueError):
                self.capture(config)
        self.assertEqual(self.paths,[])

    def test_partial_relay_page_is_not_valid(self):
        def partial():
            data=page(ts=int(time.time()))
            data["total"]=5
            return 200,json.dumps(data).encode()
        self.reply[0]=partial
        result=self.capture()
        self.assertEqual(result["gateway_results"][0],"invalid_page")
        self.assertEqual(result["state"],"partial")

    def test_cli_actual_entrypoint(self):
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            config=Path(tmp)/"config.json"
            config.write_text(json.dumps(self.config))
            result=subprocess.run([sys.executable,"-B","-m","JoHome.shelly_relay",str(config)],
                                  capture_output=True,text=True,check=True)
            data=json.loads(result.stdout)
            self.assertEqual(data["gateways_valid"],2)
            self.assertEqual(data["devices"][1]["temperature_c"],22.4)

    def test_stale_data_not_promoted_by_new_poll(self):
        self.reply[0]=lambda:(200,json.dumps(page(
            (A,int(time.time())-900,encoded()),ts=int(time.time()))).encode())
        result=self.capture()
        self.assertEqual(result["devices"][0]["status"],"stale")
        self.assertIsNone(result["devices"][0]["temperature_c"])
        self.assertEqual(result["gateways_valid"],2)
