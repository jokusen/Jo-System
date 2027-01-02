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
        self.methods={"methods":["Shelly.GetStatus","Shelly.GetConfig","Shelly.Update","Shelly.CheckForUpdate","Cloud.SetConfig","Cloud.GetConfig","Switch.GetConfig","Wifi.SetConfig","Eth.SetConfig","Sys.SetConfig","Switch.Set","Switch.SetConfig","Sys.CreateBackup","Schedule.List","BTHome.AddDevice","HTTP.POST"]}
        self.status={"cloud":{"connected":True},"sys":{"available_updates":{"stable":{"version":"1.1.0","url":"PRIVATE-URL"},"beta":{"version":"2.0.0"}}},"switch:0":{"id":0,"output":False},"em:0":{"id":0},"wifi":{"ssid":"PRIVATE-WIFI","sta_ip":"PRIVATE-IP","status":"got ip","rssi":-71},"eth":{"ip":"192.168.10.2"},"bthome":{},"unknown:0":{"secret":"PRIVATE-RAW"}}
        self.cloud_config={"enable":True,"server":"PRIVATE-SERVER"}
        self.switch_config={"id":0,"initial_state":"match_input","auto_on":False,"auto_on_delay":60.0,"auto_off":True,"auto_off_delay":120,"in_mode":None,"name":"PRIVATE-NAME"}
        self.schedules={"jobs":[{"id":1,"enable":True,"timespec":"0 0 22 * * FRI","calls":[{"method":"HTTP.POST","params":{"url":"PRIVATE-URL","body":"PRIVATE-SECRET"}}]}]}
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                owner.paths.append(self.path)
                r={"/rpc/Shelly.GetDeviceInfo":owner.info,"/rpc/Shelly.ListMethods":owner.methods,"/rpc/Shelly.GetStatus":owner.status,"/rpc/Cloud.GetConfig":owner.cloud_config,"/rpc/Switch.GetConfig?id=0":owner.switch_config,"/rpc/Schedule.List":owner.schedules}.get(self.path,(404,b""))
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
        self.assertEqual(row["registry_slot"],1)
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

    def test_selected_settings_are_local_sanitized_and_no_write(self):
        from JoHome.shelly_management import capture_settings
        result=capture_settings(self.config,1,"Example load")
        self.assertEqual(result["state"],"ok");self.assertFalse(result["control_enabled"])
        self.assertEqual(result["cloud"],{"state":"ok","enabled":True,"connected":True})
        self.assertEqual(result["network"],{"wifi_status":"got ip","wifi_rssi_dbm":-71,"ethernet_address_present":True})
        self.assertEqual(result["switches"],{"state":"ok","channels":[{"id":0,"initial_state":"match_input","auto_on":False,"auto_on_delay_s":60.0,"auto_off":True,"auto_off_delay_s":120,"input_mode":None}]})
        self.assertEqual(result["schedules"],{"state":"ok","jobs":[{"id":1,"enabled":True,"timespec":"0 0 22 * * FRI","call_count":1,"actions":["other"]}]})
        for secret in (self.address,"fictional-device","PRIVATE-WIFI","PRIVATE-IP","192.168.10.2","PRIVATE-SERVER","PRIVATE-NAME","PRIVATE-URL","PRIVATE-SECRET","HTTP.POST"):
            self.assertNotIn(secret,json.dumps(result))
        self.assertEqual(self.paths,["/rpc/Shelly.GetDeviceInfo","/rpc/Shelly.ListMethods","/rpc/Shelly.GetStatus","/rpc/Cloud.GetConfig","/rpc/Switch.GetConfig?id=0","/rpc/Schedule.List","/rpc/Shelly.GetDeviceInfo"])

    def test_schedule_firmware_action_classifies_only_known_stage_without_urls(self):
        from JoHome.shelly_management import capture_settings
        self.schedules={"jobs":[{"id":1,"enable":True,"timespec":"0 0 0 * * SUN,MON,TUE,WED,THU,FRI,SAT","calls":[{"method":"Shelly.Update","params":{"stage":"stable"}},{"method":"Shelly.Update","params":{"stage":"beta"}},{"method":"Shelly.Update","params":{"url":"PRIVATE-FIRMWARE-URL","stage":"stable"}}]},{"id":2,"enable":False,"timespec":"PRIVATE-SECRET","calls":[{"method":"Switch.Set","params":{"id":0,"on":True}}]}]}
        result=capture_settings(self.config,1,"Example load")
        jobs=result["schedules"]["jobs"]
        self.assertEqual(jobs[0]["actions"],["firmware_stable","firmware_beta","firmware_other"])
        self.assertEqual(jobs[1]["actions"],["switch"]);self.assertIsNone(jobs[1]["timespec"])
        self.assertNotIn("PRIVATE-FIRMWARE-URL",json.dumps(result));self.assertNotIn("PRIVATE-SECRET",json.dumps(result))

    def test_firmware_maintenance_snapshot_is_identity_bound_and_read_only(self):
        from JoHome.shelly_management import capture_settings
        self.status["sys"].update(restart_required=False,uptime=500,cfg_rev=0,schedule_rev=2,
                                   backup={"href":"/private-backup.zip","created":1758267551})
        self.schedules={"jobs":[{"id":1,"enable":True,"timespec":"0 0 0 * * *",
                                 "calls":[{"method":"Shelly.Update","params":{"stage":"stable"}}]}]}
        self.config["devices"][0]["role"]="ble_gateway"
        f=capture_settings(self.config,1,"Example load")["firmware_maintenance"]
        self.assertEqual(f["current_version"],"1.0.0")
        self.assertEqual(f["reported_stable_version"],"1.1.0")
        self.assertEqual(f["update_state"],"reported")
        self.assertEqual(f["active_firmware_schedule_ids"],[1])
        self.assertIn("protected_role",f["manual_update_blockers"])
        self.assertIn("firmware_schedule_active",f["manual_update_blockers"])
        self.assertEqual(f["config_revision"],0)
        self.assertEqual(f["backup_reported_created"],1758267551)
        self.assertIs(f["backup_verified"],False)
        self.assertIs(f["update_enabled"],False)
        self.assertNotIn("private-backup",json.dumps(f))
        self.assertNotIn("fictional-device",json.dumps(f))
        self.assertEqual(len(f["binding"]),64)
        self.info["ver"]="1.1.0"
        self.status["sys"]["available_updates"]={}
        g=capture_settings(self.config,1,"Example load")["firmware_maintenance"]
        self.assertEqual(g["binding"],f["binding"],"same device survives a version change")
        self.assertEqual(g["update_state"],"none_reported")
        self.config["devices"][0]["device_id"]="replacement-device"
        self.info["id"]="replacement-device"
        h=capture_settings(self.config,1,"Example load")["firmware_maintenance"]
        self.assertNotEqual(h["binding"],f["binding"])
        self.assertTrue(all(path in {"/rpc/Shelly.GetDeviceInfo","/rpc/Shelly.ListMethods","/rpc/Shelly.GetStatus","/rpc/Cloud.GetConfig","/rpc/Switch.GetConfig?id=0","/rpc/Schedule.List"} for path in self.paths))

    def test_unknown_firmware_status_and_schedules_never_imply_readiness(self):
        from JoHome.shelly_management import capture_settings
        self.status["sys"]={"available_updates":{"stable":{"version":"bad / URL"}},
                            "restart_required":0,"uptime":True,"cfg_rev":-1,"schedule_rev":False,
                            "backup":{"created":True}}
        self.schedules={"jobs":"malformed"}
        f=capture_settings(self.config,1,"Example load")["firmware_maintenance"]
        self.assertEqual(f["update_state"],"unknown")
        self.assertIsNone(f["restart_required"])
        self.assertIsNone(f["uptime_seconds"])
        self.assertIsNone(f["config_revision"])
        self.assertIsNone(f["schedule_revision"])
        self.assertIsNone(f["backup_reported_created"])
        self.assertIsNone(f["active_firmware_schedule_ids"])
        self.assertIn("schedule_unknown",f["manual_update_blockers"])
        self.assertIn("restart_state_unknown",f["manual_update_blockers"])
        self.assertIn("stable_update_unknown",f["manual_update_blockers"])
        self.assertFalse(f["update_enabled"])

    def test_multistep_and_failed_backup_are_not_completion_or_restore(self):
        from JoHome.shelly_management import capture_settings
        self.status["sys"]["available_updates"]["stable"]["nsteps"]=0
        self.status["sys"].update(restart_required=True,backup={"created":1758267551,"error":"PRIVATE-BACKUP-ERROR"})
        f=capture_settings(self.config,1,"Example load")["firmware_maintenance"]
        self.assertTrue(f["multi_step_reported"])
        self.assertEqual(f["remaining_update_steps"],0)
        self.assertTrue(f["backup_reported_failed"])
        self.assertFalse(f["backup_verified"])
        self.assertIn("multi_step_update",f["manual_update_blockers"])
        self.assertIn("restart_required",f["manual_update_blockers"])
        self.assertIn("schedule_unknown",f["manual_update_blockers"])
        self.assertNotIn("PRIVATE-BACKUP-ERROR",json.dumps(f))
        self.info["id"]="wrong-device"
        g=capture_settings(self.config,1,"Example load")
        self.assertIsNone(g["firmware_maintenance"])

    def test_settings_binding_and_identity_fail_closed(self):
        from JoHome.shelly_management import capture_settings
        for slot,label in ((0,"Example load"),(2,"Example load"),(True,"Example load"),(1,"other")):
            with self.assertRaises(ValueError):capture_settings(self.config,slot,label)
        self.assertEqual(self.paths,[])
        original=self.info.copy();self.info=lambda: original if self.paths.count("/rpc/Shelly.GetDeviceInfo")==1 else dict(original,id="wrong-device")
        result=capture_settings(self.config,1,"Example load")
        self.assertEqual(result["state"],"identity_mismatch");self.assertIsNone(result["cloud"]);self.assertIsNone(result["schedules"])

    def test_settings_absent_methods_and_malformed_schedule_remain_distinct(self):
        from JoHome.shelly_management import capture_settings
        self.methods={"methods":["Shelly.GetStatus","Schedule.List"]};self.schedules={"jobs":[{"id":1,"enable":True,"timespec":"0 0 22 * * FRI","calls":[]},{"id":1,"enable":False,"timespec":"0 0 22 * * FRI","calls":[]}]}
        result=capture_settings(self.config,1,"Example load")
        self.assertEqual(result["state"],"partial");self.assertEqual(result["cloud"]["state"],"unsupported");self.assertEqual(result["switches"]["state"],"unsupported");self.assertEqual(result["schedules"],{"state":"invalid_response","jobs":None})
        self.assertNotIn("/rpc/Cloud.GetConfig",self.paths);self.assertNotIn("/rpc/Switch.GetConfig?id=0",self.paths)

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
                for path_,auth,method,code in (("/api/shelly-devices",False,"GET",401),("/api/shelly-device-settings?slot=1&label=Example%20load",False,"GET",401),("/api/shelly-device-settings?slot=1&label=Example%20load&address=8.8.8.8",True,"GET",400),("/api/shelly-device-settings?slot=1&slot=2&label=Example%20load",True,"GET",400),("/api/shelly-device-settings?slot=1&label=Example%20load",True,"POST",400),("/api/shelly-device-settings",True,"POST",405),("/api/shelly-sensors",False,"GET",401),("/api/shelly-sensors?source=cloud",True,"GET",400),("/api/shelly-devices?address=8.8.8.8",True,"GET",400),("/api/shelly-devices",True,"POST",405),("/api/shelly-devices",True,"HEAD",405)):
                    with self.assertRaises(urllib.error.HTTPError) as err: req(path_,auth,method)
                    self.assertEqual(err.exception.code,code);err.exception.close()
                self.assertEqual(self.paths,[])
                with req("/api/shelly-devices") as resp:
                    self.assertEqual(json.load(resp)["state"],"ok");self.assertEqual(resp.headers["Cache-Control"],"no-store")

                self.paths.clear()
                with req("/api/shelly-device-settings?slot=1&label=Example%20load") as resp:
                    self.assertEqual(json.load(resp)["state"],"ok");self.assertEqual(resp.headers["Cache-Control"],"no-store")
