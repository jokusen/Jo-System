import math
from datetime import datetime, timezone, timedelta, tzinfo
from types import SimpleNamespace
import unittest

from JoEnergy.hiflow_normalizer import ac_record_from_real_data, dc_panel_values
from JoEnergy.pv_ac import pv_value

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

def packet(power=1500, voltage=2300, frequency=5000):
    return SimpleNamespace(sgs_data=[SimpleNamespace(active_power=power,voltage=voltage,frequency=frequency)])

class HiFlowNormalizerTests(unittest.TestCase):
    def test_explicit_measurement_units_and_utc(self):
        record = ac_record_from_real_data(packet(648), NOW.astimezone(timezone(timedelta(hours=1))))
        self.assertEqual(pv_value(record),64.8)
        self.assertEqual(record["observed_at_utc"],"2026-01-01T12:00:00Z")
        self.assertTrue(record["read_only"])
        self.assertFalse(record["billing_grade"])

    def test_zero_explicit_vs_missing_grid(self):
        self.assertEqual(pv_value(ac_record_from_real_data(packet(0),NOW)),0)
        self.assertIsNone(pv_value(ac_record_from_real_data(packet(0,0,5000),NOW)))

    def test_implicit_proto_zero_is_not_a_measured_zero(self):
        sgs=packet(0).sgs_data[0]
        sgs.ListFields=lambda:[(SimpleNamespace(name="voltage"),2300),(SimpleNamespace(name="frequency"),5000)]
        result=ac_record_from_real_data(SimpleNamespace(sgs_data=[sgs]),NOW)
        self.assertFalse(result["online"])
        self.assertIsNone(pv_value(result))

    def test_explicit_proto_zero_is_measured(self):
        sgs=packet(0).sgs_data[0]
        sgs.ListFields=lambda:[(SimpleNamespace(name="active_power"),0)]
        self.assertEqual(pv_value(ac_record_from_real_data(SimpleNamespace(sgs_data=[sgs]),NOW)),0)

    def test_invalid_and_duplicate_samples(self):
        for x in (None, SimpleNamespace(sgs_data=[]), SimpleNamespace(sgs_data=packet().sgs_data*2),
                  packet(True),packet(float("nan")),packet(-1),packet(12001),packet(10**1000)):
            with self.subTest(value=type(x).__name__):
                self.assertIsNone(pv_value(ac_record_from_real_data(x,NOW)))

    def test_naive_or_undefined_offset_rejected(self):
        class UndefinedOffset(tzinfo):
            def utcoffset(self, dt): return None
        for value in (NOW.replace(tzinfo=None), NOW.replace(tzinfo=UndefinedOffset())):
            with self.assertRaises(ValueError): ac_record_from_real_data(packet(),value)

    def test_dc_values_are_diagnostic_only(self):
        data=SimpleNamespace(pv_data=[SimpleNamespace(voltage=320,current=100,power=320),SimpleNamespace(voltage=310,current=200,power=620),SimpleNamespace(voltage=330,current=1,power=33)])
        self.assertEqual(dc_panel_values(data),({"port":1,"dc_voltage_v":32.0,"dc_current_a":1.0,"dc_power_w":32.0},{"port":2,"dc_voltage_v":31.0,"dc_current_a":2.0,"dc_power_w":62.0}))
        self.assertIsNone(pv_value(ac_record_from_real_data(data,NOW)))
        self.assertEqual(dc_panel_values(SimpleNamespace(pv_data=None)),())
