"""Synthetic equivalents of the original power-source normalization tests."""
import tempfile
import json
import sys
import subprocess
import unittest
from pathlib import Path
from JoPower.telemetry_record import PowerDomain, PowerSourceDescriptor, PowerTelemetryRecorder
from JoPower.telemetry_summary import summarize_telemetry_file
from JoPower.shelly_snapshot import switch_record, em_record, parse_snapshot

SWITCH = PowerSourceDescriptor("example", PowerDomain.JOLAB_POWER, "shelly_switch", "example-meter", "switch:0")
EM = PowerSourceDescriptor("example", PowerDomain.HOUSE_MAIN, "shelly_em", "example-meter", "em:0")
T = "2020-01-01T04:00:00Z"
U = "2020-01-01T04:00:01Z"
STATUS = {"id":0,"total_act_power":250,"total_current":6,"total_aprt_power":400,
          "a_act_power":100,"b_act_power":200,"c_act_power":-50}
ENERGY = {"id":0,"total_act":6000,"total_act_ret":60,"c_total_act_energy":3000}

class ShellySnapshotTests(unittest.TestCase):
    def switch(self, status, src=SWITCH, timestamp=T):
        return switch_record(src,status,observed_at_utc=timestamp,monotonic_s=1)
    def em(self, status=STATUS, energy=ENERGY, src=EM, timestamp=T, energy_timestamp=U):
        return em_record(src,status,energy,observed_at_utc=timestamp,
                         energy_observed_at_utc=energy_timestamp,monotonic_s=1)

    def test_original_switch_mapping(self):
        r=self.switch({"id":0,"output":False,"voltage":231,"current":.25,"apower":42,"freq":50,
                       "aenergy":{"total":12.5},"ret_aenergy":{"total":.2},"temperature":{"tC":36.5}})
        self.assertEqual(r.metrics["active_power_w"],42)
        self.assertIs(r.extra["output"],False)
        self.assertEqual(r.metrics["energy_export_wh"],.2)
        self.assertFalse(r.extra["physical_sample_time_verified"])

    def test_three_phase_values_and_separate_capture_times(self):
        r=self.em()
        self.assertEqual(r.metrics["total_active_power_w"],250)
        self.assertEqual(r.metrics["energy_import_wh"],6000)
        self.assertEqual(r.metrics["energy_export_wh"],60)
        self.assertEqual(r.metrics["phases"]["c"]["active_power_w"],-50)
        self.assertEqual(r.extra["energy_observed_at_utc"],U)
        self.assertEqual(r.observed_at_utc,T)
        self.assertFalse(r.extra["physical_sample_time_verified"])

    def test_invalid_metrics_not_zero(self):
        r=self.switch({"id":0,"apower":float("nan"),"voltage":True,"current":10**500,
                       "aenergy":{"total":-3},"ret_aenergy":{"total":0}})
        self.assertIsNone(r.metrics["active_power_w"])
        self.assertIsNone(r.metrics["voltage_v"])
        self.assertIsNone(r.metrics["current_a"])
        self.assertIsNone(r.metrics["energy_import_wh"])
        self.assertEqual(r.metrics["energy_export_wh"],0)
        r.to_dict()

    def test_component_identity_mismatch(self):
        for status in ({},{"id":1},{"id":True},{"id":0,"error":{"code":404}}):
            with self.subTest(status=status),self.assertRaises(ValueError):
                self.switch(status)
        with self.assertRaises(ValueError): self.em(energy=dict(ENERGY,id=1))
        with self.assertRaises(ValueError): self.em(src=SWITCH)
        with self.assertRaises(ValueError):
            self.switch({"id":0},PowerSourceDescriptor("example",PowerDomain.JOLAB_POWER,
                         "shelly_switch","example","switch:0",False))

    def test_error_flags_do_not_publish_valid_values(self):
        r=self.em(status=dict(STATUS,a_errors=["out_of_range:active_power"]))
        self.assertIsNone(r.metrics["total_active_power_w"])
        self.assertIsNone(r.metrics["phases"]["a"]["active_power_w"])
        self.assertIsNone(r.metrics["energy_import_wh"])
        self.assertEqual(r.quality,"reported_error")
        r=self.em(energy=dict(ENERGY,errors=["database_error"]))
        self.assertEqual(r.metrics["total_active_power_w"],250)
        self.assertIsNone(r.metrics["energy_import_wh"])
        r=self.switch({"id":0,"apower":0,"errors":["overtemp"]})
        self.assertIsNone(r.metrics["active_power_w"])

    def test_times_and_reply_type(self):
        for timestamp in ("2020-01-01T04:00:00","unknown"):
            with self.assertRaises(ValueError): self.em(timestamp=timestamp)
        with self.assertRaises(ValueError): self.em(energy_timestamp="2020-01-01T03:59:59Z")
        with self.assertRaises(ValueError): self.em(energy=[])
        with self.assertRaises(ValueError): self.em(status=dict(STATUS,errors="error"))

    def test_snapshot_schema_and_cli(self):
        snap={"source":SWITCH.to_dict(),"status":{"id":0,"apower":42},
              "observed_at_utc":T,"monotonic_s":1}
        self.assertEqual(parse_snapshot(snap).metrics["active_power_w"],42)
        with self.assertRaises(ValueError): parse_snapshot(dict(snap,extra="not allowed"))
        with self.assertRaises(ValueError): parse_snapshot(dict(snap,source={}))
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"snapshot.json"
            p.write_text(json.dumps(snap))
            before=p.read_bytes()
            cmd=[sys.executable,"-B","-m","JoPower.shelly_snapshot",str(p)]
            run=subprocess.run(cmd,capture_output=True,check=True)
            self.assertEqual(json.loads(run.stdout)["metrics"]["active_power_w"],42)
            self.assertEqual(p.read_bytes(),before)
            p.write_text('{"source":{},"source":{}}')
            self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)

    def test_neutral_error_conservative(self):
        r=self.em(status=dict(STATUS,n_errors=["out_of_range:current"]))
        self.assertIsNone(r.metrics["total_active_power_w"])

    def test_existing_recorder_summary_no_false_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"new.jsonl"
            r=self.switch({"id":0,"apower":-8,"aenergy":{"total":10}})
            r2=self.switch({"id":0,"apower":0,"errors":["overtemp"],"aenergy":{"total":11}},timestamp=U)
            with PowerTelemetryRecorder(p) as rec:
                rec.append(r)
                rec.append(r2)
            result=summarize_telemetry_file(p)
            self.assertEqual(result["power_samples"],1)
            self.assertEqual(result["active_power_w"]["mean"],-8)
            self.assertIsNone(result["energy_import_delta_wh"])
            self.assertFalse(result["provenance_verified"])

if __name__=="__main__":
    unittest.main()
