import json
import tempfile
import unittest
from pathlib import Path
from JoLight.hue_ambient import (
    HueBridgeClient, HueBridgeError, HueRestoreError, HueConfig, HueConfigStore,
    preferred_room, summarize_hue_snapshot, full_brightness_hue_target,
)

class FakeResponse:
    def __init__(self, payload): self.payload=payload
    def raise_for_status(self): return None
    def json(self): return self.payload

class FakeSession:
    def __init__(self, payloads, bridge_id="synthetic-bridge"):
        self.payloads=list(payloads); self.calls=[]; self.config_calls=[]; self.bridge_id=bridge_id
    def request(self, method, url, json=None, timeout=None):
        if method=="GET" and url.endswith("/config"):
            self.config_calls.append(url)
            return FakeResponse({"name":"Synthetic bridge", "bridgeid":self.bridge_id})
        self.calls.append((method,url,json,timeout))
        return FakeResponse(self.payloads.pop(0))

class HueBridgeTests(unittest.TestCase):
    def test_config_roundtrip_keeps_key_outside_dataset_friendly_fields(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"hue.json"; store=HueConfigStore(path)
            config=HueConfig("127.0.0.1","synthetic-app-key","bridge",True,("1","2"))
            store.save(config); restored=store.load()
            self.assertEqual(restored,config)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["username"],"synthetic-app-key")
            states={"1":{"on":True,"bri":77},"2":{"on":False}}
            store.save_pending_restore(states)
            self.assertEqual(store.load_pending_restore(),states)
            store.save_last_restore(states)
            self.assertEqual(store.load_last_restore(),states)
            store.clear_pending_restore(); self.assertEqual(store.load_pending_restore(),{})


    def test_pairing_and_restore_use_local_api_and_one_color_mode(self):
        session=FakeSession([
            [{"success":{"username":"synthetic-key"}}],
            [{"success":{"/lights/1/state/on":True}}],
            [{"success":{"/lights/1/state/xy":[.2,.3]}}],
            [{"success":{"/lights/1/state/on":True,"/lights/1/state/bri":80}}],
            [{"success":{"/lights/1/state/on":True}}],
            {"1":{"name":"Synthetic ceiling","state":{"on":True,"bri":80,"xy":[.2,.3],"colormode":"xy","reachable":True}}},
            {"1":{"name":"Synthetic ceiling","state":{"on":True,"bri":80,"xy":[.2,.3],"colormode":"xy","reachable":True}}},
        ])
        client=HueBridgeClient("127.0.0.1",session=session,sleep_fn=lambda _:None)
        self.assertEqual(client.pair(local_operator_confirmed=True),"synthetic-key")
        client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed=True)
        report=client.restore_state({"1":{
            "on":True,"bri":80,"ct":300,"hue":111,"sat":222,"xy":[.2,.3],"colormode":"xy",
        }})
        self.assertTrue(report.success); self.assertTrue(report.verified)
        self.assertEqual(session.calls[0][0],"POST")
        self.assertEqual(session.calls[0][1],"http://127.0.0.1/api")
        self.assertEqual(report.verification_reads,2)
        restore_payload=session.calls[2][2]
        self.assertEqual(restore_payload["xy"],[.2,.3])
        self.assertNotIn("ct",restore_payload); self.assertNotIn("hue",restore_payload)


    def test_restore_retries_transient_failure_and_reports_verified_light(self):
        session=FakeSession([
            [{"error":{"description":"temporarily unavailable"}}],
            {"1":{"name":"Synthetic lamp 1","state":{"on":False,"bri":1,"reachable":True}}},
            [{"success":{"/lights/1/state/on":True}}],
            [{"success":{"/lights/1/state/on":True,"/lights/1/state/bri":77}}],
            [{"success":{"/lights/1/state/on":True}}],
            {"1":{"name":"Synthetic lamp 1","state":{"on":True,"bri":77,"reachable":True}}},
        ])
        client=HueBridgeClient("127.0.0.1","key",session=session,sleep_fn=lambda _:None)
        client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed=True)
        report=client.restore_state({"1":{"on":True,"bri":77}},max_attempts=3,verification_reads=1)
        self.assertTrue(report.success); self.assertEqual(report.attempts,2)
        self.assertEqual(report.restored_light_ids,("1",))


    def test_restore_failure_names_exact_light(self):
        session=FakeSession([
            [{"success":{"/lights/6/state/on":True}}],
            [{"success":{"/lights/6/state/on":True,"/lights/6/state/bri":77}}],
            [{"success":{"/lights/6/state/on":True}}],
            {"6":{"name":"Extended color light 6","state":{"on":False,"bri":1,"reachable":True}}},
        ])
        client=HueBridgeClient("127.0.0.1","key",session=session,sleep_fn=lambda _:None)
        client.authorize_control("synthetic-bridge", ("6",), local_operator_confirmed=True)
        with self.assertRaises(HueRestoreError) as raised:
            client.restore_state({"6":{"on":True,"bri":77}},max_attempts=1,verification_reads=1)
        self.assertIn("Extended color light 6",str(raised.exception))
        self.assertIn("6",raised.exception.report.failed_lights)
        self.assertFalse(raised.exception.report.verified)


    def test_restore_requires_two_delayed_confirmations_by_default(self):
        success=lambda key,value:[{"success":{**({"/lights/1/state/on":True} if key=="bri" else {}),f"/lights/1/state/{key}":value}}]
        state={"1":{"name":"Synthetic lamp 1","state":{"on":True,"bri":200,"reachable":True}}}
        session=FakeSession([success("on",True),success("bri",200),success("on",True),state,state])
        client=HueBridgeClient("127.0.0.1","key",session=session,sleep_fn=lambda _:None)
        client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed=True)
        report=client.restore_state({"1":{"on":True,"bri":200}},max_attempts=1)
        self.assertTrue(report.success)
        self.assertTrue(report.staged_restore)
        self.assertEqual(report.verification_reads,2)
        self.assertEqual(session.calls[0][2]["transitiontime"],0)


    def test_snapshot_summary_records_pretest_brightness_without_credentials(self):
        summary=summarize_hue_snapshot({
            "14":{"on":True,"bri":254},"15":{"on":True,"bri":127},"16":{"on":False,"bri":254},
        })
        self.assertEqual(summary["lights_on"],2)
        self.assertEqual(summary["lights_off"],1)
        self.assertEqual(summary["on_brightness_percent_max"],100.0)


    def test_finish_target_forces_every_selected_hue_light_on_at_full_brightness(self):
        target=full_brightness_hue_target({
            "1":{"on":False,"bri":12,"ct":300,"colormode":"ct"},
            "2":{"on":True,"bri":41,"xy":[.2,.3],"colormode":"xy"},
        })
        self.assertTrue(all(state["on"] for state in target.values()))
        self.assertTrue(all(state["bri"]==254 for state in target.values()))
        self.assertEqual(target["1"]["ct"],300)
        self.assertEqual(target["2"]["xy"],[.2,.3])


    def test_rooms_are_read_from_local_bridge_and_explicit_room_is_selected(self):
        session=FakeSession([{
            "1":{"name":"Test room A","type":"Room","lights":["7","8"]},
            "2":{"name":"Test room B","type":"Room","lights":["1","2","3","4","5","6"]},
            "3":{"name":"All lights","type":"LightGroup","lights":["1","2","3","4","5","6","7","8"]},
        }])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session)
        rooms=client.rooms(); chosen=preferred_room(rooms, room_id="2")
        self.assertEqual(len(rooms),2)
        self.assertEqual(chosen.name,"Test room B")
        self.assertEqual(chosen.light_ids,("1","2","3","4","5","6"))
        self.assertEqual(session.calls[0][1],"http://127.0.0.1/api/synthetic-key/groups")


    def test_persisted_room_wins_over_default_name(self):
        session=FakeSession([{
            "1":{"name":"Test room A","type":"Room","lights":["7","8"]},
            "2":{"name":"Test room B","type":"Room","lights":["1","2","3","4","5","6"]},
        }])
        rooms=HueBridgeClient("127.0.0.1","key",session=session).rooms()
        self.assertEqual(preferred_room(rooms,room_id="1").name,"Test room A")


    def test_default_is_read_only_pairing_and_writes_need_literal_approval(self):
        session=FakeSession([])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session)
        with self.assertRaises(HueBridgeError): client.set_light("1", percent=5)
        with self.assertRaises(HueBridgeError): client.pair(local_operator_confirmed="false")
        with self.assertRaises(HueBridgeError):
            client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed="false")
        self.assertEqual(session.calls, [])

    def test_selected_scope_and_bridge_identity_are_checked_before_writes(self):
        session=FakeSession([])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session)
        client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed=True)
        with self.assertRaises(HueBridgeError): client.set_light("2", percent=5)
        session.bridge_id="other-bridge"
        with self.assertRaises(HueBridgeError): client.set_light("1", percent=5)
        self.assertEqual(session.calls, [])

    def test_invalid_bridge_origin_or_credential_is_never_used(self):
        for host in ("https://user:pass@example.org", "8.8.8.8", "192.168.0.2/path"):
            with self.subTest(host=host), self.assertRaises(HueBridgeError):
                HueBridgeClient(host,"synthetic-key",session=FakeSession([]))
        with self.assertRaises(HueBridgeError):
            HueBridgeClient("127.0.0.1","key/../../groups/0",session=FakeSession([]))

    def test_restore_prevalidates_every_light_before_any_write(self):
        session=FakeSession([])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session)
        client.authorize_control("synthetic-bridge", ("1","2"), local_operator_confirmed=True)
        with self.assertRaises(HueBridgeError):
            client.restore_state({"1":{"on":True,"bri":80}, "2":{"on":"false"}})
        self.assertEqual(session.calls, [])

    def test_capture_does_not_silently_drop_missing_or_unreachable_lamp(self):
        for snapshot in ({"1":{"state":{"on":True,"bri":80,"reachable":True}}},
                         {"1":{"state":{"on":True,"reachable":True}},
                          "2":{"state":{"on":False,"reachable":"true"}}}):
            client=HueBridgeClient("127.0.0.1","synthetic-key",session=FakeSession([snapshot]))
            with self.assertRaises(HueBridgeError): client.capture_state(("1","2"))

    def test_config_and_restore_receipts_are_bound_to_private_selected_bridge(self):
        with tempfile.TemporaryDirectory() as td:
            store=HueConfigStore(Path(td)/"config.json")
            config=HueConfig("127.0.0.1","synthetic-key","synthetic-bridge",True,("1",))
            store.save(config)
            self.assertNotIn("synthetic-key",repr(config))
            store.save_pending_restore({"1":{"on":True,"bri":80}})
            store.save(HueConfig("127.0.0.1","synthetic-key","other-bridge",True,("1",)))
            with self.assertRaises(HueBridgeError): store.load_pending_restore()

    def test_ssdp_discovery_uses_reported_local_sender_not_foreign_location(self):
        import socket
        from JoLight.hue_ambient import discover_hue_bridges
        replies = [
            (b"HTTP/1.1 200 OK\r\nhue-bridgeid: synthetic-one\r\nLOCATION: http://192.168.10.3/description.xml\r\n\r\n",
             ("192.168.10.3",1900)),
            (b"HTTP/1.1 200 OK\r\nhue-bridgeid: synthetic-two\r\nLOCATION: http://8.8.8.8/\r\n\r\n",
             ("192.168.10.4",1900)),
        ]
        class Socket:
            def settimeout(self, value): pass
            def sendto(self, data, dest): self.dest=dest
            def recvfrom(self, size):
                if not replies: raise socket.timeout()
                return replies.pop(0)
            def close(self): self.closed=True
        fake = Socket()
        result = discover_hue_bridges(socket_factory=lambda *args: fake)
        self.assertEqual([(x.host,x.bridge_id) for x in result],
                         [("192.168.10.3","synthetic-one")])
        self.assertTrue(fake.closed)
        self.assertEqual(fake.dest,("239.255.255.250",1900))

    def test_direct_transport_loopback_reads_and_refuses_redirect(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                calls.append(self.path)
                if self.path.endswith("/config"):
                    body=json.dumps({"name":"Synthetic", "bridgeid":"test"}).encode()
                    self.send_response(200); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
                else:
                    self.send_response(302); self.send_header("Location","/api/synthetic-key/config"); self.end_headers()
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        try:
            client=HueBridgeClient(f"127.0.0.1:{server.server_port}","synthetic-key")
            self.assertEqual(client.bridge_info().bridge_id,"test")
            with self.assertRaises(HueBridgeError) as raised:
                client.lights()
            self.assertNotIn("synthetic-key",str(raised.exception))
            self.assertEqual(calls,["/api/synthetic-key/config","/api/synthetic-key/lights"])
        finally:
            server.shutdown(); server.server_close(); thread.join(2)

    def test_ambient_color_unsupported_falls_back_only_for_known_color_parameter(self):
        session=FakeSession([
            [{"error":{"type":6,"address":"/lights/1/state/ct","description":"unsupported"}}],
            [{"success":{"/lights/1/state/on":True,"/lights/1/state/bri":13}}],
        ])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session)
        client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed=True)
        client.set_light("1", percent=5)
        self.assertIn("ct",session.calls[0][2])
        self.assertEqual(session.calls[1][2],{"on":True,"bri":13,"transitiontime":3})

    def test_ambient_scene_validation_is_batch_wide(self):
        from JoLight.hue_ambient import AmbientScene
        session=FakeSession([])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session)
        client.authorize_control("synthetic-bridge", ("1","2"), local_operator_confirmed=True)
        with self.assertRaises(HueBridgeError):
            client.apply_scene(AmbientScene("bad",{"1":{"percent":5,"tone":"warm"},
                                                  "2":{"percent":100,"tone":"neutral"}}))
        self.assertEqual(session.calls, [])

    def test_set_light_ambiguous_network_failure_is_not_retried(self):
        class BrokenSession(FakeSession):
            def request(self, method,url,json=None,timeout=None):
                if method=="PUT":
                    self.calls.append((method,url,json,timeout))
                    raise TimeoutError("synthetic-key")
                return super().request(method,url,json=json,timeout=timeout)
        session=BrokenSession([])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session)
        client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed=True)
        with self.assertRaises(HueBridgeError) as raised:
            client.set_light("1", percent=5)
        self.assertEqual(len(session.calls),1)
        self.assertNotIn("synthetic-key",str(raised.exception))

    def test_partial_write_acknowledgement_is_not_success(self):
        session=FakeSession([[{"success":{"/lights/1/state/on":True}}]])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session)
        client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed=True)
        with self.assertRaises(HueBridgeError): client.set_light("1", percent=5)

    def test_legacy_off_state_rejection_still_confirms_off_without_waking(self):
        error=[{"error":{"type":201,"address":"/lights/1/state/bri","description":"Device is set to off"}}]
        off_ack=[{"success":{"/lights/1/state/on":False}}]
        for exact in (True,False):
            state={"1":{"name":"Synthetic lamp","state":{"on":False,"bri":80 if exact else 20,
                    "ct":250,"colormode":"ct","reachable":True}}}
            session=FakeSession([error,off_ack,state])
            client=HueBridgeClient("127.0.0.1","synthetic-key",session=session,sleep_fn=lambda _:None)
            client.authorize_control("synthetic-bridge",("1",),local_operator_confirmed=True)
            if exact:
                self.assertTrue(client.restore_state({"1":{"on":False,"bri":80,"ct":250,"colormode":"ct"}},
                    max_attempts=1,verification_reads=1).verified)
            else:
                with self.assertRaises(HueRestoreError):
                    client.restore_state({"1":{"on":False,"bri":80,"ct":250,"colormode":"ct"}},
                        max_attempts=1,verification_reads=1)
            puts=[call[2] for call in session.calls if call[0]=="PUT"]
            self.assertEqual(puts[-1],{"on":False,"transitiontime":0})
            self.assertTrue(all(call.get("on") is False for call in puts))

    def test_off_snapshot_is_not_woken_by_staged_restore(self):
        session=FakeSession([
            [{"success":{"/lights/1/state/on":False,"/lights/1/state/bri":80,
                         "/lights/1/state/ct":250}}],
            {"1":{"name":"Synthetic lamp","state":{"on":False,"bri":80,
                 "ct":250,"colormode":"ct","reachable":True}}},
        ])
        client=HueBridgeClient("127.0.0.1","synthetic-key",session=session,sleep_fn=lambda _:None)
        client.authorize_control("synthetic-bridge", ("1",), local_operator_confirmed=True)
        report=client.restore_state({"1":{"on":False,"bri":80,"ct":250,"colormode":"ct"}},
                                    max_attempts=1,verification_reads=1)
        self.assertTrue(report.verified)
        puts=[call[2] for call in session.calls if call[0]=="PUT"]
        self.assertEqual(len(puts),1)
        self.assertIs(puts[0]["on"],False)
