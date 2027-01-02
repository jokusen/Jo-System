# SPDX-License-Identifier: EUPL-1.2
import json,tempfile,time,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from JoHome.web import server


class SwitchTests(unittest.TestCase):
 def setUp(self):
  self.info={"id":"plug-example","gen":3,"model":"S3PL-30110EU","ver":"2.2.2","auth_en":False}
  self.methods={"methods":["Switch.GetConfig","Switch.Set","Schedule.List"]}
  self.status={"sys":{"restart_required":False},"switch:0":{"id":0,"output":False}}
  self.cfg={"id":0,"initial_state":"off","auto_on":False,"auto_off":False}
  self.schedule={"jobs":[]};self.calls=[];self.write_status=200;self.no_readback=False
  o=self
  class Device(BaseHTTPRequestHandler):
   def log_message(self,*a):pass
   def respond(self,status,data):
    raw=json.dumps(data).encode();self.send_response(status);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_GET(self):
    o.calls.append(("GET",self.path));r={"/rpc/Shelly.GetDeviceInfo":o.info,"/rpc/Shelly.ListMethods":o.methods,"/rpc/Shelly.GetStatus":o.status,"/rpc/Switch.GetConfig?id=0":o.cfg,"/rpc/Schedule.List":o.schedule}.get(self.path);self.respond(200 if r is not None else 404,r)
   def do_POST(self):
    body=json.loads(self.rfile.read(int(self.headers["Content-Length"])));o.calls.append(("POST",self.path,body))
    before=o.status["switch:0"]["output"]
    if o.write_status==200 and not o.no_readback:o.status["switch:0"]["output"]=body["params"]["on"]
    self.respond(o.write_status,{"id":1,"src":o.info["id"],"result":{"was_on":before}})
  dev=ThreadingHTTPServer(("127.0.0.1",0),Device);t=threading.Thread(target=dev.serve_forever,daemon=True);t.start();self.addCleanup(dev.server_close);self.addCleanup(t.join,2);self.addCleanup(dev.shutdown)
  td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.path=Path(td.name)/"registry.json"
  self.row={"label":"Plug","address":f"127.0.0.1:{dev.server_port}","device_id":"plug-example","role":"general"};self.save()
  self.app=server.AppServer(("127.0.0.1",0),server.Handler,{});t=threading.Thread(target=self.app.serve_forever,daemon=True);t.start();self.addCleanup(self.app.server_close);self.addCleanup(t.join,2);self.addCleanup(self.app.shutdown)
  self.app.sessions.update(a=time.monotonic()+120,b=time.monotonic()+120);self.base=f"http://127.0.0.1:{self.app.server_port}"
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
  code,r=self.post("/api/shelly-switch-read",{"slot":1,"label":"Plug"});self.assertEqual(code,200);self.assertEqual(r["state"],"read")
  self.assertIs(type(r["output"]),bool);self.assertNotIn("plug-example",json.dumps(r))
  return {"slot":1,"label":"Plug","proof":r["proof"],"on":not r["output"],"load_safe":True}
 def apply(self,p,**kwargs):return self.post("/api/shelly-switch-set",p,**kwargs)
 def writes(self):return [c for c in self.calls if c[0]=="POST"]
 def test_explicit_on_off_one_command_readback(self):
  for on in (True,False):
   p=self.read();self.assertEqual(p["on"],on);before=len(self.writes())
   code,r=self.apply(p);self.assertEqual(code,200);self.assertEqual(r["state"],"verified");self.assertIs(r["output"],on)
   self.assertEqual(self.writes()[-1],("POST","/rpc",{"id":1,"method":"Switch.Set","params":{"id":0,"on":on}}))
   self.assertNotEqual(self.apply(p)[0],200);self.assertEqual(len(self.writes()),before+1)
 def test_protected_and_unassigned_never_control(self):
  for role in ("house_main","ev_charging","jolab_power","ble_gateway","unassigned"):
   self.row["role"]=role;self.save();self.assertNotEqual(self.post("/api/shelly-switch-read",{"slot":1,"label":"Plug"})[0],200)
  self.assertEqual(self.calls,[])
 def test_invalid_confirmation_and_other_session(self):
  p=self.read()
  for extra in ({"on":1},{"on":False},{"load_safe":False},{"toggle_after":1},{"slot":True}):
   self.assertNotEqual(self.apply(dict(p,**extra))[0],200)
   p=self.read()
  self.assertNotEqual(self.apply(p,token="b")[0],200);self.assertNotEqual(self.apply(p,origin="https://other.invalid")[0],200);self.assertEqual(self.writes(),[])
 def test_changed_state_config_or_registry_rejected(self):
  p=self.read();self.status["switch:0"]["output"]=True;self.assertNotEqual(self.apply(p)[0],200)
  p=self.read();self.cfg["name"]="changed";self.assertNotEqual(self.apply(p)[0],200)
  p=self.read();self.row["role"]="ble_gateway";self.save();self.assertNotEqual(self.apply(p)[0],200);self.assertEqual(self.writes(),[])
 def test_unsafe_live_automation_rejected(self):
  for key,val in (("timer_started_at",1),("errors",["overpower"])):
   self.status["switch:0"][key]=val;self.assertNotEqual(self.post("/api/shelly-switch-read",{"slot":1,"label":"Plug"})[0],200);del self.status["switch:0"][key]
  self.cfg["auto_off"]=True;self.assertNotEqual(self.post("/api/shelly-switch-read",{"slot":1,"label":"Plug"})[0],200);self.cfg["auto_off"]=False
  self.schedule["jobs"]=[{"id":1,"enable":True,"timespec":"0 0 0 * * *","calls":[]}];self.assertNotEqual(self.post("/api/shelly-switch-read",{"slot":1,"label":"Plug"})[0],200)
  self.assertEqual(self.writes(),[])
 def test_unknown_or_mismatch_not_success(self):
  p=self.read();self.write_status=503;self.assertEqual(self.apply(p)[1]["state"],"outcome_unknown");self.assertNotEqual(self.apply(p)[0],200)
  p=self.read();self.write_status=200;self.no_readback=True;self.assertEqual(self.apply(p)[1]["state"],"verification_mismatch");self.assertEqual(len(self.writes()),2)

 def test_new_dependency_after_preview_blocks_dispatch(self):
  relay=self.path.with_name("relay.json");relay.write_text(json.dumps({"version":1,"gateways":["192.168.10.23"],"sensors":[]}));relay.chmod(0o600)
  with patch.object(server,"RELAY_CONFIG",relay):
   p=self.read()
   relay.write_text(json.dumps({"version":1,"gateways":["127.0.0.1"],"sensors":[]}))
   self.assertNotEqual(self.apply(p)[0],200)
   self.assertNotEqual(self.post("/api/shelly-switch-read",{"slot":1,"label":"Plug"})[0],200)
  self.assertEqual(self.writes(),[])

 def test_disabled_meter_mapping_and_invalid_config_block_read(self):
  meters=self.path.with_name("meters.json");meters.write_text(json.dumps({"format_version":1,"sources":[{"backend":"shelly_switch","base_url":"http://plug-example.fritz.box","device_id":"plug-example","enabled":False}]}));meters.chmod(0o600)
  with patch.object(server,"SHELLY_POWER_SOURCES_CONFIG",meters):
   self.assertNotEqual(self.post("/api/shelly-switch-read",{"slot":1,"label":"Plug"})[0],200)
   meters.write_text("{}")
   self.assertNotEqual(self.post("/api/shelly-switch-read",{"slot":1,"label":"Plug"})[0],200)
  self.assertEqual(self.calls,[])
