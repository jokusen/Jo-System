# SPDX-License-Identifier: EUPL-1.2
"""Vehicle costs: EV interval meter and Clio full-to-full expenses."""
import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

from JoEnergy import vehicle_costs as vehicles


class VehicleCostsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "vehicles.json"
        self.data = Path(self.tmp.name) / "power"
        self.ev = self.data
        self.ev.mkdir(parents=True)

    def meter(self, entries):
        byday = {}
        for iso, wh, online in entries:
            dt = datetime.fromisoformat(iso.replace("Z","+00:00"))
            byday.setdefault(dt.date().isoformat(), []).append({
                "schema":"jolight.power-telemetry/v1", "observed_at_utc":iso,
                "online":online, "metrics":{"energy_import_wh":wh},
            })
        for name, group in byday.items():
            (self.ev / (name + ".jsonl")).write_text(
                "\n".join(json.dumps(x) for x in group) + "\n")

    def test_empty_comparison_no_invented_zero(self):
        self.db.write_text(json.dumps(vehicles.empty_store()))
        report = vehicles.report(self.db, self.data, 0.35)
        self.assertIsNone(report["ev"]["eur_per_100km"])
        self.assertIsNone(report["clio"]["eur_per_100km"])
        self.assertEqual(report["ev"]["entries"], [])
        self.assertEqual(report["clio"]["entries"], [])

    def test_clio_full_to_full_includes_partial_and_excludes_baseline(self):
        data=vehicles.empty_store()
        vehicles.append_fuel(data,{"date":"2026-10-01","odometer_km":30000,"liters":36,"price_eur_l":1.8,"full_tank":True})
        vehicles.append_fuel(data,{"date":"2026-10-04","odometer_km":30200,"liters":10,"price_eur_l":1.7,"full_tank":False})
        vehicles.append_fuel(data,{"date":"2026-10-08","odometer_km":30400,"liters":25,"price_eur_l":1.8,"full_tank":True})
        r=vehicles.clio_report(data["clio_fuel"])
        self.assertEqual(r["distance_km"],400)
        self.assertEqual(r["liters_used"],35)
        self.assertEqual(r["liters_per_100km"],8.75)
        self.assertEqual(r["cost_eur"],62)
        self.assertEqual(r["eur_per_100km"],15.5)
        self.assertEqual(r["eur_per_km"],0.155)

    def test_partial_fills_without_two_full_are_unrated(self):
        data=vehicles.empty_store()
        vehicles.append_fuel(data,{"date":"2026-10-01","odometer_km":30000,"liters":20,"price_eur_l":1.7,"full_tank":False})
        vehicles.append_fuel(data,{"date":"2026-10-04","odometer_km":30200,"liters":20,"price_eur_l":1.8,"full_tank":False})
        self.assertIsNone(vehicles.clio_report(data["clio_fuel"])["liters_per_100km"])

    def test_fuel_validation_rejects_negative_nonfinite_boolean_and_backward_odo(self):
        data=vehicles.empty_store()
        vehicles.append_fuel(data,{"date":"2026-10-01","odometer_km":30000,"liters":20,"price_eur_l":1.8,"full_tank":True})
        for bad in [-1, float("nan"), float("inf"), True, 0]:
            with self.assertRaises(ValueError):
                vehicles.append_fuel(data,{"date":"2026-10-02","odometer_km":30100,"liters":bad,"price_eur_l":1.8,"full_tank":True})
        with self.assertRaises(ValueError):
            vehicles.append_fuel(data,{"date":"2026-10-02","odometer_km":29999,"liters":12,"price_eur_l":1.8,"full_tank":True})

    def test_ev_counter_pair_estimates_charger_energy_and_cost(self):
        self.meter([
            ("2026-10-09T10:00:00Z",70000,True),
            ("2026-10-09T10:10:00Z",75000,True),
        ])
        start=datetime(2026,10,9,10,0,5,tzinfo=timezone.utc)
        end=datetime(2026,10,9,10,10,5,tzinfo=timezone.utc)
        data=vehicles.empty_store()
        vehicles.append_ev(data,{"odometer_km":50000},start)
        vehicles.append_ev(data,{"odometer_km":50100},end)
        r=vehicles.ev_report(data["ev_odometer"],self.data,0.35)
        self.assertEqual(r["distance_km"],100)
        self.assertEqual(r["charged_kwh"],5)
        self.assertEqual(r["cost_eur"],1.75)
        self.assertEqual(r["eur_per_100km"],1.75)
        self.assertEqual(r["kwh_per_100km"],5)
        self.assertEqual(r["eur_per_km"],0.0175)

    def test_ev_counter_reset_within_interval_rejected(self):
        self.meter([
            ("2026-10-09T10:00:00Z",70000,True),
            ("2026-10-09T10:05:00Z",10,True),
            ("2026-10-09T10:10:00Z",2000,True),
        ])
        start=datetime(2026,10,9,10,0,5,tzinfo=timezone.utc)
        end=datetime(2026,10,9,10,10,5,tzinfo=timezone.utc)
        r=vehicles.ev_energy(self.data,start,end)
        self.assertIsNone(r["charged_kwh"])
        self.assertEqual(r["reason"],"counter_reset")

    def test_missing_meter_at_boundary_cannot_calculate(self):
        self.meter([("2026-10-09T10:10:00Z",75000,True)])
        r=vehicles.ev_energy(self.data,
            datetime(2026,10,9,10,0,tzinfo=timezone.utc),
            datetime(2026,10,9,10,10,5,tzinfo=timezone.utc))
        self.assertIsNone(r["charged_kwh"])

    def test_odometer_order_and_duplicate_rejected(self):
        data=vehicles.empty_store()
        start=datetime(2026,10,9,10,tzinfo=timezone.utc)
        vehicles.append_ev(data,{"odometer_km":50000},start)
        for x in [50000, 49999, -1, True]:
            with self.assertRaises(ValueError):
                vehicles.append_ev(data,{"odometer_km":x},start+timedelta(hours=1))

    def test_loaded_copy_and_in_memory_correction_do_not_write(self):
        db=vehicles.empty_store()
        added=vehicles.append_fuel(db,{"date":"2026-10-01","odometer_km":30000,"liters":40,"price_eur_l":1.8,"full_tank":True})
        self.db.write_text(json.dumps(db))
        before=self.db.read_bytes()
        again=vehicles.load_store(self.db)
        self.assertEqual(len(again["clio_fuel"]),1)
        vehicles.remove_entry(again,"clio",added["id"])
        self.assertEqual(again["clio_fuel"],[])
        self.assertEqual(self.db.read_bytes(),before)

if __name__ == "__main__":
    unittest.main()
