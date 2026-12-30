# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.rhythm_restart import RestartBudget
class Tests(unittest.TestCase):
    def setUp(self):
        self.r=RestartBudget();self.r.start()
    def test_bounded_exponential_backoff(self):
        self.assertFalse(self.r.step(0,True,allow=True))
        self.assertFalse(self.r.step(.49,True,allow=True))
        self.assertTrue(self.r.step(.5,True,allow=True))
        self.assertFalse(self.r.step(.5,True,allow=True))
        self.assertTrue(self.r.step(1.5,True,allow=True))
        self.assertFalse(self.r.step(1.5,True,allow=True))
        self.assertTrue(self.r.step(3.5,True,allow=True))
        self.assertFalse(self.r.step(100,True,allow=True))
    def test_no_restart_while_alive_or_after_gate(self):
        self.assertFalse(self.r.step(0,True,allow=True))
        self.assertFalse(self.r.step(.6,False,allow=True))
        self.assertFalse(self.r.step(.7,True,allow=True))
        self.assertFalse(self.r.step(1.2,True,allow=False))
        self.assertFalse(self.r.step(3,True,allow=True))
    def test_clock_fault_stops(self):
        self.r.step(2,True,allow=True)
        self.assertFalse(self.r.step(1,True,allow=True))
        self.assertFalse(self.r.step(4,True,allow=True))
    def test_attempts_not_reset_by_alive_sample(self):
        self.r.step(0,True,allow=True)
        self.assertTrue(self.r.step(.5,True,allow=True))
        self.r.step(.6,False,allow=True)
        self.r.step(1,True,allow=True)
        self.assertFalse(self.r.step(1.5,True,allow=True))
        self.assertTrue(self.r.step(2,True,allow=True))
    def test_non_boolean_dead_never_requests_restart(self):
        self.assertFalse(self.r.step(0,"unknown",allow=True))
        self.assertFalse(self.r.step(.5,"unknown",allow=True))
        self.assertFalse(self.r.active)
if __name__=="__main__":unittest.main(verbosity=2)
