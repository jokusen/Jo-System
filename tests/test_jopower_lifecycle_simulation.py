import unittest
from JoPower.lifecycle_simulation import (NullPowerSwitch, PowerLifecycleController, PowerState,
                                         PowerDemandManager, FixturePowerRouter, PowerError)

class Clock:
    now=0.0
    def __call__(self):
        return self.now

class LifecycleTests(unittest.TestCase):
    def make(self, boot=10, cooldown=2):
        clock=Clock()
        switch=NullPowerSwitch(("example",))
        control=PowerLifecycleController(switch,"example",boot_s=boot,cooldown_s=cooldown,clock=clock)
        return clock,switch,control

    def test_shared_fixture_demands(self):
        clock,switch,c=self.make()
        manager=PowerDemandManager({"example":c})
        router=FixturePowerRouter(manager,{"a":"example","b":"example"})
        router.precheck_all()
        self.assertEqual(router.acquire_fixture("a"),PowerState.STARTING)
        self.assertEqual(router.acquire_fixture("b"),PowerState.STARTING)
        router.acquire_fixture("a")
        self.assertEqual(manager.demand_count("example"),2)
        clock.now=10
        self.assertEqual(router.tick()["example"],PowerState.ON)
        self.assertEqual(router.release_fixture("a"),PowerState.ON)
        self.assertEqual(router.release_fixture("b"),PowerState.COOLDOWN)
        clock.now=11
        self.assertEqual(router.tick()["example"],PowerState.COOLDOWN)
        clock.now=12
        self.assertEqual(router.tick()["example"],PowerState.OFF)
        self.assertEqual(switch.state("example"),PowerState.OFF)

    def test_reacquire_during_original_boot(self):
        clock,_,c=self.make()
        c.precheck()
        c.request_on()
        clock.now=1
        c.release()
        clock.now=2
        self.assertEqual(c.request_on(),PowerState.STARTING)
        clock.now=9
        self.assertEqual(c.tick(),PowerState.STARTING)
        clock.now=10
        self.assertEqual(c.tick(),PowerState.ON)

    def test_release_before_boot_not_prematurely_off(self):
        clock,_,c=self.make()
        c.precheck()
        c.request_on()
        clock.now=1
        c.release()
        clock.now=3
        self.assertEqual(c.tick(),PowerState.COOLDOWN)
        clock.now=12
        self.assertEqual(c.tick(),PowerState.OFF)

    def test_recheck_does_not_skip_boot(self):
        clock,_,c=self.make()
        c.precheck()
        c.request_on()
        clock.now=1
        self.assertEqual(c.precheck(),PowerState.STARTING)

    def test_invalid_times(self):
        for val in (True,float("inf"),float("nan"),10**500):
            with self.subTest(value=val):
                with self.assertRaises(ValueError):
                    self.make(boot=val)
        clock,_,c=self.make()
        c.precheck();c.request_on()
        clock.now=float("nan")
        with self.assertRaises(PowerError):
            c.tick()

    def test_clock_rollback_faults(self):
        clock,_,c=self.make()
        clock.now=10
        c.precheck();c.request_on()
        clock.now=9
        with self.assertRaises(PowerError):
            c.tick()
        self.assertEqual(c.state,PowerState.ERROR)

    def test_only_simulated_backend(self):
        with self.assertRaises(ValueError):
            PowerLifecycleController(object(),"example",boot_s=2,cooldown_s=2)

    def test_mismatched_router_channel_rejected(self):
        _,_,c=self.make()
        with self.assertRaises(ValueError):
            PowerDemandManager({"wrong":c})
        manager=PowerDemandManager({"example":c})
        with self.assertRaises(ValueError):
            FixturePowerRouter(manager,{"a":"other"})

    def test_explicit_config_event_cli(self):
        import json
        import sys
        import subprocess
        import tempfile
        from pathlib import Path
        from test_jopower_power_config import example
        from JoPower.lifecycle_simulation import simulate
        config=example()
        config["channels"][0].update(boot_s=10,cooldown_s=2)
        events=[{"at":0,"action":"acquire","fixture":"fixture-a"},
                {"at":1,"action":"release","fixture":"fixture-a"},
                {"at":2,"action":"acquire","fixture":"fixture-a"},
                {"at":10,"action":"tick"},
                {"at":11,"action":"release","fixture":"fixture-a"},
                {"at":13,"action":"tick"}]
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"config.json";p.write_text(json.dumps(config))
            q=Path(td)/"events.json";q.write_text(json.dumps(events))
            result=simulate(p,events)
            states=[next(iter(row["channels"].values()))["state"] for row in result["events"]]
            self.assertEqual(states,["starting","cooldown","starting","on","cooldown","off"])
            self.assertFalse(result["execution_authorized"])
            out=subprocess.run([sys.executable,"-B","-m","JoPower.lifecycle_simulation",str(p),str(q)],
                               check=True,capture_output=True)
            self.assertEqual(result,json.loads(out.stdout))
            for invalid in ([events[1],events[0]],
                            [{"at":0,"action":"acquire","fixture":"missing"}],
                            [{"at":0,"action":"set_power","fixture":"fixture-a"}]):
                with self.assertRaises(ValueError):
                    simulate(p,invalid)
            self.assertEqual(json.loads(p.read_text()),config)
