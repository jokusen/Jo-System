# SPDX-License-Identifier: EUPL-1.2
"""Synthetic local status-boundary tests; no device/Cloud I/O."""
from datetime import datetime,timezone,timedelta
import unittest
from JoHome.energy_view import overview_snapshot

NOW=datetime(2027,1,1,12,tzinfo=timezone.utc)

def reading(age,**kw):
    return {"available":True,"online":True,"fresh":True,"calibration_valid":True,
            "observed_at":(NOW-timedelta(seconds=age)).isoformat(),"age_seconds":age,
            "clock_skew":False,"power_w":0,**kw}

def view(meter=None,pv=None,*,delay=0,as_of=None):
    return overview_snapshot({"as_of":NOW.isoformat() if as_of is None else as_of,
                              "readings":{"house":meter},"solar":pv},now=NOW+timedelta(seconds=delay))

class EnergyViewTests(unittest.TestCase):
    def test_exact_fresh_and_periodic_boundaries(self):
        self.assertEqual(view(reading(60))["readings"]["house"]["power_w"],0)
        self.assertIsNone(view(reading(60),delay=.01)["readings"]["house"]["power_w"])
        pv=reading(930,fresh=False,last_sample_ac_power_w=0)
        self.assertEqual(view(pv=pv)["pv"]["last_sample_ac_power_w"],0)
        self.assertIsNone(view(pv=pv,delay=.01)["pv"]["last_sample_ac_power_w"])
        self.assertFalse(view(pv=pv)["pv"]["fresh"])
    def test_age_rounding_and_timestamp_consistency(self):
        self.assertEqual(view(reading(5.9,age_seconds=5))["readings"]["house"]["power_w"],0)
        self.assertIsNone(view(reading(5.9,age_seconds=4))["readings"]["house"]["power_w"])
        self.assertIsNone(view(reading(-1,age_seconds=0))["readings"]["house"]["power_w"])
        self.assertIsNone(view(reading(0,age_seconds=True))["readings"]["house"]["power_w"])
        self.assertIsNone(view(reading(0),as_of="2027-01-01T12:00:00")["readings"]["house"]["power_w"])
    def test_legacy_and_verified_source_proofs(self):
        self.assertEqual(view(reading(0,power_w=-10))["readings"]["house"]["power_w"],-10)
        self.assertEqual(view(reading(0,record_hash_valid=True,source_binding_valid=True,power_w=0))["readings"]["house"]["power_w"],0)
        for field in ("record_hash_valid","source_binding_valid"):
            for value in (False,None,"true",1):
                self.assertIsNone(view(reading(0,**{field:value}))["readings"]["house"]["power_w"])
        for value in (True,float("nan"),float("inf"),10**400):
            self.assertIsNone(view(reading(0,power_w=value))["readings"]["house"]["power_w"])
    def test_current_pv_zero_and_negative_or_unconfirmed_rejected(self):
        self.assertEqual(view(pv=reading(0,ac_power_w=0))["pv"]["ac_power_w"],0)
        self.assertIsNone(view(pv=reading(0,ac_power_w=-1))["pv"]["ac_power_w"])
        self.assertIsNone(view(pv=reading(0,available=False,ac_power_w=0))["pv"]["ac_power_w"])
        self.assertIsNone(view(pv=reading(0,fresh=False,last_sample_ac_power_w=0,online=False))["pv"]["last_sample_ac_power_w"])
        self.assertIsNone(view(pv=reading(0,fresh=False,last_sample_ac_power_w=0,clock_skew=True))["pv"]["last_sample_ac_power_w"])
    def test_malformed_snapshot_fails_closed(self):
        r=overview_snapshot({"readings":"error","solar":[1]},now=NOW)
        self.assertTrue(all(v["power_w"] is None for v in r["readings"].values()))
        self.assertIsNone(r["pv"]["ac_power_w"])
        self.assertIsNone(r["as_of"])
