# SPDX-License-Identifier: EUPL-1.2
import json,tempfile,time,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from JoHome.web import server


class NameTests(unittest.TestCase):
 def setUp(self):
  self.info={"id":"example","gen":2,"model":"SPEM-003CEBEU","ver":"2.2.1","auth_en":False}
  self.methods={"methods":["Sys.GetConfig","Sys.SetConfig"]}
  self.cfg={"device":{"name":None,"eco_mode":False,"mac":"PRIVATE"},"location":{"lat":1,"lon":2},"cfg_rev":1}
  self.status={"sys":{"restart_required":False}}
  self.calls=[];self.write_status=200;self.restart=False;self.drift=False
  o=self
  class Device(BaseHTTPRequestHandler):
   def log_message(self,*a):pass
   def respond(self,status,data):
    raw=json.dumps(data).encode();self.send_response(status);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_GET(self):
    o.calls.append(("GET",self.path));r={"/rpc/Shelly.GetDeviceInfo":o.info,"/rpc/Shelly.ListMethods":o.methods,"/rpc/Shelly.GetStatus":o.status,"/rpc/Sys.GetConfig":o.cfg}.get(self.path);self.respond(200 if r is not None else 404,r)
   def do_POST(self):
    body=json.loads(self.rfile.read(int(self.headers["Content-Length"])));o.calls.append(("POST",self.path,body))
    if o.write_status==200:
     o.cfg["device"].update(body["params"]["config"]["device"]);o.cfg["cfg_rev"]+=1
     if o.drift:o.cfg["device"]["eco_mode"]=True
     o.status["sys"]["restart_required"]=o.restart
    self.respond(o.write_status,{"id":1,"src":o.info["id"],"result":{"restart_required":o.restart}})
  dev=ThreadingHTTPServer(("127.0.0.1",0),Device);t=threading.Thread(target=dev.serve_forever,daemon=True);t.start();self.addCleanup(dev.server_close);self.addCleanup(t.join,2);self.addCleanup(dev.shutdown)
  td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.path=Path(td.name)/"registry.json"
  self.row={"label":"Meter","address":f"127.0.0.1:{dev.server_port}","device_id":"example","role":"house_main"};self.save()
  self.app=server.AppServer(("127.0.0.1",0),server.Handler,{});t=threading.Thread(target=self.app.serve_forever,daemon=True);t.start();self.addCleanup(self.app.server_close);self.addCleanup(t.join,2);self.addCleanup(self.app.shutdown)
  self.app.sessions.update(a=time.monotonic()+120,b=time.monotonic()+120);self.base=f"http://127.0.0.1:{self.app.server_port}"
  self.addCleanup(patch.stopall);patch.object(server,"SHELLY_DEVICE_CONFIG",self.path).start()
 def save(self):self.path.write_text(json.dumps({"version":1,"devices":[self.row]}));self.path.chmod(0o600)
 def post(self,path,payload,token="a",origin=None):
  hdr={"Origin":origin or self.base,"Content-Type":"application/json","Cookie":"johome_session="+token}
  try:
   with urllib.request.urlopen(urllib.request.Request(self.base+path,data=json.dumps(payload).encode(),headers=hdr,method="POST")) as r:return r.status,json.load(r)
  except urllib.error.HTTPError as e:
   with e:return e.code,json.load(e)
 def read(self):
  code,r=self.post("/api/shelly-name-read",{"slot":1,"label":"Meter"});self.assertEqual(code,200);self.assertEqual(r["state"],"read")
  self.assertNotIn("PRIVATE",json.dumps(r));self.assertNotIn("location",r)
  return {"slot":1,"label":"Meter","proof":r["proof"],"name":"Haus Zähler"}
 def apply(self,p,**kwargs):return self.post("/api/shelly-name-set",p,**kwargs)
 def writes(self):return [c for c in self.calls if c[0]=="POST"]
 def test_only_friendly_name_and_readback(self):
  before=self.path.read_bytes();p=self.read();self.assertEqual(self.writes(),[])
  code,r=self.apply(p);self.assertEqual(code,200);self.assertEqual(r["state"],"verified");self.assertEqual(r["name"],p["name"])
  self.assertEqual(self.writes(),[("POST","/rpc",{"id":1,"method":"Sys.SetConfig","params":{"config":{"device":{"name":p["name"]}}}})])
  self.assertEqual(self.path.read_bytes(),before);self.assertNotEqual(self.apply(p)[0],200)
 def test_invalid_name_or_fields_foreign_session_never_write(self):
  p=self.read()
  for extra in ({"name":"bad\nname"},{"name":"x"*65},{"name":" "},{"name":None},{"config":{"device":{"eco_mode":True}}}):
   self.assertNotEqual(self.apply(dict(p,**extra))[0],200)
  self.assertNotEqual(self.apply(p,token="b")[0],200);self.assertNotEqual(self.apply(p,origin="https://other.invalid")[0],200);self.assertEqual(self.writes(),[])
 def test_changed_config_and_identity_no_write(self):
  p=self.read();self.cfg["cfg_rev"]=2;self.assertNotEqual(self.apply(p)[0],200)
  p=self.read();self.info["id"]="other";self.assertNotEqual(self.apply(p)[0],200);self.assertEqual(self.writes(),[])
 def test_ambiguous_mismatch_and_restart_not_false_success(self):
  p=self.read();self.write_status=503;self.assertEqual(self.apply(p)[1]["state"],"outcome_unknown")
  p=self.read();self.write_status=200;self.drift=True;self.assertEqual(self.apply(p)[1]["state"],"verification_mismatch")
  p=self.read();p["name"]="Neu";self.drift=False;self.restart=True;self.assertEqual(self.apply(p)[1]["state"],"restart_required");self.assertEqual(len(self.writes()),3)
 def test_supported_plug_and_unsupported_model(self):
  self.info.update(gen=3,model="S3PL-30110EU");p=self.read();self.assertEqual(self.apply(p)[1]["state"],"verified")
  self.info["model"]="OTHER";self.assertNotEqual(self.post("/api/shelly-name-read",{"slot":1,"label":"Meter"})[0],200)
