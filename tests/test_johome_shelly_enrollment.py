# SPDX-License-Identifier: EUPL-1.2
"""Explicit local registry enrollment. Synthetic addresses; no device writes."""
import json, tempfile, time, threading, urllib.request, urllib.error, unittest
from pathlib import Path
from unittest.mock import patch
from JoHome.web import server
from JoHome.shelly_management import capture, validate_registry

CFG={"version":1,"devices":[{"label":"Existing","address":"192.168.10.21","device_id":"existing-a","role":"ble_gateway"}]}
INFO={"device_id":"new-a","generation":3,"model":"EXAMPLE","firmware":"1.0"}

class EnrollmentTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"registry.json";self.original=json.dumps(CFG).encode();self.path.write_bytes(self.original);self.path.chmod(0o600)
        app=server.AppServer(("127.0.0.1",0),server.Handler,{})
        t=threading.Thread(target=app.serve_forever,daemon=True);t.start()
        self.addCleanup(app.server_close);self.addCleanup(t.join,2);self.addCleanup(app.shutdown)
        app.sessions.update({"a":time.monotonic()+60,"b":time.monotonic()+60})
        self.base=f"http://127.0.0.1:{app.server_port}"
        self.addCleanup(patch.stopall)
        patch.object(server,"SHELLY_DEVICE_CONFIG",self.path).start()
        self.probe=patch("JoHome.shelly_discovery._probe",return_value=INFO).start()

    def post(self,path,payload,token="a",origin=None):
        headers={"Origin":origin if origin is not None else self.base,"Content-Type":"application/json"}
        if token:headers["Cookie"]=f"johome_session={token}"
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base+path,data=json.dumps(payload).encode(),headers=headers,method="POST")) as r:return r.status,json.load(r)
        except urllib.error.HTTPError as e:
            with e:return e.code,json.load(e)

    def preview(self):
        code,r=self.post("/api/shelly-enrollment-preview",{"address":"192.168.10.23"})
        self.assertEqual(code,200);self.assertEqual(r["state"],"candidate");self.assertFalse(r["control_enabled"])
        self.assertNotIn(INFO["device_id"],json.dumps(r));self.assertEqual(self.path.read_bytes(),self.original)
        return {"address":"192.168.10.23","label":"New plug","proof":r["proof"]}

    def test_explicit_preview_then_commit_adds_only_protected_local_row(self):
        payload=self.preview()
        code,r=self.post("/api/shelly-enroll",payload);self.assertEqual(code,200);self.assertEqual(r["state"],"registered");self.assertFalse(r["control_enabled"])
        self.assertNotIn(INFO["device_id"],json.dumps(r))
        cfg=json.loads(self.path.read_bytes());rows=validate_registry(cfg)
        self.assertEqual(rows[0],CFG["devices"][0]);self.assertEqual(rows[1],{"label":"New plug","address":"192.168.10.23","device_id":"new-a","role":"unassigned"})
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.probe.call_count,2)
        from JoHome.shelly_management import _base
        self.assertTrue(_base(rows[1])["critical_role"]);self.assertFalse(_base(rows[1])["normal_switch_candidate"])
        self.assertNotEqual(self.post("/api/shelly-enroll",payload)[0],200)

    def test_cross_session_origin_identity_and_registry_revalidation(self):
        payload=self.preview()
        for token,origin in (("",None),("b",None),("a","https://foreign.example")):
            self.assertNotEqual(self.post("/api/shelly-enroll",payload,token,origin)[0],200)
            self.assertEqual(self.path.read_bytes(),self.original)
        self.probe.return_value=dict(INFO,device_id="different")
        self.assertNotEqual(self.post("/api/shelly-enroll",payload)[0],200)
        self.probe.return_value=INFO
        changed=json.dumps(CFG,indent=2).encode();self.path.write_bytes(changed)
        self.assertNotEqual(self.post("/api/shelly-enroll",payload)[0],200);self.assertEqual(self.path.read_bytes(),changed)

    def test_no_remote_or_legacy_or_existing_identity_enrollment(self):
        for addr in ("8.8.8.8","192.168.11.23","http://192.168.10.23","192.168.10.21"):
            self.assertNotEqual(self.post("/api/shelly-enrollment-preview",{"address":addr})[0],200)
        self.probe.return_value=dict(INFO,device_id="EXISTING-A")
        self.assertNotEqual(self.post("/api/shelly-enrollment-preview",{"address":"192.168.10.23"})[0],200)
        self.probe.return_value=dict(INFO,device_id=None,generation=1)
        self.assertNotEqual(self.post("/api/shelly-enrollment-preview",{"address":"192.168.10.23"})[0],200)
        self.assertEqual(self.path.read_bytes(),self.original)

    def test_invalid_label_role_or_address_leaves_registry_unchanged(self):
        payload=self.preview()
        for extra in ({"label":"existing"},{"label":"bad\nname"},{"label":""},{"role":"general"},{"address":"192.168.10.24"},{"proof":"forged"}):
            self.assertNotEqual(self.post("/api/shelly-enroll",dict(payload,**extra))[0],200)
            self.assertEqual(self.path.read_bytes(),self.original)

    def test_changed_during_probe_and_symlink_not_overwritten(self):
        payload=self.preview()
        changed=json.dumps(CFG,indent=2).encode()
        def overwrite(_): self.path.write_bytes(changed);return INFO
        self.probe.side_effect=overwrite
        self.assertNotEqual(self.post("/api/shelly-enroll",payload)[0],200);self.assertEqual(self.path.read_bytes(),changed)
        target=self.path.with_name("target.json");self.path.rename(target);self.path.symlink_to(target)
        self.probe.side_effect=None
        self.assertNotEqual(self.post("/api/shelly-enrollment-preview",{"address":"192.168.10.23"})[0],200)
        self.assertTrue(self.path.is_symlink());self.assertEqual(target.read_bytes(),changed)

    def test_expired_proof_does_not_read_device_again(self):
        from types import SimpleNamespace
        payload=self.preview()
        deadline=int(payload["proof"].split(".")[0])
        with patch("JoHome.shelly_enrollment.time",SimpleNamespace(monotonic=lambda:deadline+1)):
            self.assertNotEqual(self.post("/api/shelly-enroll",payload)[0],200)
        self.assertEqual(self.probe.call_count,1)
        self.assertEqual(self.path.read_bytes(),self.original)

    def test_authorization_revoked_during_identity_check(self):
        payload=self.preview()
        def revoke(_):
            # Real logout expires the session while the device is being checked.
            self.post("/api/logout",{},token="a")
            return INFO
        self.probe.side_effect=revoke
        self.assertNotEqual(self.post("/api/shelly-enroll",payload)[0],200)
        self.assertEqual(self.path.read_bytes(),self.original)

    def test_full_registry_preserved(self):
        cfg={"version":1,"devices":[{"label":f"Device {i}","address":f"192.168.10.{i+30}","device_id":f"id-{i}","role":"general"} for i in range(16)]}
        raw=json.dumps(cfg).encode();self.path.write_bytes(raw)
        self.assertNotEqual(self.post("/api/shelly-enrollment-preview",{"address":"192.168.10.23"})[0],200)
        self.probe.assert_not_called();self.assertEqual(self.path.read_bytes(),raw)

    def test_logout_cannot_complete_between_final_authorization_and_replace(self):
        import os
        from concurrent.futures import ThreadPoolExecutor
        payload=self.preview()
        replacing=threading.Event();release=threading.Event();logout_entered=threading.Event()
        real_replace=os.replace
        real_post=server.Handler.do_POST
        def paused_replace(src,dst,*args,**kwargs):
            if dst=="registry.json":
                replacing.set()
                if not release.wait(5):raise RuntimeError("test release timeout")
            return real_replace(src,dst,*args,**kwargs)
        def observed_post(handler):
            if handler.path=="/api/logout":logout_entered.set()
            return real_post(handler)
        with patch("JoHome.shelly_enrollment.os.replace",side_effect=paused_replace),patch.object(server.Handler,"do_POST",observed_post),ThreadPoolExecutor(max_workers=2) as pool:
            admission=pool.submit(self.post,"/api/shelly-enroll",payload)
            try:
                self.assertTrue(replacing.wait(3))
                logout=pool.submit(self.post,"/api/logout",{})
                self.assertTrue(logout_entered.wait(3))
                # With the commit paused, the logout handler must wait at the
                # shared session lock; it may not finish ahead of replacement.
                from concurrent.futures import TimeoutError
                with self.assertRaises(TimeoutError):logout.result(timeout=0.25)
                self.assertEqual(self.path.read_bytes(),self.original)
            finally:release.set()
            self.assertEqual(admission.result(timeout=3)[0],200)
            self.assertEqual(logout.result(timeout=3)[0],200)
        self.assertNotEqual(self.path.read_bytes(),self.original)
        self.assertEqual(self.post("/api/shelly-enroll",payload)[0],401)
