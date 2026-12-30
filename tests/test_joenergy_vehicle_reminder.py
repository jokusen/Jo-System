# SPDX-License-Identifier: EUPL-1.2
"""Monthly EV odometer reminder stays within the local dashboard."""
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from JoEnergy import vehicle_costs as vehicles

BERLIN = ZoneInfo("Europe/Berlin")


def item(when):
    return {"id": "test", "timestamp_utc": when, "odometer_km": 50000}


class OdometerReminderTests(unittest.TestCase):
    def test_no_entries_requests_initial_odometer(self):
        now = datetime(2026, 10, 9, 13, tzinfo=timezone.utc)
        result = vehicles.odometer_reminder([], now, BERLIN)
        self.assertTrue(result["due"])
        self.assertEqual(result["status"], "first_entry")
        self.assertEqual(result["current_month"], "2026-10")
        self.assertIsNone(result["last_recorded_at"])

    def test_recorded_this_month_is_not_reminded(self):
        now = datetime(2026, 10, 9, 13, tzinfo=timezone.utc)
        result = vehicles.odometer_reminder(
            [item("2026-10-01T00:01:00+00:00")], now, BERLIN)
        self.assertFalse(result["due"])
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["months_since_last"], 0)

    def test_previous_month_requests_new_entry(self):
        now = datetime(2026, 10, 9, 13, tzinfo=timezone.utc)
        result = vehicles.odometer_reminder(
            [item("2026-09-30T15:00:00+00:00")], now, BERLIN)
        self.assertTrue(result["due"])
        self.assertEqual(result["status"], "due")
        self.assertEqual(result["months_since_last"], 1)

    def test_year_turnover(self):
        now = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
        result = vehicles.odometer_reminder(
            [item("2026-12-30T11:00:00+00:00")], now, BERLIN)
        self.assertTrue(result["due"])
        self.assertEqual(result["current_month"], "2027-01")
        self.assertEqual(result["months_since_last"], 1)

    def test_berlin_month_at_utc_previous_date(self):
        now = datetime(2026, 10, 2, 10, tzinfo=timezone.utc)
        result = vehicles.odometer_reminder(
            [item("2026-09-30T22:30:00+00:00")], now, BERLIN)
        self.assertFalse(result["due"])
        self.assertEqual(result["status"], "complete")

    def test_february_to_march_with_no_assumed_30_day_period(self):
        now = datetime(2027, 3, 1, 13, tzinfo=timezone.utc)
        result = vehicles.odometer_reminder(
            [item("2027-02-28T12:00:00+00:00")], now, BERLIN)
        self.assertTrue(result["due"])
        self.assertEqual(result["months_since_last"], 1)

    def test_deletion_uses_remaining_latest_and_never_writes(self):
        now = datetime(2026, 10, 9, 13, tzinfo=timezone.utc)
        entries = [item("2026-08-31T10:00:00Z"), item("2026-09-30T15:00:00Z")]
        result = vehicles.odometer_reminder(entries, now, BERLIN)
        self.assertEqual(result["months_since_last"], 1)
        self.assertEqual(len(entries), 2)

    def test_future_clock_skew_does_not_mark_month_complete(self):
        now = datetime(2026, 10, 9, 13, tzinfo=timezone.utc)
        result = vehicles.odometer_reminder(
            [item("2026-10-10T14:00:00+00:00")], now, BERLIN)
        self.assertTrue(result["due"])
        self.assertEqual(result["status"], "clock_error")

    def test_report_contains_reminder_for_display(self):
        report = vehicles.ev_report([], self.self_empty_path(), 0.35)
        self.assertIn("odometer_reminder", report)
        self.assertTrue(report["odometer_reminder"]["due"])

    @staticmethod
    def self_empty_path():
        from pathlib import Path
        return Path("/unlikely-test-only-missing-root")

if __name__ == "__main__":
    unittest.main()
