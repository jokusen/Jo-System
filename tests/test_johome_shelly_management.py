# SPDX-License-Identifier: EUPL-1.2
"""Synthetic device-management inventory through the real local GET transport."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch
from JoHome.web import server


class ManagementTests(unittest.TestCase):
    def setUp(self):
        self.paths=[]
        self.info={"id":"fictional-device", "gen":3,"model":"EXAMPLE","ver":"1.0.0","auth_en":False,"mac":"PRIVATE-MAC"}
        self.methods={"methods":["Shelly.GetStatus","Shelly.GetConfig","Shelly.Update","Shelly.CheckForUpdate","Cloud.SetConfig","Wifi.SetConfig","Eth.SetConfig","Sys.SetConfig","Switch.Set","Switch.SetConfig","Sys.CreateBackup","Schedule.List","BTHome.AddDevice","HTTP.POST"]}
        self.status={"cloud":{"connected":True},"sys":{"available_updates":{"stable":{"version":"1.1.0","url":"PRIVATE-URL"},"beta":{"version":"2.0.0"}}},"switch:0":{"id":0,"output":False},"em:0":{"id":0},"wifi":{"ssid":"PRIVATE-WIFI"},"eth":{},"bthome":{},"unknown:0":{"secret":"PRIVATE-RAW"}}
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                owner.paths.append(self.path)
                r={"/rpc/Shelly.GetDeviceInfo":owner.info,"/rpc/Shelly.ListMethods":owner.methods,"/rpc/Shelly.GetStatus":owner.status}.get(self.path,(404,b""))
                if callable(r): r=r()
                if isinstance(r,tuple): code,body=r
                else: code,body=200,json.dumps(r).encode()
                self.send_response(code)
                if code==302: self.send_header("Location","/rpc/Switch.Set?id=0&on=true")
                self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        self.device=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=self.device.serve_forever,daemon=True);thread.start()
        self.addCleanup(self.device.server_close);self.addCleanup(thread.join,2);self.addCleanup(self.device.shutdown)
        self.address=f"127.0.0.1:{self.device.server_port}"
        self.config={"version":1,"devices":[{"label":"Example load","address":self.address,"device_id":"fictional-device","role":"general"}]}

    def snapshot(self):
        from JoHome.shelly_management import capture
        return capture(self.config)

    def test_inventory_read_only_adaptive_and_no_raw_identifiers(self):
        report=self.snapshot(); row=report["devices"][0]
        self.assertEqual(report["state"],"ok")
        self.assertEqual(row["model"],"EXAMPLE");self.assertEqual(row["generation"],3)
        self.assertEqual(row["firmware"],"1.0.0");self.assertEqual(row["stable_update_version"],"1.1.0")
        self.assertIs(row["cloud_connected"],True);self.assertEqual(row["switch_channels"],[{"id":0,"output":False}])
        self.assertTrue(row["capabilities"]["firmware_update"]);self.assertTrue(row["capabilities"]["switch"])
        self.assertTrue(row["capabilities"]["cloud_config"]);self.assertTrue(row["capabilities"]["backup"])
        self.assertTrue(row["capabilities"]["wifi_config"]);self.assertTrue(row["capabilities"]["ethernet_config"]);self.assertTrue(row["capabilities"]["system_config"])
        self.assertTrue(row["capabilities"]["bthome_enrollment"]);self.assertFalse(row["capabilities"]["restore"])
        self.assertFalse(row["control_enabled"]);self.assertFalse(row["device_authenticated"])
        for secret in (self.address,"fictional-device","PRIVATE-MAC","PRIVATE-URL","PRIVATE-WIFI","PRIVATE-RAW","HTTP.POST","2.0.0"):
            self.assertNotIn(secret,json.dumps(report))
        self.assertEqual(self.paths,["/rpc/Shelly.GetDeviceInfo","/rpc/Shelly.ListMethods","/rpc/Shelly.GetStatus","/rpc/Shelly.GetDeviceInfo"])

    def test_critical_role_never_implies_switch_permission(self):
        self.config["devices"][0]["role"]="ev_charging"
        row=self.snapshot()["devices"][0]
        self.assertTrue(row["capabilities"]["switch"]);self.assertTrue(row["critical_role"]);self.assertFalse(row["control_enabled"])
        self.assertFalse(row["normal_switch_candidate"])

    def test_identity_change_discards_every_capability(self):
        original=self.info.copy()
        self.info=lambda: original if self.paths.count("/rpc/Shelly.GetDeviceInfo")==1 else dict(original,id="wrong-device")
        row=self.snapshot()["devices"][0]
        self.assertEqual(row["state"],"identity_mismatch");self.assertEqual(row["capabilities"],{});self.assertIsNone(row["firmware"])

    def test_invalid_configuration_prevents_all_io(self):
        for address in ("8.8.8.8","http://127.0.0.1","127.0.0.1/path","169.254.169.254"):
            self.config["devices"][0]["address"]=address
            with self.assertRaises(ValueError): self.snapshot()
        self.config["devices"][0]["address"]=self.address
        self.config["devices"].append(dict(self.config["devices"][0],label="duplicate"))
        with self.assertRaises(ValueError): self.snapshot()
        self.assertEqual(self.paths,[])

    def test_redirect_never_follows_and_offline_row_is_not_success(self):
        self.status=(302,b"")
        row=self.snapshot()["devices"][0]
        self.assertEqual(row["state"],"unavailable");self.assertEqual(row["capabilities"],{});self.assertNotIn("/rpc/Switch.Set?id=0&on=true",self.paths)

    def test_malformed_methods_does_not_invent_capabilities(self):
        self.methods={"methods":"Shelly.Update"}
        row=self.snapshot()["devices"][0]
        self.assertEqual(row["state"],"invalid_response");self.assertEqual(row["capabilities"],{})

    def test_explicit_shelly_sensor_route_uses_local_only_source(self):
        expected={"source":"shelly_local_ble_relay","readings":[],"state":"ok"}
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"relay.json";path.write_bytes(b'{}');path.chmod(0o600)
            with patch.object(server,"RELAY_CONFIG",path),patch.object(server.CLIMATE_SOURCE,"snapshot",return_value=expected) as local,patch.object(server,"joenergy_get",side_effect=AssertionError("no cloud/energy call")):
                self.assertEqual(server.snapshot("/api/shelly-sensors"),expected)
                local.assert_called_once_with(b'{}')

    def test_authenticated_api_no_query_post_or_unauthorized_device_call(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"devices.json";path.write_text(json.dumps(self.config));path.chmod(0o600)
            app=server.AppServer(("127.0.0.1",0),server.Handler,{})
            t=threading.Thread(target=app.serve_forever,daemon=True);t.start()
            self.addCleanup(app.server_close);self.addCleanup(t.join,2); self.addCleanup(app.shutdown)
            import time
            app.sessions["test-token"]=time.monotonic()+60
            base=f"http://127.0.0.1:{app.server_port}"
            def req(path,auth=True,method="GET"):
                return urllib.request.urlopen(urllib.request.Request(base+path,method=method,headers={"Cookie":"johome_session=test-token"} if auth else {}))
            with patch.object(server,"SHELLY_DEVICE_CONFIG",path,create=True):
                for path_,auth,method,code in (("/api/shelly-devices",False,"GET",401),("/api/shelly-sensors",False,"GET",401),("/api/shelly-sensors?source=cloud",True,"GET",400),("/api/shelly-devices?address=8.8.8.8",True,"GET",400),("/api/shelly-devices",True,"POST",405),("/api/shelly-devices",True,"HEAD",405)):
                    with self.assertRaises(urllib.error.HTTPError) as err: req(path_,auth,method)
                    self.assertEqual(err.exception.code,code);err.exception.close()
                self.assertEqual(self.paths,[])
                with req("/api/shelly-devices") as resp:
                    self.assertEqual(json.load(resp)["state"],"ok");self.assertEqual(resp.headers["Cache-Control"],"no-store")
