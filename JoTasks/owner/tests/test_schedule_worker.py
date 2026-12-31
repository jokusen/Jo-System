"""Bounded integration with existing worker loop, no service or DB mutation."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import jotasks

class WorkerTests(unittest.TestCase):
    def run_cycles(self,owner,times):
        clock=[times[0]]
        cycles=iter(times)
        events=[]
        def wait(_):
            try:clock[0]=next(cycles);return False
            except StopIteration:return True
        with patch.object(jotasks,"_PROJECT_DEVELOPMENT",owner), \
             patch.object(jotasks.time,"monotonic",side_effect=lambda:clock[0]), \
             patch.object(jotasks,"poll_github"),patch.object(jotasks,"sync_github"), \
             patch.object(jotasks.jocontrol_handoff,"monitor_once",return_value=0), \
             patch.object(jotasks,"run_next",side_effect=lambda:events.append("local") or False):
            jotasks.worker(SimpleNamespace(wait=wait))
        return events

    def test_first_tick_and_60_second_cadence(self):
        owner=SimpleNamespace(schedule_tick=Mock())
        events=self.run_cycles(owner,[1000,1002,1059,1060,1062,1120])
        self.assertEqual(owner.schedule_tick.call_count,3)
        self.assertEqual(events,["local"]*6)

    def test_missing_owner_preserves_local_work(self):
        self.assertEqual(self.run_cycles(None,[1000,1002]),["local"]*2)

    def test_denied_schedule_does_not_skip_local_work(self):
        owner=SimpleNamespace(schedule_tick=Mock(side_effect=ValueError("private")))
        self.assertEqual(self.run_cycles(owner,[1000,1002,1060]),["local"]*3)
        self.assertEqual(owner.schedule_tick.call_count,2)
