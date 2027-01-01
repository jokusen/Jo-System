# SPDX-License-Identifier: EUPL-1.2
"""Synthetic regression tests for shared simulated power channels."""
import unittest

from JoPower.lifecycle_simulation import (
    NullPowerSwitch,
    PowerDemandManager,
    PowerError,
    PowerLifecycleController,
    PowerState,
)


class MultiConsumerRegressionTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.switch = NullPowerSwitch(("shared",))
        self.controller = PowerLifecycleController(
            self.switch, "shared", boot_s=10, cooldown_s=2,
            clock=lambda: self.now,
        )
        self.manager = PowerDemandManager({"shared": self.controller})
        self.manager.precheck_all()

    def assert_channel(self, state, count):
        self.assertEqual(self.controller.state, state)
        self.assertEqual(self.manager.demand_count("shared"), count)
        output = PowerState.OFF if state is PowerState.OFF else PowerState.ON
        self.assertEqual(self.switch.state("shared"), output)

    def test_repeated_acquires_preserve_original_boot_deadline(self):
        acquire = self.manager.acquire
        self.assertEqual(acquire("shared", "a"), PowerState.STARTING)
        self.now = 4
        self.assertEqual(acquire("shared", "b"), PowerState.STARTING)
        self.now = 9
        self.assertEqual(acquire("shared", "a"), PowerState.STARTING)
        self.assert_channel(PowerState.STARTING, 2)
        self.now = 10
        self.assertEqual(acquire("shared", "b"), PowerState.ON)
        self.assert_channel(PowerState.ON, 2)

    def test_partial_and_duplicate_releases_preserve_deadlines(self):
        self.manager.acquire("shared", "a")
        self.manager.acquire("shared", "b")
        release = self.manager.release
        self.now = 10
        self.assertEqual(release("shared", "a"), PowerState.ON)
        self.assertEqual(release("shared", "a"), PowerState.ON)
        self.assert_channel(PowerState.ON, 1)
        self.now = 11
        self.assertEqual(release("shared", "b"), PowerState.COOLDOWN)
        self.now = 12
        self.assertEqual(release("shared", "b"), PowerState.COOLDOWN)
        self.assert_channel(PowerState.COOLDOWN, 0)
        self.now = 13
        self.assertEqual(release("shared", "a"), PowerState.OFF)
        self.assert_channel(PowerState.OFF, 0)

    def test_consumer_handoff_during_boot_and_cooldown(self):
        self.manager.acquire("shared", "a")
        self.now = 1
        self.manager.release("shared", "a")
        self.now = 3
        self.assertEqual(self.manager.acquire("shared", "b"), PowerState.STARTING)
        self.now = 5
        self.manager.release("shared", "b")
        self.now = 9
        self.manager.tick()
        self.assert_channel(PowerState.COOLDOWN, 0)
        self.now = 11
        self.assertEqual(self.manager.acquire("shared", "a"), PowerState.ON)
        self.now = 12
        self.manager.tick()
        self.assert_channel(PowerState.ON, 1)
        self.manager.release("shared", "a")
        self.now = 14
        self.manager.tick()
        self.assert_channel(PowerState.OFF, 0)

    def test_acquire_at_expired_cooldown_requires_fresh_boot(self):
        self.manager.acquire("shared", "a")
        self.now = 1
        self.manager.release("shared", "a")
        self.now = 12
        self.assertEqual(self.manager.acquire("shared", "b"), PowerState.STARTING)
        self.now = 21
        self.manager.tick()
        self.assert_channel(PowerState.STARTING, 1)
        self.now = 22
        self.manager.tick()
        self.assert_channel(PowerState.ON, 1)

    def test_clock_rollback_does_not_remove_shared_demand(self):
        self.manager.acquire("shared", "a")
        self.now = 3
        self.manager.acquire("shared", "b")
        self.now = 2
        with self.assertRaises(PowerError):
            self.manager.release("shared", "a")
        self.assertEqual(self.controller.state, PowerState.ERROR)
        self.assertEqual(self.manager.demand_count("shared"), 2)
