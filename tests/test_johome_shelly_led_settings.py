# SPDX-License-Identifier: EUPL-1.2
import json,tempfile,time,threading,unittest,urllib.request,urllib.error,copy
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from JoHome.web import server

class LedTests(unittest.TestCase):
 def setUp(self):
  self.info={"id":"plug-example","gen":3,"model":"S3PL-30110EU","ver":"2.2.2","auth_en":False}
  self.methods={"methods":["PLUGS_UI.GetConfig","PLUGS_UI.SetConfig"]}
  self.cfg={"leds":{"mode":"power","colors":{"power":{"brightness":100}},"night_mode":{"enable":False,"brightness":10,"active_between":["22:00","06:00"]}},"controls":{"switch:0":{"in_mode":"momentary"}}}
  self.calls=[];self.write_status=200;self.restart=False;self.change_controls=False
  o=self
  class Device(BaseHTTPRequestHandler):
   def log_message(self,*a):pass
   def respond(self,status,data):
    raw=json.dumps(data).encode();self.send_response(status);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_GET(self):
    o.calls.append(("GET",self.path));r={"/rpc/Shelly.GetDeviceInfo":o.info,"/rpc/Shelly.ListMethods":o.methods,"/rpc/PLUGS_UI.GetConfig":o.cfg,"/rpc/plugs_ui.GetConfig":o.cfg}.get(self.path);self.respond(200 if r is not None else 404,r)
   def do_POST(self):
    body=json.loads(self.rfile.read(int(self.headers["Content-Length"])));o.calls.append(("POST",self.path,body))
    if o.write_status==200:
     o.cfg["leds"].update(body["params"]["config"]["leds"])
     if o.change_controls:o.cfg["controls"]["switch:0"]["in_mode"]="detached"
    self.respond(o.write_status,{"id":1,"src":o.info["id"],"result":{"restart_required":o.restart}})
  dev=ThreadingHTTPServer(("127.0.0.1",0),Device);t=threading.Thread(target=dev.serve_forever,daemon=True);t.start();self.addCleanup(dev.server_close);self.addCleanup(t.join,2);self.addCleanup(dev.shutdown)
  td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.path=Path(td.name)/"registry.json"
  self.row={"label":"Plug","address":f"127.0.0.1:{dev.server_port}","device_id":"plug-example","role":"ble_gateway"};self.save()
  self.app=server.AppServer(("127.0.0.1",0),server.Handler,{});t=threading.Thread(target=self.app.serve_forever,daemon=True);t.start();self.addCleanup(self.app.server_close);self.addCleanup(t.join,2);self.addCleanup(self.app.shutdown)
  self.app.sessions.update(a=time.monotonic()+120,b=time.monotonic()+120)
  self.base=f"http://127.0.0.1:{self.app.server_port}"
  self.addCleanup(patch.stopall);patch.object(server,"SHELLY_DEVICE_CONFIG",self.path).start()
 def save(self):self.path.write_text(json.dumps({"version":1,"devices":[self.row]}));self.path.chmod(0o600)
 def post(self,path,payload,token="a",origin=None):
  headers={"Origin":origin or self.base,"Content-Type":"application/json"}
  if token:headers["Cookie"]="johome_session="+token
  try:
   with urllib.request.urlopen(urllib.request.Request(self.base+path,data=json.dumps(payload).encode(),headers=headers,method="POST")) as r:return r.status,json.load(r)
  except urllib.error.HTTPError as e:
   with e:return e.code,json.load(e)
 def read(self):
  code,r=self.post("/api/shelly-led-read",{"slot":1,"label":"Plug"});self.assertEqual(code,200);self.assertEqual(r["state"],"read");self.assertNotIn("controls",json.dumps(r));self.assertNotIn("plug-example",json.dumps(r))
  return {"slot":1,"label":"Plug","proof":r["proof"],"mode":"switch","night_mode":{"enable":True,"brightness":20,"active_between":["21:00","07:00"]}}
 def apply(self,p,**kwargs):return self.post("/api/shelly-led-set",p,**kwargs)
 def writes(self):return [c for c in self.calls if c[0]=="POST"]
 def test_visual_only_config_verified_on_existing_protected_plug(self):
  p=self.read();before=copy.deepcopy(self.cfg);self.assertEqual(self.writes(),[])
  code,r=self.apply(p);self.assertEqual(code,200);self.assertEqual(r["state"],"verified")
  self.assertEqual(self.writes(),[("POST","/rpc",{"id":1,"method":"PLUGS_UI.SetConfig","params":{"config":{"leds":{"mode":"switch","night_mode":p["night_mode"]}}}})])
  self.assertEqual(self.cfg["controls"],before["controls"]);self.assertEqual(self.cfg["leds"]["colors"],before["leds"]["colors"])
  self.assertNotEqual(self.apply(p)[0],200);self.assertEqual(len(self.writes()),1)
 def test_invalid_or_other_session_no_write(self):
  p=self.read()
  for extra in ({"mode":"reset"},{"night_mode":{"enable":True,"brightness":101,"active_between":["21:00","07:00"]}},{"night_mode":{"enable":True,"brightness":True,"active_between":["21:00","07:00"]}},{"night_mode":{"enable":True,"brightness":20,"active_between":["25:00","07:00"]}},{"controls":{"switch:0":{"in_mode":"detached"}}}):
   self.assertNotEqual(self.apply(dict(p,**extra))[0],200)
  self.assertNotEqual(self.apply(p,token="b")[0],200);self.assertNotEqual(self.apply(p,origin="https://other.invalid")[0],200)
  self.assertEqual(self.writes(),[])
 def test_changed_config_and_identity_no_write(self):
  p=self.read();self.cfg["leds"]["mode"]="off";self.assertNotEqual(self.apply(p)[0],200)
  p=self.read();self.info["id"]="other";self.assertNotEqual(self.apply(p)[0],200)
  self.assertEqual(self.writes(),[])
 def test_unknown_response_and_drift_do_not_claim_success(self):
  p=self.read();self.write_status=503;self.assertEqual(self.apply(p)[1]["state"],"outcome_unknown")
  self.assertEqual(len(self.writes()),1);self.assertNotEqual(self.apply(p)[0],200)
  self.write_status=200;self.change_controls=True;p=self.read();self.assertEqual(self.apply(p)[1]["state"],"verification_mismatch")
  self.assertEqual(len(self.writes()),2)
 def test_restart_required_not_rebooted(self):
  self.restart=True;p=self.read();self.assertEqual(self.apply(p)[1]["state"],"restart_required")
  self.assertEqual(len(self.writes()),1)
 def test_actual_older_plug_firmware_lowercase_and_empty_disabled_night_window(self):
  self.info["ver"]="1.8.99-plugmg3prod0"
  self.methods={"methods":["plugs_ui.GetConfig","plugs_ui.SetConfig"]}
  self.cfg["leds"]["night_mode"]={"enable":False,"brightness":100.0,"active_between":[]}
  p=self.read();p["night_mode"]={"enable":False,"brightness":100,"active_between":[]}
  self.assertEqual(self.apply(p)[1]["state"],"verified")
  self.assertEqual(self.writes()[0][2]["method"],"plugs_ui.SetConfig")
  self.assertEqual(self.cfg["leds"]["night_mode"]["active_between"],[])
 def test_other_model_does_not_read_ui_config(self):
  self.info["model"]="OTHER"
  self.assertNotEqual(self.post("/api/shelly-led-read",{"slot":1,"label":"Plug"})[0],200)
  self.assertNotIn(("GET","/rpc/PLUGS_UI.GetConfig"),self.calls)
