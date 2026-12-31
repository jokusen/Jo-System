# SPDX-License-Identifier: EUPL-1.2
"""Synthetic local BLE receipt / dashboard contract; no physical gateway."""
import base64
from datetime import datetime, timezone
import json
import hashlib
import threading
import urllib.request
import urllib.error
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from JoHome.web import server
from JoHome.web.climate import ClimateSource
from JoHome import shelly_relay

NOW=1800000000
MAC_A="02:00:00:00:00:01"
MAC_B="02:00:00:00:00:02"
HOST_A="10.1.2.3"
HOST_B="10.1.2.4"
CONFIG={"version":1,"gateways":[HOST_A,HOST_B],"sensors":[
    {"label":"Test room","mac":MAC_A,"outdoor":False},
    {"label":"Test outside","mac":MAC_B,"outdoor":True},
]}

def payload(temp=21):
    return base64.b64encode(bytes((0x40,0x01,90,0x2e,42,0x45))+
                            int(temp*10).to_bytes(2,"little",signed=True)).decode()

def page(*items,now=NOW):
    devices=[{mac:{"last_seen":seen,"sdata":{"fcd2":encoded}}} for mac,seen,encoded in items]
    return {"ts":now,"devices":devices,"offset":0,"total":len(devices),"count":len(devices)}

class ClimateRouteTests(unittest.TestCase):
    def setUp(self):
        cache=patch.object(server,"CLIMATE_SOURCE",ClimateSource());cache.start();self.addCleanup(cache.stop)
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config=Path(self.temp.name)/"local.json"
        self.config.write_text(json.dumps(CONFIG));self.config.chmod(0o600)
        # Exposed route uses actual public capture/inventory and synthetic gateway HTTP responses.
        self.gateway_patcher=patch.object(shelly_relay,"_gateway_read")
        self.gateway=self.gateway_patcher.start();self.addCleanup(self.gateway_patcher.stop)

    def test_partial_gateway_retains_valid_room_and_no_identifiers(self):
        self.gateway.side_effect=[page((MAC_A,NOW-5,payload(21))),OSError("offline")]
        with patch.object(server,"RELAY_CONFIG",self.config,create=True),patch("time.time",return_value=NOW):
            data=server.snapshot("/api/climate")
        self.assertEqual(data["source"],"shelly_local_ble_relay")
        self.assertEqual(data["state"],"partial")
        r=data["readings"]
        self.assertEqual(r[0]["label"],"Test room")
        self.assertEqual(r[0]["temperature_c"],21)
        self.assertEqual(r[0]["gateway_age_seconds"],5)
        self.assertIsNone(r[1]["temperature_c"])
        self.assertFalse(r[0]["physical_sample_time_verified"])
        self.assertFalse(r[0]["identity_verified"])
        self.assertNotIn(MAC_A,json.dumps(data));self.assertNotIn(HOST_A,json.dumps(data))
        self.assertEqual(self.gateway.call_count,2)

    def test_cached_receipt_rechecks_age_and_does_not_poll_unnecessarily(self):
        self.gateway.side_effect=[page((MAC_A,NOW-599,payload(20))),page()]
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW),patch("time.monotonic",return_value=100):
            first=server.snapshot("/api/climate")
        self.assertEqual(first["readings"][0]["temperature_c"],20)
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW+2),patch("time.monotonic",return_value=102):
            second=server.snapshot("/api/climate")
        self.assertEqual(self.gateway.call_count,2)
        self.assertEqual(second["readings"][0]["gateway_age_seconds"],601)
        self.assertIsNone(second["readings"][0]["temperature_c"])
        self.assertEqual(second["readings"][0]["status_quality"],"gateway_stale")

    def test_skewed_gateway_age_propagates_through_api_and_cache(self):
        self.gateway.side_effect=[page((MAC_A,NOW-479,payload(20)),now=NOW+120),page()]
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW),patch("time.monotonic",return_value=100):
            first=server.snapshot("/api/climate")
        self.assertEqual(first["readings"][0]["gateway_age_seconds"],599)
        self.assertEqual(first["readings"][0]["temperature_c"],20)
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW+2),patch("time.monotonic",return_value=102):
            second=server.snapshot("/api/climate")
        self.assertEqual(self.gateway.call_count,2)
        self.assertEqual(second["readings"][0]["gateway_age_seconds"],601)
        self.assertIsNone(second["readings"][0]["temperature_c"])
        self.assertEqual(second["readings"][0]["status_quality"],"gateway_stale")
        self.assertIsNone(second["readings"][0]["physical_sample_at"])

    def test_conflicts_and_malformed_newer_receipt_never_show_old_value(self):
        for other in (payload(22),"invalid-base64"):
            with self.subTest(other=other):
                self.gateway.reset_mock()
                self.gateway.side_effect=[page((MAC_A,NOW-5,payload(21))),page((MAC_A,NOW-5,other))]
                with patch.object(server,"CLIMATE_SOURCE",ClimateSource()),patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW):
                    data=server.snapshot("/api/climate")
                self.assertIsNone(data["readings"][0]["temperature_c"])
                self.assertIn(data["readings"][0]["status_quality"],("conflict","decode_rejected"))

    def test_cache_expiry_changed_config_and_clock_step(self):
        self.gateway.side_effect=[page((MAC_A,NOW,payload(21))),page()]
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW),patch("time.monotonic",return_value=100):
            self.assertEqual(server.snapshot("/api/climate")["readings"][0]["temperature_c"],21)
        self.gateway.side_effect=[page((MAC_A,NOW+30,payload(22)),now=NOW+30),page(now=NOW+30)]
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW+30),patch("time.monotonic",return_value=130):
            self.assertEqual(server.snapshot("/api/climate")["readings"][0]["temperature_c"],22)
        self.gateway.side_effect=[page((MAC_A,NOW+29,payload(23)),now=NOW+29),page(now=NOW+29)]
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW+29),patch("time.monotonic",return_value=131):
            self.assertEqual(server.snapshot("/api/climate")["readings"][0]["temperature_c"],23)
        changed={**CONFIG,"sensors":[{**CONFIG["sensors"][0],"label":"New room"},CONFIG["sensors"][1]]}
        self.config.write_text(json.dumps(changed))
        self.gateway.side_effect=[page((MAC_A,NOW+29,payload(24)),now=NOW+29),page(now=NOW+29)]
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW+29),patch("time.monotonic",return_value=132):
            result=server.snapshot("/api/climate")
        self.assertEqual(result["readings"][0]["temperature_c"],24)
        self.assertEqual(result["readings"][0]["label"],"New room")
        self.assertEqual(self.gateway.call_count,8)

    def test_total_gateway_failure_distinguishes_unavailable(self):
        self.gateway.side_effect=[OSError("offline"),ValueError("invalid")]
        with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW):
            data=server.snapshot("/api/climate")
        self.assertEqual(data["state"],"gateways_unavailable")
        self.assertEqual(data["gateways_valid"],0)
        self.assertTrue(all(r["temperature_c"] is None for r in data["readings"]))

    def test_duplicate_label_fails_before_network(self):
        self.config.write_text(json.dumps({**CONFIG,"sensors":[CONFIG["sensors"][0],{**CONFIG["sensors"][1],"label":"test ROOM"}]}))
        with patch.object(server,"RELAY_CONFIG",self.config):
            with self.assertRaises(RuntimeError):server.snapshot("/api/climate")
        self.gateway.assert_not_called()

    def test_authenticated_http_route_and_no_unauthenticated_poll(self):
        salt=b"1234567890123456"
        cfg={"salt":salt.hex(),"hash":hashlib.scrypt(b"synthetic password",salt=salt,n=2**14,r=8,p=1).hex()}
        app=server.AppServer(("127.0.0.1",0),server.Handler,cfg)
        thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
        base=f"http://127.0.0.1:{app.server_port}"
        self.gateway.side_effect=[page((MAC_A,NOW-5,payload(21))),page()]
        try:
            with patch.object(server,"RELAY_CONFIG",self.config),patch("time.time",return_value=NOW):
                with self.assertRaises(urllib.error.HTTPError) as err:urllib.request.urlopen(base+"/api/climate")
                self.assertEqual(err.exception.code,401);err.exception.close()
                self.gateway.assert_not_called()
                login=urllib.request.Request(base+"/api/login",method="POST",
                    headers={"Origin":base,"Content-Type":"application/json"},
                    data=b'{"password":"synthetic password"}')
                with urllib.request.urlopen(login) as result:cookie=result.headers["Set-Cookie"].split(";",1)[0]
                req=urllib.request.Request(base+"/api/climate",headers={"Cookie":cookie})
                with urllib.request.urlopen(req) as result:
                    data=json.load(result)
                self.assertEqual(data["readings"][0]["temperature_c"],21)
                self.assertEqual(self.gateway.call_count,2)
        finally:app.shutdown();app.server_close();thread.join()

    def test_invalid_config_never_calls_gateway(self):
        self.config.write_text(json.dumps({**CONFIG,"gateways":["8.8.8.8"]}))
        with patch.object(server,"RELAY_CONFIG",self.config,create=True),patch("time.time",return_value=NOW):
            with self.assertRaises(RuntimeError):server.snapshot("/api/climate")
        self.gateway.assert_not_called()

    def test_insecure_config_never_calls_gateway(self):
        self.config.chmod(0o644)
        with patch.object(server,"RELAY_CONFIG",self.config,create=True):
            with self.assertRaises(RuntimeError):server.snapshot("/api/climate")
        self.gateway.assert_not_called()

    def test_unconfigured_never_calls_gateway(self):
        with patch.object(server,"RELAY_CONFIG",None,create=True):
            with self.assertRaises(RuntimeError):server.snapshot("/api/climate")
        self.gateway.assert_not_called()

if __name__=="__main__":unittest.main()
