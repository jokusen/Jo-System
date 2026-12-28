from __future__ import annotations

import unittest

from JoPower.shelly_switch import (
    PowerError,
    PowerState,
    PowerUnavailableError,
    ShellyGen2PlusPower,
)


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def call(self, method, params=None):
        self.calls.append((method, dict(params or {})))
        if not self.responses:
            raise AssertionError(f"unexpected call: {method}")
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class ShellyGen2PlusPowerTests(unittest.TestCase):
    def test_constructor_performs_no_network_io(self):
        transport = FakeTransport([])
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
        )
        self.assertEqual(transport.calls, [])
        self.assertEqual(
            [channel.channel_id for channel in backend.channels()],
            ["shelly:example-shelly:switch:0"],
        )

    def test_state_reads_switch_get_status(self):
        transport = FakeTransport([{"id": 0, "output": True}])
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
        )
        state = backend.state("shelly:example-shelly:switch:0")
        self.assertEqual(state, PowerState.ON)
        self.assertEqual(transport.calls, [("Switch.GetStatus", {"id": 0})])

    def test_measurement_maps_gen2_plus_status(self):
        transport = FakeTransport([{
            "id": 0,
            "output": False,
            "apower": 12.5,
            "voltage": 233.7,
            "current": 0.061,
            "aenergy": {"total": 42.25},
            "temperature": {"tC": 36.2},
        }])
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
        )
        sample = backend.read("shelly:example-shelly:switch:0")
        self.assertFalse(sample.simulated)
        self.assertEqual(sample.voltage_v, 233.7)
        self.assertEqual(sample.current_a, 0.061)
        self.assertEqual(sample.active_power_w, 12.5)
        self.assertEqual(sample.energy_wh, 42.25)
        self.assertEqual(sample.temperature_c, 36.2)

    def test_switching_is_disabled_by_default(self):
        transport = FakeTransport([])
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
        )
        with self.assertRaisesRegex(PowerUnavailableError, "switching is not armed"):
            backend.set_power(
                "shelly:example-shelly:switch:0",
                True,
            )
        self.assertEqual(transport.calls, [])

    def test_armed_switch_uses_switch_set_and_confirms_status(self):
        transport = FakeTransport([
            {"was_on": False},
            {"id": 0, "output": True},
        ])
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
            allow_switching=True,
        )
        state = backend.set_power(
            "shelly:example-shelly:switch:0",
            True,
        )
        self.assertEqual(state, PowerState.ON)
        self.assertEqual(
            transport.calls,
            [
                ("Switch.Set", {"id": 0, "on": True, "tag": "jolight"}),
                ("Switch.GetStatus", {"id": 0}),
            ],
        )

    def test_switch_confirmation_retries_readback_without_rewriting(self):
        transport = FakeTransport([
            {"was_on": True},
            {"id": 0, "output": True},
            {"id": 0, "output": False},
        ])
        sleeps = []
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
            allow_switching=True,
            confirmation_attempts=3,
            confirmation_delay_s=0.25,
            sleeper=sleeps.append,
        )
        state = backend.set_power(
            "shelly:example-shelly:switch:0",
            False,
        )
        self.assertEqual(state, PowerState.OFF)
        self.assertEqual(sleeps, [0.25])
        self.assertEqual(
            transport.calls,
            [
                ("Switch.Set", {"id": 0, "on": False, "tag": "jolight"}),
                ("Switch.GetStatus", {"id": 0}),
                ("Switch.GetStatus", {"id": 0}),
            ],
        )

    def test_switch_confirmation_retries_transient_readback_error_without_rewriting(self):
        transport = FakeTransport([
            {"was_on": True},
            PowerUnavailableError("temporary readback failure"),
            {"id": 0, "output": False},
        ])
        sleeps = []
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
            allow_switching=True,
            confirmation_attempts=3,
            confirmation_delay_s=0.2,
            sleeper=sleeps.append,
        )
        state = backend.set_power(
            "shelly:example-shelly:switch:0",
            False,
        )
        self.assertEqual(state, PowerState.OFF)
        self.assertEqual(sleeps, [0.2])
        self.assertEqual(
            [call[0] for call in transport.calls],
            ["Switch.Set", "Switch.GetStatus", "Switch.GetStatus"],
        )

    def test_switch_confirmation_exhaustion_never_reissues_switch_set(self):
        transport = FakeTransport([
            {"was_on": True},
            {"id": 0, "output": True},
            {"id": 0, "output": True},
            {"id": 0, "output": True},
        ])
        sleeps = []
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
            allow_switching=True,
            confirmation_attempts=3,
            confirmation_delay_s=0.1,
            sleeper=sleeps.append,
        )
        with self.assertRaisesRegex(PowerError, "after 3 confirmation attempts"):
            backend.set_power(
                "shelly:example-shelly:switch:0",
                False,
            )
        self.assertEqual(sleeps, [0.1, 0.1])
        self.assertEqual(
            [call[0] for call in transport.calls],
            ["Switch.Set", "Switch.GetStatus", "Switch.GetStatus", "Switch.GetStatus"],
        )

    def test_switch_confirmation_mismatch_fails_closed(self):
        transport = FakeTransport([
            {"was_on": False},
            {"id": 0, "output": False},
        ])
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
            allow_switching=True,
            confirmation_attempts=1,
        )
        with self.assertRaisesRegex(PowerError, "did not confirm"):
            backend.set_power(
                "shelly:example-shelly:switch:0",
                True,
            )

    def test_unknown_channel_never_calls_transport(self):
        transport = FakeTransport([])
        backend = ShellyGen2PlusPower(
            transport,
            device_id="example-shelly",
            switch_ids=(0,),
            allow_switching=True,
        )
        self.assertEqual(backend.state("missing"), PowerState.UNKNOWN)
        with self.assertRaises(PowerUnavailableError):
            backend.read("missing")
        with self.assertRaises(PowerUnavailableError):
            backend.set_power("missing", True)
        self.assertEqual(transport.calls, [])


if __name__ == "__main__":
    unittest.main()

class LocalSwitchTransportTests(unittest.TestCase):
    def setUp(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        owner=self
        self.calls=[]
        self.device="example-shelly"
        self.output=False
        self.faults=[]
        self.reply=None
        self.fail_write=False
        self.change_identity_after_write=False
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def answer(self,obj,status=200):
                data=json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def do_GET(self):
                owner.calls.append(("GET",self.path))
                if self.path=="/rpc/Shelly.GetDeviceInfo":
                    self.answer({"id":owner.device,"gen":2})
                else:
                    self.answer({"id":0,"output":owner.output,"apower":0,"errors":owner.faults})
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.calls.append(("POST",self.path,payload))
                if owner.fail_write:
                    self.answer({"error":{"code":-1}},500)
                else:
                    before=owner.output
                    owner.output=payload["on"]
                    if owner.change_identity_after_write:
                        owner.device="changed-device"
                    self.answer({"was_on":before})
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=self.server.serve_forever)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.url=f"http://127.0.0.1:{self.server.server_port}"
        self.channel="shelly:example-shelly:switch:0"

    def transport(self,**kwargs):
        from JoPower.shelly_switch import HttpShellyRpcTransport
        return HttpShellyRpcTransport(self.url,device_id="example-shelly",switch_ids=(0,),**kwargs)

    def test_explicit_scope_real_http_fake_device_single_write(self):
        transport=self.transport(allow_switching=True)
        backend=ShellyGen2PlusPower(transport,device_id="example-shelly",
                                     switch_ids=(0,),allow_switching=True)
        self.assertEqual(self.calls,[])
        self.assertEqual(backend.set_power(self.channel,True),PowerState.ON)
        posts=[x for x in self.calls if x[0]=="POST"]
        self.assertEqual(posts,[("POST","/rpc/Switch.Set",{"id":0,"on":True,"tag":"jolight"})])
        self.assertEqual(backend.read(self.channel).active_power_w,0)
        self.assertTrue(self.output)

    def test_transport_read_only_or_mismatched_component_refuses_before_io(self):
        t=self.transport()
        with self.assertRaises(PowerUnavailableError):
            t.call("Switch.Set",{"id":0,"on":True,"tag":"jolight"})
        with self.assertRaises((PowerError,ValueError)):
            t.call("Switch.GetStatus",{"id":1})
        with self.assertRaises((PowerError,ValueError)):
            t.call("Shelly.Reboot",{})
        self.assertEqual(self.calls,[])

    def test_mismatch_and_reported_error_never_write(self):
        t=self.transport(allow_switching=True)
        b=ShellyGen2PlusPower(t,device_id="example-shelly",allow_switching=True)
        self.device="other"
        with self.assertRaises(PowerError):
            b.set_power(self.channel,True)
        self.device="example-shelly"
        self.faults=["overtemp"]
        with self.assertRaises(PowerError):
            b.set_power(self.channel,True)
        self.assertFalse(any(c[0]=="POST" for c in self.calls))

    def test_failed_write_no_retry(self):
        self.fail_write=True
        b=ShellyGen2PlusPower(self.transport(allow_switching=True),device_id="example-shelly",allow_switching=True)
        with self.assertRaises(PowerError):
            b.set_power(self.channel,True)
        self.assertEqual(sum(c[0]=="POST" for c in self.calls),1)
        self.assertFalse(self.output)

    def test_invalid_args_and_transport_binding_rejected(self):
        from JoPower.shelly_switch import HttpShellyRpcTransport
        for url in ("http://8.8.8.8","http://host.invalid","http://user@127.0.0.1","http://127.0.0.1/path"):
            with self.assertRaises(ValueError):
                HttpShellyRpcTransport(url,device_id="example-shelly",switch_ids=(0,))
        for kwargs in ({"switch_ids":(True,)},{"switch_ids":(1.5,)},{"allow_switching":"false"}):
            with self.assertRaises(ValueError):
                ShellyGen2PlusPower(FakeTransport([]),device_id="example-shelly",**kwargs)
        with self.assertRaises(ValueError):
            ShellyGen2PlusPower(self.transport(),device_id="other")
        self.assertEqual(self.calls,[])

    def test_explicit_reported_fault_during_confirmation_is_terminal(self):
        transport=FakeTransport([{"was_on":False},{"id":0,"output":True,"errors":["overtemp"]},
                                 {"id":0,"output":True}])
        b=ShellyGen2PlusPower(transport,device_id="example-shelly",allow_switching=True)
        with self.assertRaises(PowerError):
            b.set_power(self.channel,True)
        self.assertEqual(len(transport.calls),2)

    def test_device_change_after_write_never_retries_command(self):
        self.change_identity_after_write=True
        b=ShellyGen2PlusPower(self.transport(allow_switching=True),device_id="example-shelly",allow_switching=True)
        with self.assertRaises(PowerError):
            b.set_power(self.channel,True)
        self.assertEqual(sum(c[0]=="POST" for c in self.calls),1)

    def test_invalid_real_switch_state_rejected_before_io(self):
        b=ShellyGen2PlusPower(self.transport(allow_switching=True),device_id="example-shelly",allow_switching=True)
        with self.assertRaises(ValueError):
            b.set_power(self.channel,"false")
        self.assertEqual(self.calls,[])

    def test_nonfinite_or_invalid_meter_values_stay_unknown(self):
        b=ShellyGen2PlusPower(FakeTransport([{"id":0,"output":False,
             "voltage":float("inf"),"current":-1,"apower":0,"aenergy":{"total":True}}]),
             device_id="example-shelly")
        value=b.read(self.channel)
        self.assertIsNone(value.voltage_v)
        self.assertIsNone(value.current_a)
        self.assertIsNone(value.energy_wh)
        self.assertEqual(value.active_power_w,0)

if __name__=="__main__":
    unittest.main()
