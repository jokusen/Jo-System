# SPDX-License-Identifier: EUPL-1.2
"""Local-only Shelly discovery without real scans or device writes."""
import unittest,json,tempfile,threading,urllib.request,urllib.error,time
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from JoHome.web import server

CFG={"version":1,"devices":[{"label":"Known one","address":"192.168.10.21","device_id":"known-a","role":"general"},{"label":"Known unadvertised","address":"192.168.10.22","device_id":"known-b","role":"ble_gateway"}]}

def mdns(service,host,ip,port=80,kind="IPv4",name="Example"):
    return f"=;eth0;{kind};{name};{service};local;{host};{ip};{port};\"gen=3\""

class DiscoveryTests(unittest.TestCase):
    def test_deduplicates_ads_does_not_scan_unadvertised(self):
        from JoHome.shelly_discovery import discover
        ads={"_shelly._tcp":"\n".join([mdns("_shelly._tcp","shelly-known.local","192.168.10.21"),mdns("_shelly._tcp","shelly-candidate.local","192.168.10.23"),mdns("_shelly._tcp","outside.local","8.8.8.8"),mdns("_shelly._tcp","unexpected-subnet.local","192.168.11.23"),mdns("_shelly._tcp","bad-port.local","192.168.10.24",8080)]),"_http._tcp":"\n".join([mdns("_http._tcp","shelly-candidate.local","192.168.10.23"),mdns("_http._tcp","shelly-gen1.local","192.168.10.25"),mdns("_http._tcp","other-host.local","192.168.10.26"),mdns("_http._tcp","shelly-v6.local","fe80::1",kind="IPv6")])}
        with patch("JoHome.shelly_discovery._browse",side_effect=lambda service:ads[service]),patch("JoHome.shelly_discovery._probe",side_effect=lambda ip:{"device_id":"new-a","generation":3,"model":"EXAMPLE","firmware":"1.0"} if ip=="192.168.10.23" else {"device_id":None,"generation":1,"model":"OLD","firmware":"v1"}) as probe:
            r=discover(CFG)
        self.assertEqual(r["state"],"ok");self.assertEqual(r["known"],[{"label":"Known one","advertised":True},{"label":"Known unadvertised","advertised":False}]);self.assertEqual(r["candidate_count"],2);self.assertEqual([x["state"] for x in r["candidates"]],["candidate","legacy_candidate"]);self.assertEqual([x.args[0] for x in probe.call_args_list],["192.168.10.23","192.168.10.25"]);self.assertFalse(r["control_enabled"]);self.assertNotIn("new-a",json.dumps(r));self.assertNotIn("shelly-candidate.local",json.dumps(r))

    def test_manual_probe_requires_literal_in_existing_subnet(self):
        from JoHome.shelly_discovery import manual_probe
        with patch("JoHome.shelly_discovery._probe",return_value={"device_id":"known-b","generation":3,"model":"EXAMPLE","firmware":"1.0"}) as p:
            for addr in ('8.8.8.8','192.168.11.1','http://192.168.10.1','192.168.10.1:80','192.168.10.0','192.168.10.255','localhost','127.0.0.1'):
                with self.assertRaises(ValueError):manual_probe(CFG,addr)
            p.assert_not_called();r=manual_probe(CFG,'192.168.10.22');self.assertEqual(r['state'],'known');self.assertEqual(r['label'],'Known unadvertised');self.assertFalse(r['control_enabled']);p.assert_called_once_with('192.168.10.22')

    def test_same_identity_new_address_or_wrong_identity_not_auto_bound(self):
        from JoHome.shelly_discovery import manual_probe
        with patch("JoHome.shelly_discovery._probe",return_value={"device_id":"known-b","generation":3,"model":"EXAMPLE","firmware":"1.0"}):
            self.assertEqual(manual_probe(CFG,'192.168.10.23')['state'],'known_address_changed')
            self.assertEqual(manual_probe(CFG,'192.168.10.21')['state'],'identity_conflict')

    def test_unavailable_browse_distinct_and_no_probes(self):
        from JoHome.shelly_discovery import discover
        with patch("JoHome.shelly_discovery._browse",side_effect=OSError('unavailable')),patch("JoHome.shelly_discovery._probe") as p:
            r=discover(CFG);self.assertEqual(r['state'],'unavailable');self.assertTrue(all(x['advertised'] is None for x in r['known']));p.assert_not_called()

    def test_candidate_metadata_rejects_redirect_and_identity_mismatch(self):
        from JoHome.shelly_discovery import _verify_info
        first={'id':'demo','gen':3,'model':'EXAMPLE','ver':'1.0','mac':'PRIVATE'}
        self.assertEqual(_verify_info(first,first),{'device_id':'demo','generation':3,'model':'EXAMPLE','firmware':'1.0'})
        with self.assertRaises(ValueError):_verify_info(first,dict(first,id='wrong'))
        self.assertEqual(_verify_info({'type':'SHPLG-S','mac':'001122334455','fw':'old'},None)['generation'],1)

    def test_real_fixed_get_probe_and_redirect_fail_closed(self):
        import http.client
        from JoHome.shelly_discovery import manual_probe
        seen=[];redirect=[False]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                seen.append(self.path)
                if redirect[0]:self.send_response(302);self.send_header("Location","/rpc/Switch.Set?id=0&on=true");raw=b""
                else:
                    self.send_response(200);raw=json.dumps({"id":"demo-new","gen":3,"model":"EXAMPLE","ver":"1.0","mac":"PRIVATE-MAC"}).encode()
                self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        app=ThreadingHTTPServer(("127.0.0.1",0),Handler);t=threading.Thread(target=app.serve_forever,daemon=True);t.start();self.addCleanup(app.server_close);self.addCleanup(t.join,2);self.addCleanup(app.shutdown)
        real=http.client.HTTPConnection
        def connect(host,port,**kwargs):
            self.assertEqual((host,port),("192.168.10.23",80));return real("127.0.0.1",app.server_port,**kwargs)
        with patch("JoHome.shelly_discovery.HTTPConnection",side_effect=connect),patch("JoPower.shelly_local.HTTPConnection",side_effect=connect):
            result=manual_probe(CFG,"192.168.10.23");self.assertEqual(result["state"],"candidate");self.assertNotIn("demo-new",json.dumps(result));self.assertNotIn("PRIVATE-MAC",json.dumps(result));self.assertEqual(seen,["/shelly","/rpc/Shelly.GetDeviceInfo"])
            seen.clear();redirect[0]=True;self.assertEqual(manual_probe(CFG,"192.168.10.23")["state"],"unavailable");self.assertEqual(seen,["/shelly"])

    def test_protected_route_no_untrusted_query_or_post(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=Path(td)/'registry.json';cfg.write_text(json.dumps(CFG));cfg.chmod(0o600);app=server.AppServer(('127.0.0.1',0),server.Handler,{});t=threading.Thread(target=app.serve_forever,daemon=True);t.start();self.addCleanup(app.server_close);self.addCleanup(t.join,2);self.addCleanup(app.shutdown);app.sessions['test-token']=time.monotonic()+60;base=f'http://127.0.0.1:{app.server_port}'
            def req(path,auth=True,method='GET'):
                return urllib.request.urlopen(urllib.request.Request(base+path,method=method,headers={'Cookie':'johome_session=test-token'} if auth else {}))
            with patch.object(server,'SHELLY_DEVICE_CONFIG',cfg),patch.object(server,'discover_shelly_devices',return_value={'state':'ok'},create=True) as scan,patch.object(server,'probe_shelly_device',return_value={'state':'known'},create=True) as probe:
                for path,auth,method,code in (('/api/shelly-discovery',False,'GET',401),('/api/shelly-discovery?address=192.168.10.22',True,'GET',400),('/api/shelly-discovery',True,'POST',405),('/api/shelly-device-probe?address=192.168.10.22&rpc=Switch.Set',True,'GET',400),('/api/shelly-device-probe?address=192.168.10.22',False,'GET',401),('/api/shelly-device-probe?address=192.168.10.22',True,'HEAD',405)):
                    with self.assertRaises(urllib.error.HTTPError) as err:req(path,auth,method)
                    self.assertEqual(err.exception.code,code);err.exception.close()
                scan.assert_not_called();probe.assert_not_called()
                with req('/api/shelly-discovery') as r:self.assertEqual(json.load(r)['state'],'ok');self.assertEqual(r.headers['Cache-Control'],'no-store')
                with req('/api/shelly-device-probe?address=192.168.10.22') as r:self.assertEqual(json.load(r)['state'],'known')
                scan.assert_called_once_with(CFG);probe.assert_called_once_with(CFG,'192.168.10.22')
