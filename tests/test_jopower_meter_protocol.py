from __future__ import annotations

import unittest

from JoPower.shelly_switch import (
    NullPowerMeter,
    NullPowerSwitch,
    PowerState,
    PowerUnavailableError,
    require_real_jopower,
)


class JoPowerScaffoldTests(unittest.TestCase):
    def test_null_switch_has_four_independent_in_memory_channels(self):
        switch = NullPowerSwitch(("out1", "out2", "out3", "out4"))
        self.assertEqual([channel.channel_id for channel in switch.channels()], ["out1", "out2", "out3", "out4"])
        self.assertEqual(switch.state("out1"), PowerState.OFF)
        self.assertEqual(switch.set_power("out1", True), PowerState.ON)
        self.assertEqual(switch.state("out2"), PowerState.OFF)
        self.assertEqual(switch.set_power("out1", False), PowerState.OFF)

    def test_null_switch_unknown_channel_fails_closed(self):
        switch = NullPowerSwitch(("out1",))
        self.assertEqual(switch.state("missing"), PowerState.UNKNOWN)
        with self.assertRaises(PowerUnavailableError):
            switch.set_power("missing", True)

    def test_null_meter_is_explicitly_simulated_and_zero_valued(self):
        meter = NullPowerMeter(("out1",))
        sample = meter.read("out1")
        self.assertTrue(sample.simulated)
        self.assertEqual(sample.channel_id, "out1")
        self.assertEqual(sample.voltage_v, 0.0)
        self.assertEqual(sample.current_a, 0.0)
        self.assertEqual(sample.active_power_w, 0.0)
        self.assertGreater(sample.monotonic_s, 0.0)
        self.assertIn("+00:00", sample.observed_at_utc)

    def test_real_jopower_is_unavailable_until_explicitly_implemented(self):
        require_real_jopower(False)
        with self.assertRaises(PowerUnavailableError):
            require_real_jopower(True)


if __name__ == "__main__":
    unittest.main()
