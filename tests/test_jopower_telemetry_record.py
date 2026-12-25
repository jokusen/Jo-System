import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from JoPower.telemetry_record import PowerDomain, PowerSourceDescriptor, PowerTelemetryRecord, PowerTelemetryRecorder
from JoPower.telemetry_summary import summarize_telemetry_file

def source(identity="example",domain=PowerDomain.JOLAB_POWER):
    return PowerSourceDescriptor(identity,domain,"synthetic","synthetic-device","meter")

def record(second=0, value=10, src=None, **changes):
    kwargs=dict(source=src or source(),observed_at_utc=f"2020-01-01T04:00:{second:02}Z",
                monotonic_s=float(second),metrics={"active_power_w":value},
                online=True,quality="raw")
    kwargs.update(changes)
    return PowerTelemetryRecord(**kwargs)

class RecordTests(unittest.TestCase):
    def test_existing_record_schema_and_hash(self):
        r=record(10,-5)
        body=r.to_dict()
        expected=dict(body)
        digest=expected.pop("record_id")
        self.assertEqual(digest,"sha256:"+hashlib.sha256(json.dumps(expected,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest())
        self.assertEqual(body["source"]["domain"],"JOLAB_POWER")
        self.assertEqual(body["metrics"]["active_power_w"],-5)
        self.assertEqual(r.to_dict(include_id=False),expected)

    def test_input_validation(self):
        for bad in (None,True,"  "):
            with self.assertRaises((ValueError,TypeError)):
                source(bad)
        for changes in ({"observed_at_utc":"2020-01-01T04:00:00"},{"monotonic_s":True},
                        {"monotonic_s":float("inf")},{"metrics":{"x":float("nan")}},
                        {"quality":None},{"online":1},{"event":123}):
            with self.subTest(changes=changes):
                with self.assertRaises((ValueError,TypeError)):
                    record(**changes).to_dict()
        with self.assertRaises(ValueError):
            source(domain="UNKNOWN")

    def test_mutated_mapping_revalidated(self):
        r=record()
        r.metrics["active_power_w"]=float("nan")
        with self.assertRaises(ValueError): r.to_dict()

    def test_actual_recorder_and_public_summary(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"new.jsonl"
            with PowerTelemetryRecorder(p) as out:
                out.append(record(0,10)); out.append(record(10,-5))
            result=summarize_telemetry_file(p)
            self.assertEqual(result["active_power_w"]["mean"],2.5)
            self.assertTrue(result["record_hashes_match"])
            self.assertFalse(result["provenance_verified"])

    def test_no_overwrite_or_append_to_existing_files(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"existing.jsonl"; p.write_bytes(b"untouched")
            with PowerTelemetryRecorder(p) as out:
                with self.assertRaises(FileExistsError): out.append(record())
            self.assertEqual(p.read_bytes(),b"untouched")

    def test_source_and_chronology_guard_without_partial_rows(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"new.jsonl"
            with PowerTelemetryRecorder(p) as out:
                out.append(record(10))
                original=p.read_bytes()
                for r in (record(0),record(10),record(20,src=source("another"))):
                    with self.assertRaises(ValueError): out.append(r)
                    self.assertEqual(p.read_bytes(),original)
                out.append(record(20))
            self.assertEqual(summarize_telemetry_file(p)["samples"],2)
            with self.assertRaises(ValueError): out.append(record(30))

    def test_invalid_first_record_never_creates_output(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"new.jsonl"
            r=record(); r.metrics["x"]=float("nan")
            with PowerTelemetryRecorder(p) as out:
                with self.assertRaises(ValueError): out.append(r)
            self.assertFalse(p.exists())

    def test_fsync_failure_closes_writer_without_retry(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"new.jsonl"
            with PowerTelemetryRecorder(p) as out:
                with patch("JoPower.telemetry_record.os.fsync",side_effect=OSError("test")):
                    with self.assertRaises(OSError): out.append(record())
                with self.assertRaises(ValueError): out.append(record(10))

if __name__=="__main__": unittest.main()
