import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from JoLight.vision_autonomy import (MODE_DATASET, MODE_RIG, MODE_SINGLE,
                                      LongLearningPlan, LongLearningSettings,
                                      duration_label_to_seconds)


class VisionAutonomyTests(unittest.TestCase):
    def plan(self, duration=100):
        return LongLearningPlan.create(LongLearningSettings(
            MODE_RIG, ("A", "B"), duration, fixture_cooldown_s=20,
            inter_fixture_pause_s=2, cycle_pause_s=4), now=10)

    def test_simulated_failure_has_explicit_reason_and_no_physical_action(self):
        from JoLight.vision_autonomy import simulate
        result=simulate({"settings":{"mode":MODE_SINGLE,"fixtures":["A"],"duration_s":100},
                         "started_at":10,"events":[{"at":11,"action":"select"},{"at":12,"action":"fail"}]})
        self.assertEqual(result["observations"][-1]["status"],"failed")
        self.assertEqual(result["snapshot"]["status"],"failed")
        self.assertFalse(result["physical_execution"])

    def test_strict_settings(self):
        for kwargs in ({"duration_s": float("nan")}, {"duration_s": True},
                       {"fixture_cooldown_s": float("inf")}, {"max_quality_attempts": 2.5},
                       {"save_detection_images": "false"}, {"fixtures": ("A", "A")},
                       {"fixtures": "AB"}):
            values = dict(mode=MODE_RIG, fixtures=("A", "B"), duration_s=100)
            values.update(kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                LongLearningSettings(**values)
        self.assertEqual(duration_label_to_seconds("2 Stunden"), 7200)
        self.assertIsNone(duration_label_to_seconds("Bis Stop"))

    def test_order_pause_cooldown_and_counts(self):
        plan = self.plan()
        self.assertEqual(plan.next_fixture(10), "A")
        plan.complete_current(accepted=True, now=11)
        self.assertIsNone(plan.next_fixture(12))
        self.assertEqual(plan.next_fixture(13), "B")
        plan.complete_current(accepted=False, locator_found=False, now=14)
        self.assertIsNone(plan.next_fixture(30))
        self.assertEqual(plan.next_fixture(31), "A")
        self.assertEqual((plan.cycle, plan.completed_runs, plan.accepted_runs,
                          plan.diagnostic_runs, plan.locator_failures), (2, 2, 1, 1, 1))

    def test_active_selection_is_not_a_second_start(self):
        plan = self.plan()
        self.assertEqual(plan.next_fixture(10), "A")
        self.assertIsNone(plan.next_fixture(11))
        self.assertEqual(plan.active_fixture, "A")
        plan.complete_current(accepted=True, now=12)
        with self.assertRaises(RuntimeError):
            plan.complete_current(accepted=True, now=12)

    def test_deadline_prevents_new_work_but_current_result_can_finish(self):
        plan = self.plan(5)
        self.assertEqual(plan.next_fixture(10), "A")
        self.assertIsNone(plan.next_fixture(15))
        self.assertEqual(plan.active_fixture, "A")
        plan.complete_current(accepted=True, now=16)
        self.assertEqual(plan.status, "completed")
        self.assertIsNone(plan.next_fixture(17))
        with self.assertRaises(RuntimeError):
            plan.defer_current("invalid", 1, 17)

    def test_deferred_fixture_not_counted_and_clock_cannot_reverse(self):
        plan = self.plan()
        plan.next_fixture(10)
        plan.defer_current("camera", 5, 11)
        self.assertEqual(plan.completed_runs, 0)
        self.assertIsNone(plan.next_fixture(15))
        with self.assertRaises(ValueError):
            plan.next_fixture(12)
        self.assertEqual(plan.next_fixture(16), "A")

    def test_snapshot_roundtrip_rejects_contradictory_state(self):
        plan = self.plan()
        plan.next_fixture(10)
        plan.complete_current(accepted=False, now=12)
        raw = json.loads(json.dumps(plan.snapshot(now=13)))
        restored = LongLearningPlan.from_snapshot(raw)
        self.assertEqual(restored.snapshot(now=13), plan.snapshot(now=13))
        for bad in ({"version": True}, {"cursor": 2}, {"accepted_runs": 3},
                    {"active_fixture": "Z"}, {"next_action_at": float("nan")},
                    {"last_run_at": {"Z": 11}}, {"status": "invalid"},
                    {"deadline_at": 999}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                LongLearningPlan.from_snapshot({**raw, **bad})

    def test_invalid_result_does_not_increment_counts(self):
        plan = self.plan()
        plan.next_fixture(10)
        with self.assertRaises(ValueError):
            plan.complete_current(accepted="false", now=11)
        self.assertEqual(plan.completed_runs, 0)
        self.assertEqual(plan.active_fixture, "A")

    def test_accelerated_eight_hour_rig_finishes(self):
        plan = LongLearningPlan.create(LongLearningSettings(
            MODE_RIG, ("A","B","C","D"), 8*3600, fixture_cooldown_s=300,
            inter_fixture_pause_s=6, cycle_pause_s=25), now=1000)
        now=1000.0
        for step in range(2000):
            if not plan.is_running:
                break
            if plan.next_fixture(now) is None:
                now += max(.1,plan.seconds_until_ready(now))
            else:
                now += 12
                plan.complete_current(accepted=step%3!=0,now=now)
        self.assertEqual(plan.status,"completed")
        self.assertGreater(plan.completed_runs,100)
        self.assertEqual(plan.completed_runs,plan.accepted_runs+plan.diagnostic_runs)

    def test_deadline_before_cooldown_and_time_overflow(self):
        plan = self.plan(5)
        plan.next_fixture(10)
        plan.complete_current(accepted=True,now=14)
        self.assertEqual(plan.seconds_until_ready(14),1)
        self.assertIsNone(plan.next_fixture(15))
        self.assertEqual(plan.status,"completed")
        with self.assertRaises(ValueError):
            LongLearningPlan.create(LongLearningSettings(MODE_SINGLE,("A",),10**12),now=1)
        plan = LongLearningPlan.create(LongLearningSettings(
            MODE_SINGLE,("A",),None,cycle_pause_s=10**12),now=1)
        plan.next_fixture(1)
        with self.assertRaises(ValueError):
            plan.complete_current(accepted=True,now=2)
        self.assertEqual(plan.completed_runs,0)

    def test_cli_virtual_only(self):
        raw = {"settings": {"mode": MODE_DATASET, "fixtures": ["A"], "duration_s": 10},
               "started_at": 0, "events": [{"at": 0, "action": "select"},
                  {"at": 1, "action": "complete", "accepted": True},
                  {"at": 10, "action": "select"}]}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"plan.json"; p.write_text(json.dumps(raw))
            before = p.read_bytes()
            r = subprocess.run([sys.executable,"-B","-m","JoLight.vision_autonomy",str(p)],
                               capture_output=True,text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            report = json.loads(r.stdout)
            self.assertFalse(report["physical_execution"])
            self.assertEqual(report["snapshot"]["status"], "completed")
            self.assertEqual(report["snapshot"]["completed_runs"],1)
            self.assertEqual(p.read_bytes(), before)
