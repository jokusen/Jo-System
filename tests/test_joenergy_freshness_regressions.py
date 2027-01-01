# SPDX-License-Identifier: EUPL-1.2
import unittest

from JoEnergy.freshness import transition


SOURCE = "synthetic-meter"
MISSING = {"fresh": False, "reason": "missing", "observed_at": None}


def current(stamp):
    return {"fresh": True, "reason": "current", "observed_at": stamp}


class FreshnessRegressionTests(unittest.TestCase):
    def step(self, now, observation, previous=None):
        return transition(SOURCE, now, observation, previous=previous)

    def recovering(self):
        pending = self.step(1000, MISSING)["state"]
        alarm = self.step(1060, MISSING, pending)["state"]
        return self.step(1120, current(1118), alarm)["state"]

    def test_pending_rejects_later_fresh_sample_or_elapsed_debounce(self):
        pending = self.step(1000, MISSING)["state"]
        for changes in ({"checked_at": 1010, "last_fresh_at": 1005},
                        {"checked_at": 1060}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.step(1070, MISSING, {**pending, **changes})

    def test_recovery_requires_current_evidence_at_prior_check(self):
        state = self.recovering()
        for stamp in (None, 1084):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                self.step(1180, current(1180), {**state, "last_fresh_at": stamp})

    def test_recovery_rejects_sample_that_already_completed_debounce(self):
        state = {**self.recovering(), "checked_at": 1180, "last_fresh_at": 1180}
        with self.assertRaises(ValueError):
            self.step(1190, current(1190), state)

    def test_recovery_accepts_age_boundary_and_repeated_sample(self):
        state = {**self.recovering(), "last_fresh_at": 1085}
        state = self.step(1170, current(1170), state)["state"]
        repeated = self.step(1180, current(1170), state)
        self.assertEqual(repeated["phase"], "recovering")
        self.assertIsNone(repeated["event"])
        result = self.step(1181, current(1181), repeated["state"])
        self.assertEqual(result["event"], "data_restored")

    def test_incomplete_missing_evidence_interrupts_debounce(self):
        pending = self.step(1000, MISSING)["state"]
        incomplete = {"fresh": False, "reason": "missing"}
        result = self.step(1060, incomplete, pending)
        self.assertEqual(result["phase"], "unknown")
        self.assertIsNone(result["event"])
        self.assertIsNone(result["state"]["pending_at"])
        self.assertEqual(self.step(1120, MISSING, result["state"])["phase"], "pending")

    def test_incomplete_evidence_cannot_confirm_recovery(self):
        for observation in ({"fresh": True, "reason": "current"},
                            {"fresh": True, "observed_at": 1180},
                            {"reason": "current", "observed_at": 1180},
                            {"fresh": False, "reason": "missing"}):
            with self.subTest(observation=observation):
                result = self.step(1180, observation, self.recovering())
                self.assertEqual(result["phase"], "unknown")
                self.assertTrue(result["alarm_active"])
                self.assertIsNone(result["state"]["recovering_at"])
                self.assertIsNone(result["event"])

    def test_older_stale_timestamp_cannot_confirm_loss(self):
        healthy = self.step(1000, current(998))["state"]
        pending = self.step(1040, MISSING, healthy)["state"]
        for reason in ("stale", "stale_or_invalid"):
            with self.subTest(reason=reason):
                observation = {"fresh": False, "reason": reason, "observed_at": 997}
                result = self.step(1100, observation, pending)
                self.assertEqual(result["phase"], "unknown")
                self.assertIsNone(result["event"])
                self.assertEqual(result["state"]["last_fresh_at"], 998)
                self.assertIsNone(result["state"]["pending_at"])

    def test_last_known_sample_can_become_stale(self):
        healthy = self.step(1000, current(998))["state"]
        stale = {"fresh": False, "reason": "stale", "observed_at": 998}
        pending = self.step(1040, stale, healthy)
        self.assertEqual(pending["phase"], "pending")
        self.assertEqual(self.step(1100, stale, pending["state"])["event"], "data_lost")
