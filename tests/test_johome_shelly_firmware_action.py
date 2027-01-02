# SPDX-License-Identifier: EUPL-1.2
"""Synthetic local RPC server; never calls physical hardware."""
import json, tempfile, time, threading, unittest, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from JoHome.web import server


class FirmwareActionTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.device_info=dict(id="example-plug",gen=3,model="S3PL-30110EU",ver="1.0",auth_en=False)
        self.methods={"methods":["Shelly.GetStatus","Shelly.CheckForUpdate","Shelly.Update","Schedule.List","Switch.GetConfig"]}
        self.status={"sys":{"restart_required":False},"switch:0":{"id":0,"output":False}}
        self.config={"id":0,"initial_state":"off","auto_on":False,"auto_off":False}
        self.schedules={"jobs":[]}
        self.update_info={"stable":{"version":"2.0","build_id":"PRIVATE-BUILD","url":"PRIVATE-URL"}}
        self.update_response={"id":1,"src":"example-plug","result":None}
        self.update_status=200
        fixture=self
        class H(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def output(self,status,payload):
                raw=json.dumps(payload).encode();self.send_response(status);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
            def do_GET(self):
                fixture.calls.append(("GET",self.path))
                r={"/rpc/Shelly.GetDeviceInfo":fixture.device_info,"/rpc/Shelly.ListMethods":fixture.methods,
                   "/rpc/Shelly.GetStatus":fixture.status,"/rpc/Schedule.List":fixture.schedules,
                   "/rpc/Switch.GetConfig?id=0":fixture.config,"/rpc/Shelly.CheckForUpdate":fixture.update_info}.get(self.path)
                if callable(r):r=r()
                self.output(200 if r is not None else 404,r)
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fixture.calls.append(("POST",self.path,body))
                self.output(fixture.update_status,fixture.update_response)
        dev=ThreadingHTTPServer(("127.0.0.1",0),H);th=threading.Thread(target=dev.serve_forever,daemon=True);th.start()
        self.addCleanup(dev.server_close);self.addCleanup(th.join,2);self.addCleanup(dev.shutdown)
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        self.path=Path(td.name)/"registry.json"
        self.row=dict(label="Example",address=f"127.0.0.1:{dev.server_port}",device_id="example-plug",role="general")
        self.save()
        self.app=server.AppServer(("127.0.0.1",0),server.Handler,{})
        t=threading.Thread(target=self.app.serve_forever,daemon=True);t.start()
        self.addCleanup(self.app.server_close);self.addCleanup(t.join,2);self.addCleanup(self.app.shutdown)
        self.app.sessions.update(a=time.monotonic()+120,b=time.monotonic()+120)
        self.base=f"http://127.0.0.1:{self.app.server_port}"
        self.addCleanup(patch.stopall);patch.object(server,"SHELLY_DEVICE_CONFIG",self.path).start()
    def save(self):
        self.path.write_text(json.dumps({"version":1,"devices":[self.row]}));self.path.chmod(0o600)
    def post(self,path,payload,token="a",origin=None):
        h={"Content-Type":"application/json","Origin":origin or self.base}
        if token:h["Cookie"]="johome_session="+token
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base+path,data=json.dumps(payload).encode(),headers=h,method="POST")) as r:return r.status,json.load(r)
        except urllib.error.HTTPError as e:
            with e:return e.code,json.load(e)
    def check(self,**kwargs):return self.post("/api/shelly-firmware-check",{"slot":1,"label":"Example"},**kwargs)
    def preview(self):
        status,r=self.check();self.assertEqual(status,200);self.assertEqual(r["state"],"checked");self.assertTrue(r["manual_update_candidate"]);self.assertNotIn("PRIVATE",json.dumps(r));self.assertNotIn("example-plug",json.dumps(r))
        self.assertEqual(self.writes(),[])
        return {"slot":1,"label":"Example","proof":r["proof"],"load_disconnected":True}
    def apply(self,payload,**kwargs):return self.post("/api/shelly-firmware-update",payload,**kwargs)
    def writes(self):return [c for c in self.calls if c[0]=="POST"]

    def test_explicit_one_use_stable_update(self):
        p=self.preview();code,r=self.apply(p)
        self.assertEqual(code,200);self.assertEqual(r["state"],"request_acknowledged")
        self.assertEqual(self.writes(),[("POST","/rpc",{"id":1,"method":"Shelly.Update","params":{"stage":"stable"}})])
        self.assertNotEqual(self.apply(p)[0],200)
        self.assertEqual(len(self.writes()),1)
        self.assertNotIn("complete",r["state"])

    def test_protected_device_may_check_but_never_update(self):
        self.row["role"]="ble_gateway";self.save()
        code,r=self.check();self.assertEqual(code,200);self.assertEqual(r["reported_stable_version"],"2.0");self.assertFalse(r["manual_update_candidate"]);self.assertIsNone(r["proof"])
        self.assertNotEqual(self.apply({"slot":1,"label":"Example","proof":"fake","load_disconnected":True})[0],200)
        self.assertEqual(self.writes(),[])

    def test_no_write_when_fresh_state_or_target_changed(self):
        for changed in ("schedule","output","new_version","role","restart","identity","unsupported"):
            p=self.preview()
            old=json.dumps([self.schedules,self.status,self.update_info,self.row,self.device_info,self.methods])
            if changed=="schedule":self.schedules={"jobs":[{"id":1,"enable":True,"timespec":"0 0 0 * * *","calls":[{"method":"Shelly.Update","params":{"stage":"stable"}}]}]}
            elif changed=="output":self.status["switch:0"]["output"]=True
            elif changed=="new_version":self.update_info["stable"]["version"]="2.1"
            elif changed=="role":self.row["role"]="house_main";self.save()
            elif changed=="restart":self.status["sys"]["restart_required"]=True
            elif changed=="identity":self.device_info["id"]="different"
            elif changed=="unsupported":self.methods={"methods":["Shelly.CheckForUpdate"]}
            self.assertNotEqual(self.apply(p)[0],200,changed)
            self.schedules,self.status,self.update_info,self.row,self.device_info,self.methods=json.loads(old);self.save()
        self.assertEqual(self.writes(),[])

    def test_strict_origin_session_and_explicit_physical_confirmation(self):
        self.assertNotEqual(self.check(token="")[0],200);self.assertEqual(self.calls,[])
        p=self.preview()
        for invalid,kwargs in ((p,{"token":"b"}),(p,{"origin":"https://other.invalid"}),(dict(p,load_disconnected=False),{}),(dict(p,url="https://invalid"),{}),(dict(p,stage="beta"),{})):
            self.assertNotEqual(self.apply(invalid,**kwargs)[0],200)
        self.assertEqual(self.writes(),[])

    def test_uncertain_device_response_never_retries(self):
        p=self.preview();self.update_status=503
        code,r=self.apply(p);self.assertEqual(code,200);self.assertEqual(r["state"],"outcome_unknown")
        self.assertEqual(len(self.writes()),1)
        self.assertNotEqual(self.apply(p)[0],200);self.assertEqual(len(self.writes()),1)
        code,r=self.check();self.assertEqual(code,200);self.assertFalse(r["manual_update_candidate"])

    def test_uncertain_attempt_survives_app_restart_and_bad_receipt_blocks(self):
        p=self.preview();self.update_status=503
        self.assertEqual(self.apply(p)[1]["state"],"outcome_unknown")
        attempts=self.path.with_name("shelly-firmware-attempts.json")
        self.assertTrue(attempts.is_file());self.assertEqual(attempts.stat().st_mode & 0o777,0o600)
        from JoHome.shelly_firmware_action import FirmwareActions
        self.app.firmware_actions=FirmwareActions()
        code,r=self.check();self.assertEqual(code,200);self.assertFalse(r["manual_update_candidate"])
        self.assertIn("previous_outcome_unverified",r["blockers"])
        self.assertEqual(len(self.writes()),1)
        # Once the intended version is actually reported, a later distinct
        # stable update can be planned, but a malformed ledger is fail closed.
        self.device_info["ver"]="2.0";self.update_info["stable"]["version"]="3.0"
        self.assertTrue(self.check()[1]["manual_update_candidate"])
        attempts.write_text('broken')
        self.assertNotEqual(self.check()[0],200)
        self.assertEqual(len(self.writes()),1)

    def test_expired_confirmation_and_logout_during_recheck(self):
        p=self.preview()
        deadline=self.app.firmware_actions.pending[2]
        with patch("JoHome.shelly_firmware_action.time.monotonic",return_value=deadline+1):
            self.assertNotEqual(self.apply(p)[0],200)
        # Re-authenticate because the previous patched monotonic may have made
        # the simulated session expire. No device action has been attempted.
        self.app.sessions["a"]=time.monotonic()+120
        p=self.preview()
        def revoke():
            self.post("/api/logout",{})
            return {"stable":{"version":"2.0"}}
        self.update_info=revoke
        self.assertNotEqual(self.apply(p)[0],200)
        self.assertEqual(self.writes(),[])

    def test_unqualified_general_plug_never_gets_update_proof(self):
        for config in ({"schedule":True},{"multistep":True},{"unsafe_recovery":True},{"auth":True},{"wrong_model":True}):
            old=json.dumps([self.schedules,self.update_info,self.config,self.device_info])
            if "schedule" in config:self.schedules={"jobs":[{"id":1,"enable":True,"timespec":"0 0 0 * * *","calls":[{"method":"Switch.Set","params":{"id":0,"on":True}}]}]}
            if "multistep" in config:self.update_info["stable"]["nsteps"]=1
            if "unsafe_recovery" in config:self.config["initial_state"]="on"
            if "auth" in config:self.device_info["auth_en"]=True
            if "wrong_model" in config:self.device_info["model"]="EXAMPLE"
            code,r=self.check();self.assertEqual(code,200,config);self.assertFalse(r["manual_update_candidate"]);self.assertIsNone(r["proof"])
            self.schedules,self.update_info,self.config,self.device_info=json.loads(old)
        self.assertEqual(self.writes(),[])

    def test_explicit_check_does_not_expose_raw_or_treat_malformed_as_current(self):
        self.update_info={"stable":{"version":"invalid / url"}}
        code,r=self.check();self.assertNotEqual(code,200);self.assertEqual(self.writes(),[])

    def test_new_meter_dependency_after_preview_never_reserves_or_updates(self):
        meters=self.path.with_name("meters.json");meters.write_text(json.dumps({"format_version":1,"sources":[]}));meters.chmod(0o600)
        with patch.object(server,"SHELLY_POWER_SOURCES_CONFIG",meters):
            p=self.preview()
            meters.write_text(json.dumps({"format_version":1,"sources":[{"backend":"shelly_switch","base_url":"http://example-plug.fritz.box","device_id":"example-plug","enabled":False}]}))
            self.assertNotEqual(self.apply(p)[0],200)
            self.assertFalse(self.path.with_name("shelly-firmware-attempts.json").exists())
            code,r=self.check();self.assertEqual(code,200);self.assertFalse(r["manual_update_candidate"]);self.assertIn("configured_dependency",r["blockers"]);self.assertIsNone(r["proof"])
        self.assertEqual(self.writes(),[])
