# SPDX-License-Identifier: EUPL-1.2
#!/usr/bin/env python3
"""Offline + local HTTP security tests for JoHome web app."""
import hashlib
import tempfile
from pathlib import Path
from contextlib import contextmanager
import os
import time
import shutil
import ssl
import subprocess
import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch
from JoHome.web import server


class AppTests(unittest.TestCase):
    def test_endpoint_whitelist(self):
        with self.assertRaisesRegex(RuntimeError, "nicht zugelassen"):
            server.joenergy_get("/api/vehicles/delete")

    def test_overview_filters_unvalidated_measurements(self):
        raw = {
            "as_of":"2026-10-13T08:00:00+00:00",
            "readings":{
                "house":{"available":True,"online":True,"fresh":True,"power_w":123.0,"calibration_valid":False},
                "ev":{"available":True,"online":True,"fresh":False,"power_w":42.0},
            },
            "solar":{"available":False,"fresh":False,"ac_power_w":999},
        }
        with patch.object(server,"joenergy_get",return_value=raw):
            result = server.snapshot("/api/overview")
        self.assertIsNone(result["readings"]["house"]["power_w"])
        self.assertIsNone(result["pv"]["ac_power_w"])
        self.assertIsNone(result["readings"]["lab"]["power_w"])

    def test_overview_rejects_stale_or_contradictory_source_timestamps(self):
        from datetime import datetime,timezone,timedelta
        now=datetime.now(timezone.utc)
        valid={"available":True,"online":True,"fresh":True,"calibration_valid":True,"power_w":0,
               "observed_at":(now-timedelta(seconds=5)).isoformat(),"age_seconds":5,"clock_skew":False}
        solar={"available":True,"online":True,"fresh":False,"clock_skew":False,"last_sample_ac_power_w":0,
               "observed_at":(now-timedelta(seconds=300)).isoformat(),"age_seconds":300}
        raw={"as_of":now.isoformat(),"readings":{"house":valid},"solar":solar}
        with patch.object(server,"joenergy_get",return_value=raw):
            result=server.snapshot("/api/overview")
        self.assertEqual(result["readings"]["house"]["power_w"],0)
        self.assertEqual(result["pv"]["last_sample_ac_power_w"],0)
        self.assertFalse(result["pv"]["fresh"])
        for bad in (dict(valid,observed_at=(now-timedelta(seconds=90)).isoformat(),age_seconds=90),
                    dict(valid,observed_at=(now+timedelta(seconds=5)).isoformat(),age_seconds=0),
                    dict(valid,age_seconds=0),dict(valid,clock_skew="false"),
                    dict(valid,record_hash_valid=False),dict(valid,source_binding_valid=False)):
            with self.subTest(bad=bad),patch.object(server,"joenergy_get",return_value=dict(raw,readings={"house":bad})):
                result=server.snapshot("/api/overview")["readings"]["house"]
                self.assertIsNone(result["power_w"])
                self.assertFalse(result["fresh"])
        for bad in (dict(solar,observed_at=(now-timedelta(seconds=931)).isoformat(),age_seconds=300),
                    dict(solar,observed_at=(now+timedelta(seconds=1)).isoformat(),age_seconds=0),
                    dict(solar,fresh="false"),dict(solar,age_seconds=1),dict(solar,clock_skew="false")):
            with self.subTest(bad=bad),patch.object(server,"joenergy_get",return_value=dict(raw,solar=bad)):
                self.assertIsNone(server.snapshot("/api/overview")["pv"]["last_sample_ac_power_w"])
        with patch.object(server,"joenergy_get",return_value=dict(raw,as_of=(now-timedelta(seconds=61)).isoformat())):
            result=server.snapshot("/api/overview")
            self.assertIsNone(result["readings"]["house"]["power_w"])
            self.assertIsNone(result["pv"]["last_sample_ac_power_w"])

    def test_solar_missing_does_not_become_zero(self):
        with patch.object(server,"joenergy_get",return_value={"generation_kwh":None,"sample_count":0}):
            result = server.snapshot("/api/solar")
        self.assertIsNone(result["generation_kwh"])

    def test_heating_drops_unfresh_registers(self):
        data={"source":{"fresh":True},"registers":[
            {"unit":33,"fc":4,"label":"Vorlauf","value":34.5,"fresh":True},
            {"unit":33,"fc":4,"label":"Rücklauf","value":29.4,"fresh":False},
            {"unit":33,"fc":3,"label":"Warmwasserspeicher","value":50.0,"fresh":True},
        ]}
        with patch.object(server,"joenergy_get",return_value=data),patch.object(server,"HEATING_UNIT",33):
            result=server.snapshot("/api/heating")
        self.assertEqual([r["label"] for r in result["temperatures"]],["Vorlauf"])

    def test_password_hash(self):
        salt=b"1234567890123456"
        cfg={"salt":salt.hex(),"hash":hashlib.scrypt(b"strong test password",
            salt=salt,n=2**14,r=8,p=1).hex()}
        self.assertTrue(server.valid_password(cfg,"strong test password"))
        self.assertFalse(server.valid_password(cfg,"wrong password"))

    def test_manifest_installs_as_johome(self):
        manifest=json.loads((server.STATIC/"manifest.webmanifest").read_text())
        self.assertEqual(manifest["display"],"standalone")
        self.assertEqual(manifest["short_name"],"JoHome")
        self.assertTrue((server.STATIC/"icon-192.png").is_file())
        self.assertTrue((server.STATIC/"icon-512.png").is_file())

    def test_http_requires_login_then_cookie(self):
        salt=b"1234567890123456"
        cfg={"salt":salt.hex(),"hash":hashlib.scrypt(b"strong test password",
            salt=salt,n=2**14,r=8,p=1).hex()}
        httpd=server.AppServer(("127.0.0.1",0),server.Handler,cfg)
        t=threading.Thread(target=httpd.serve_forever,daemon=True)
        t.start()
        base="http://127.0.0.1:"+str(httpd.server_address[1])
        try:
            with urllib.request.urlopen(base+"/api/me") as resp:
                self.assertFalse(json.load(resp)["authenticated"])
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(base+"/api/overview")
            self.assertEqual(raised.exception.code,401)
            raised.exception.close()
            for path in ("/api/recovery", "/api/pc-power"):
                with self.assertRaises(urllib.error.HTTPError) as unauth:
                    urllib.request.urlopen(base + path)
                self.assertEqual(unauth.exception.code, 401)
                unauth.exception.close()
            req=urllib.request.Request(base+"/api/login",method="POST",
                headers={"Content-Type":"application/json","Origin":base},
                data=json.dumps({"password":"strong test password"}).encode())
            with urllib.request.urlopen(req) as resp:
                cookies=resp.headers.get_all("Set-Cookie")
                self.assertTrue(any("HttpOnly" in c and "Secure" in c and "SameSite=Strict" in c for c in cookies))
            token=cookies[0].split(";",1)[0]
            with patch.object(server,"snapshot",return_value={"test":"ok"}):
                req=urllib.request.Request(base+"/api/overview",headers={"Cookie":token})
                with urllib.request.urlopen(req) as resp:
                    self.assertEqual(json.load(resp),{"test":"ok"})
                for path in ("/api/recovery", "/api/pc-power"):
                    req=urllib.request.Request(base + path, headers={"Cookie":token})
                    with urllib.request.urlopen(req) as resp:
                        self.assertEqual(json.load(resp),{"test":"ok"})
            req=urllib.request.Request(base+"/api/login",method="POST",
                headers={"Content-Type":"application/json","Origin":"https://attacker.invalid"},
                data=b'{"password":"strong test password"}')
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(req)
            self.assertEqual(raised.exception.code,403)
            raised.exception.close()
            req=urllib.request.Request(base+"/api/control",method="POST",
                headers={"Origin":base},data=b'{}')
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(req)
            self.assertEqual(raised.exception.code,405)
            raised.exception.close()
        finally:
            httpd.shutdown();httpd.server_close();t.join(timeout=2)



class PortableSecurityTests(unittest.TestCase):
    @contextmanager
    def server_instance(self, cfg=None, **options):
        salt=b"1234567890123456"
        cfg=cfg or {"salt":salt.hex(),"hash":hashlib.scrypt(
            b"strong test password",salt=salt,n=2**14,r=8,p=1).hex()}
        app=server.AppServer(("127.0.0.1",0),server.Handler,cfg,**options)
        thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
        base=f"http://127.0.0.1:{app.server_port}"
        try: yield app,base
        finally: app.shutdown();app.server_close();thread.join(timeout=2)

    @staticmethod
    def login(base, origin=None, password="strong test password"):
        return urllib.request.urlopen(urllib.request.Request(base+"/api/login",method="POST",
            headers={"Content-Type":"application/json","Origin":origin or base},
            data=json.dumps({"password":password}).encode()))

    def test_authenticated_local_history_uses_existing_archive_without_cloud(self):
        import sqlite3
        from datetime import datetime,timezone
        now=int(time.time())
        def iso(t): return datetime.fromtimestamp(t,timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"history.sqlite3"
            stamp=now-120
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)")
                local={"schema":"joenergy-room-local-v1","state":"partial",
                       "recorded_at":iso(stamp),"local_polled_at":iso(stamp),
                       "sample_age_confirmed":False,"physical_sensor_at":None,
                       "rooms":{"wohnzimmer":{"online":True,"quality":"gateway_recent_unverified",
                                "gateway_received_at":iso(stamp-5),"temperature_c":0,
                                "physical_sample_at":None,"physical_sample_fresh":False}}}
                cloud={"schema":"joenergy-room-cloud-v1","state":"cloud_ok_age_unverified",
                       "cloud_polled_at":iso(stamp),"rooms":{"wohnzimmer":{"online":True,"temperature_c":22}}}
                db.execute("INSERT INTO samples VALUES (?,?)",(stamp,json.dumps({"room_climate":cloud,"room_climate_local":local})))
            before=path.read_bytes()
            with self.server_instance() as (_,base),patch.object(server,"HISTORY_DB",path),patch.object(server,"HEATING_KEY","7"),patch.object(server,"ROOM_HISTORY_SOURCE","local"),patch.object(server,"joenergy_get",side_effect=AssertionError("no cloud or energy request")):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base+"/api/temperature-history?range=6h")
                self.assertEqual(error.exception.code,401);error.exception.close()
                with self.login(base) as result: cookie=result.headers["Set-Cookie"].split(";",1)[0]
                req=urllib.request.Request(base+"/api/temperature-history?range=6h",headers={"Cookie":cookie})
                with urllib.request.urlopen(req) as result: data=json.load(result)
                self.assertEqual(data["rooms_time_basis"],"local_gateway_receipt")
                self.assertEqual(data["series"]["wohnzimmer"],[[stamp-5,0]])
                self.assertIsNone(data["rooms_physical_sensor_at"])
                for query, basis, point in (("range=6h&source=cloud","cloud_poll",[stamp,22]),
                                            ("source=local&range=6h","local_gateway_receipt",[stamp-5,0])):
                    req=urllib.request.Request(base+"/api/temperature-history?"+query,headers={"Cookie":cookie})
                    with urllib.request.urlopen(req) as result: selected=json.load(result)
                    self.assertEqual(selected["rooms_time_basis"],basis)
                    self.assertEqual(selected["series"]["wohnzimmer"],[point])
                for query in ("range=6h&source=unknown","range=6h&source=local&source=cloud",
                              "range=6h&range=24h","source=../local","range=6h&unexpected=local","source="):
                    with self.subTest(query=query),self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(urllib.request.Request(base+"/api/temperature-history?"+query,headers={"Cookie":cookie}))
                    self.assertEqual(error.exception.code,400);error.exception.close()
            self.assertEqual(path.read_bytes(),before)

    def test_bad_freshness_and_calibration(self):
        for reading in ({"online":"false","fresh":"false","available":True,"power_w":100,
                         "calibration_valid":True},
                        {"online":True,"fresh":True,"available":True,"power_w":100}):
            with self.subTest(reading=reading),patch.object(server,"joenergy_get",return_value={
                "readings":{"house":reading}}):
                result=server.snapshot("/api/overview")["readings"]["house"]
                self.assertIsNone(result["power_w"])
                self.assertFalse(all(result[k] for k in ("online","fresh","available","calibration_valid")))

    def test_valid_true_zero_is_not_missing(self):
        now=server.datetime.now(server.timezone.utc).isoformat()
        reading={"online":True,"fresh":True,"available":True,"power_w":0,"calibration_valid":True,"observed_at":now,"age_seconds":0}
        with patch.object(server,"joenergy_get",return_value={"as_of":now,"readings":{"house":reading}}):
            self.assertEqual(server.snapshot("/api/overview")["readings"]["house"]["power_w"],0)

    def test_rebinding_loopback(self):
        with self.server_instance() as (_,base):
            for host in ("attacker.invalid","localhost","127.0.0.1:7777"):
                req=urllib.request.Request(base+"/api/me",headers={"Host":host})
                with self.assertRaises(urllib.error.HTTPError) as err: urllib.request.urlopen(req)
                self.assertEqual(err.exception.code,403);err.exception.close()

    def test_nonloopback_rejected(self):
        with self.assertRaises(ValueError):
            server.AppServer(("0.0.0.0",0),server.Handler,{})

    def test_session_server_local_and_logout(self):
        with self.server_instance() as (first,base),self.server_instance() as (second,other):
            with self.login(base) as result:
                token=result.headers["Set-Cookie"].split(";",1)[0]
            hdr={"Cookie":token}
            with urllib.request.urlopen(urllib.request.Request(other+"/api/me",headers=hdr)) as result:
                self.assertFalse(json.load(result)["authenticated"])
            with urllib.request.urlopen(urllib.request.Request(base+"/api/me",headers=hdr)) as result:
                self.assertTrue(json.load(result)["authenticated"])
            with urllib.request.urlopen(urllib.request.Request(base+"/api/logout",method="POST",
                         headers={**hdr,"Origin":base})) as result:
                self.assertIn("Max-Age=0",result.headers["Set-Cookie"])
            with urllib.request.urlopen(urllib.request.Request(base+"/api/me",headers=hdr)) as result:
                self.assertFalse(json.load(result)["authenticated"])

    def test_all_supported_unicode_passwords_can_log_in(self):
        for password in ("😀"*256, "\x01"*256):
            salt=b"1234567890123456"
            cfg={"salt":salt.hex(),"hash":hashlib.scrypt(password.encode(),salt=salt,n=2**14,r=8,p=1).hex()}
            self.assertTrue(server.valid_password(cfg,password))
            with self.server_instance(cfg=cfg) as (_,base):
                for ensure_ascii in (True,False):
                    req=urllib.request.Request(base+"/api/login",method="POST",
                        headers={"Origin":base,"Content-Type":"application/json"},
                        data=json.dumps({"password":password},ensure_ascii=ensure_ascii).encode())
                    with urllib.request.urlopen(req) as response:
                        self.assertTrue(json.load(response)["ok"])

    def test_rate_limit(self):
        with self.server_instance() as (_,base):
            for code in [401]*8+[429]:
                with self.assertRaises(urllib.error.HTTPError) as err:
                    self.login(base,password="wrong password")
                self.assertEqual(err.exception.code,code);err.exception.close()

    def test_unknown_sources_never_fabricate_measurements(self):
        with self.server_instance() as (_,base),patch.object(server,"JOENERGY_TOKEN",None):
            with self.login(base) as result: token=result.headers["Set-Cookie"].split(";",1)[0]
            for path in ("/api/climate","/api/recovery","/api/heating-control","/api/pc-power","/api/overview","/api/temperature-history"):
                with self.assertRaises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(urllib.request.Request(base+path,headers={"Cookie":token}))
                self.assertEqual(err.exception.code,503);err.exception.close()

    def test_jodata_public_report_writer_contract(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            # Synthetic data only, JoData's actual public report reader.
            (root/"dauerbetrieb.json").write_text(json.dumps({"updated":server.datetime.now().astimezone().isoformat(),
                 "jobs":[{"name":"nvme-reserve","state":"DONE","last_finished":int(time.time()),
                          "progress":{"available_bytes":123456789,"normal_gib":20}}]}))
            (root/"dauerbetrieb.json").chmod(0o600)
            with patch.object(server,"REPORTS_ROOT",root),self.server_instance() as (_,base):
                with self.login(base) as result: token=result.headers["Set-Cookie"].split(";",1)[0]
                with urllib.request.urlopen(urllib.request.Request(base+"/api/jodata",headers={"Cookie":token})) as result:
                    data=json.load(result)
                self.assertEqual(data["storage"]["free_bytes"],123456789)
                self.assertTrue(data["storage"]["fresh"])
                self.assertEqual(data["jobs"]["total"],1)

    def test_private_secret_mode_and_no_symlink(self):
        if os.name!="posix":self.skipTest("POSIX only")
        with tempfile.TemporaryDirectory() as d:
            key=Path(d)/"key";key.write_text("test-only");key.chmod(0o644)
            with self.assertRaises(RuntimeError):server._read_private(key,1024)
            key.chmod(0o600);self.assertEqual(server._read_private(key,1024),b"test-only")
            link=Path(d)/"link";link.symlink_to(key)
            with self.assertRaises(RuntimeError):server._read_private(link,1024)

    def test_actual_loopback_source_and_allowlisted_route(self):
        class Source(server.BaseHTTPRequestHandler):
            calls=[]
            def do_GET(self):
                self.calls.append((self.path,self.headers.get("Authorization")))
                now=server.datetime.now(server.timezone.utc).isoformat()
                body=json.dumps({"as_of":now,"readings":{"house":{"available":True,"online":True,
                    "fresh":True,"calibration_valid":True,"power_w":123,"observed_at":now,"age_seconds":0}},
                    "solar":{"online":True,"fresh":True,"available":True,"ac_power_w":0,"observed_at":now,"age_seconds":0}}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
            def log_message(self,*args):pass
        httpd=server.ThreadingHTTPServer(("127.0.0.1",0),Source)
        thread=threading.Thread(target=httpd.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory() as d:
                key=Path(d)/"token";key.write_text("a"*32);key.chmod(0o600)
                with patch.object(server,"JOENERGY_TOKEN",key),patch.object(server,"JOENERGY",f"http://127.0.0.1:{httpd.server_port}"),self.server_instance() as (_,base):
                    with self.login(base) as result: token=result.headers["Set-Cookie"].split(";",1)[0]
                    with urllib.request.urlopen(urllib.request.Request(base+"/api/overview",headers={"Cookie":token})) as result:
                        data=json.load(result)
                    self.assertEqual(data["readings"]["house"]["power_w"],123)
                    self.assertEqual(data["pv"]["ac_power_w"],0)
                    self.assertEqual(Source.calls,[("/api/status","Bearer "+"a"*32)])
        finally:httpd.shutdown();httpd.server_close();thread.join()

    def test_redirect_denied(self):
        class Redirect(server.BaseHTTPRequestHandler):
            calls=[]
            def do_GET(self):
                self.calls.append(self.path)
                self.send_response(302);self.send_header("Location","/not-allowed");self.end_headers()
            def log_message(self,*args):pass
        httpd=server.ThreadingHTTPServer(("127.0.0.1",0),Redirect)
        thread=threading.Thread(target=httpd.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory() as d:
                key=Path(d)/"token";key.write_text("a"*32);key.chmod(0o600)
                with patch.object(server,"JOENERGY_TOKEN",key),patch.object(server,"JOENERGY",f"http://127.0.0.1:{httpd.server_port}"):
                    with self.assertRaises(RuntimeError):server.joenergy_get("/api/status")
            self.assertEqual(Redirect.calls,["/api/status"])
        finally:httpd.shutdown();httpd.server_close();thread.join()

    def test_tls_missing_key_fails_closed(self):
        with patch.object(server,"TLS_CERT",None),patch.object(server,"TLS_KEY",None):
            with self.assertRaises(RuntimeError): server.lan_tls_context()

    @unittest.skipUnless(shutil.which("openssl"),"openssl required for ephemeral TLS test")
    def test_tls_origin_and_cookie_policy(self):
        with tempfile.TemporaryDirectory() as d:
            cert=Path(d)/"cert.pem"; key=Path(d)/"key.pem"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes",
                "-subj","/CN=localhost","-addext","subjectAltName=DNS:localhost,IP:127.0.0.1",
                "-days","1","-keyout",str(key),"-out",str(cert)],check=True,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            key.chmod(0o600)
            with patch.object(server,"TLS_CERT",cert),patch.object(server,"TLS_KEY",key):
                context=server.lan_tls_context()
            client=ssl.create_default_context(cafile=str(cert))
            with self.server_instance(tls_context=context) as (_,base):
                base=base.replace("http:","https:")
                req=urllib.request.Request(base+"/api/login",method="POST",
                    headers={"Origin":base.replace("https:","http:"),"Content-Type":"application/json"},
                    data=b'{"password":"strong test password"}')
                with self.assertRaises(urllib.error.HTTPError) as err:urllib.request.urlopen(req,context=client)
                self.assertEqual(err.exception.code,403);err.exception.close()
                req=urllib.request.Request(base+"/api/login",method="POST",
                    headers={"Origin":base,"Content-Type":"application/json"},
                    data=b'{"password":"strong test password"}')
                with urllib.request.urlopen(req,context=client) as response:
                    self.assertIn("Secure",response.headers["Set-Cookie"])
                    self.assertIn("HttpOnly",response.headers["Set-Cookie"])
                    self.assertIn("SameSite=Strict",response.headers["Set-Cookie"])

    def test_legacy_development_routes_remain_absent(self):
        with self.server_instance() as (_,base):
            for path in ("/api/jotasks","/api/jocontrol/planner"):
                with self.assertRaises(urllib.error.HTTPError) as err: urllib.request.urlopen(base+path)
                self.assertEqual(err.exception.code,404);err.exception.close()

if __name__ == "__main__":
    unittest.main()
