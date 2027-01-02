# SPDX-License-Identifier: EUPL-1.2
import json,tempfile,time,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from unittest.mock import patch
from JoHome.web import server


class RoleTests(unittest.TestCase):
 def setUp(self):
  self.td=tempfile.TemporaryDirectory();self.addCleanup(self.td.cleanup);self.path=Path(self.td.name)/"registry.json";self.relay=self.path.with_name("relay.json");self.meters=self.path.with_name("meters.json")
  self.cfg={"version":1,"devices":[{"label":"Protected meter","address":"192.168.10.21","device_id":"meter","role":"house_main"},{"label":"New plug","address":"192.168.10.22","device_id":"plug","role":"unassigned"}]}
  self.save();self.relay.write_text(json.dumps({"version":1,"gateways":["192.168.10.23"],"sensors":[]}));self.relay.chmod(0o600);self.meters.write_text(json.dumps({"format_version":1,"sources":[]}));self.meters.chmod(0o600)
  self.app=server.AppServer(("127.0.0.1",0),server.Handler,{});t=threading.Thread(target=self.app.serve_forever,daemon=True);t.start();self.addCleanup(self.app.server_close);self.addCleanup(t.join,2);self.addCleanup(self.app.shutdown)
  self.app.sessions.update(a=time.monotonic()+120,b=time.monotonic()+120);self.base=f"http://127.0.0.1:{self.app.server_port}"
  self.addCleanup(patch.stopall);patch.object(server,"SHELLY_DEVICE_CONFIG",self.path).start();patch.object(server,"RELAY_CONFIG",self.relay).start()
  self.info={"id":"plug","gen":3,"model":"S3PL-30110EU","ver":"2.2.2","auth_en":False}
  self.transport=patch("JoPower.shelly_local._ReadOnlyTransport.call",autospec=True).start()
  def response(t,method,component=None):
   if method=="Shelly.GetDeviceInfo":return self.info
   if method=="Shelly.ListMethods":return {"methods":["Switch.GetConfig","Switch.Set","Schedule.List"]}
   if method=="Shelly.GetStatus":return {"switch:0":{"id":0,"output":False}}
   raise AssertionError("unexpected method")
  self.transport.side_effect=response
 def save(self):self.path.write_text(json.dumps(self.cfg));self.path.chmod(0o600)
 def post(self,path,payload,token="a",origin=None):
  headers={"Origin":origin or self.base,"Content-Type":"application/json","Cookie":"johome_session="+token}
  try:
   with urllib.request.urlopen(urllib.request.Request(self.base+path,data=json.dumps(payload).encode(),headers=headers,method="POST")) as r:return r.status,json.load(r)
  except urllib.error.HTTPError as e:
   with e:return e.code,json.load(e)
 def prepare(self):
  code,r=self.post("/api/shelly-role-preview",{"slot":2,"label":"New plug"});self.assertEqual(code,200);self.assertEqual(r["state"],"candidate");self.assertFalse(r["control_enabled"])
  return {"slot":2,"label":"New plug","proof":r["proof"],"ordinary_load_only":True}
 def apply(self,p,**kwargs):return self.post("/api/shelly-role-general",p,**kwargs)
 def test_only_one_unassigned_role_changes(self):
  before=self.path.read_bytes();p=self.prepare();self.assertEqual(self.path.read_bytes(),before)
  code,r=self.apply(p);self.assertEqual(code,200);self.assertEqual(r["role"],"general");self.assertFalse(r["control_enabled"])
  actual=json.loads(self.path.read_text());self.assertEqual(actual["devices"][0],self.cfg["devices"][0]);self.assertEqual(actual["devices"][1],dict(self.cfg["devices"][1],role="general"))
  self.assertEqual(self.path.stat().st_mode&0o777,0o600);self.assertNotEqual(self.apply(p)[0],200)
 def test_protected_roles_cannot_be_promoted(self):
  for role in ("house_main","ev_charging","jolab_power","ble_gateway","general"):
   self.cfg["devices"][1]["role"]=role;self.save()
   self.assertNotEqual(self.post("/api/shelly-role-preview",{"slot":2,"label":"New plug"})[0],200)
  self.transport.assert_not_called()
 def test_configured_gateway_never_promoted(self):
  self.relay.write_text(json.dumps({"version":1,"gateways":["192.168.10.22:80"],"sensors":[]}))
  self.assertNotEqual(self.post("/api/shelly-role-preview",{"slot":2,"label":"New plug"})[0],200)
  self.transport.assert_not_called()
 def test_dependency_or_identity_changes_abort(self):
  p=self.prepare();before=self.path.read_bytes();self.relay.write_text(json.dumps({"version":1,"gateways":["192.168.10.24"],"sensors":[]}))
  self.assertNotEqual(self.apply(p)[0],200);self.assertEqual(self.path.read_bytes(),before)
  p=self.prepare();self.info["id"]="other";self.assertNotEqual(self.apply(p)[0],200);self.assertEqual(self.path.read_bytes(),before)
 def test_confirmation_session_and_role_fields(self):
  p=self.prepare();before=self.path.read_bytes()
  for extra in ({"ordinary_load_only":False},{"ordinary_load_only":1},{"role":"general"},{"slot":True}):
   self.assertNotEqual(self.apply(dict(p,**extra))[0],200);p=self.prepare()
  self.assertNotEqual(self.apply(p,token="b")[0],200);self.assertNotEqual(self.apply(p,origin="https://other.invalid")[0],200);self.assertEqual(self.path.read_bytes(),before)


 def test_meter_configuration_blocks_host_and_identity_even_disabled(self):
  with patch.object(server,"SHELLY_POWER_SOURCES_CONFIG",self.meters,create=True):
   for host,ident in (("192.168.10.22","meter-other"),("192.168.10.25","plug")):
    self.meters.write_text(json.dumps({"format_version":1,"sources":[{"backend":"shelly_switch","base_url":"http://"+host,"device_id":ident,"enabled":False}]}))
    self.assertNotEqual(self.post("/api/shelly-role-preview",{"slot":2,"label":"New plug"})[0],200)
   self.transport.assert_not_called()
   self.meters.write_text(json.dumps({"format_version":1,"sources":[]}))
   p=self.prepare();before=self.path.read_bytes()
   self.meters.write_text(json.dumps({"format_version":1,"sources":[{"backend":"shelly_em","base_url":"http://192.168.10.25","device_id":"other","enabled":True}]}))
   self.assertNotEqual(self.apply(p)[0],200);self.assertEqual(self.path.read_bytes(),before)

 def test_identity_bound_local_meter_names_do_not_block_other_plug(self):
  with patch.object(server,"SHELLY_POWER_SOURCES_CONFIG",self.meters):
   for hostname in ("meter-other.fritz.box","meter-other.local"):
    self.meters.write_text(json.dumps({"format_version":1,"sources":[{"backend":"shelly_em","base_url":"http://"+hostname,"device_id":"meter-other","enabled":True}]}))
    self.prepare()
   self.meters.write_text(json.dumps({"format_version":1,"sources":[{"backend":"shelly_switch","base_url":"http://plug.fritz.box","device_id":"plug","enabled":True}]}))
   self.assertNotEqual(self.post("/api/shelly-role-preview",{"slot":2,"label":"New plug"})[0],200)
   self.meters.write_text(json.dumps({"format_version":1,"sources":[{"backend":"shelly_switch","base_url":"http://unbound.fritz.box","device_id":"meter-other","enabled":True}]}))
   self.assertNotEqual(self.post("/api/shelly-role-preview",{"slot":2,"label":"New plug"})[0],200)
