"""Regression: Offline Modbus transport evidence must not touch live IO."""
import tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta
import struct
import unittest
from unittest.mock import patch
from JoEnergy import modbus_transport as audit


def packet(unit,fc,payload,tx=0,proto=0):
    return struct.pack(">HHHBB",tx,proto,2+len(payload),unit,fc)+payload


class TransportTest(unittest.TestCase):
    def test_config_snapshots_only_one_offset_and_no_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/"before.bin").write_bytes(bytes((3,4,5,6)))
            (p/"after.bin").write_bytes(bytes((3,4,9,6)))
            output=audit.summarize_configs([p/"before.bin",p/"after.bin"])
        self.assertEqual(output["differing_byte_count"],1)
        self.assertEqual(output["differing_offsets"],[2])
        self.assertNotIn("original_binary",str(output))
        self.assertTrue(output["does_not_prove_current_converter_setting"])

    def test_missing_config_files_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(audit.summarize_configs([Path(tmp)/"before.bin",Path(tmp)/"after.bin"])["comparison_available"])

    def test_mbap_and_tcp_rtt(self):
        now=datetime.now(timezone.utc)
        request=packet(33,4,struct.pack(">HH",2,2))
        reply=packet(33,4,bytes.fromhex("0401830184"))
        fake=[(now,request),(now+timedelta(milliseconds=14),reply)]
        with tempfile.TemporaryDirectory() as tmp:
            result=audit.audit(fake,config_paths=[Path(tmp)/"before.bin",Path(tmp)/"after.bin"])
        self.assertEqual(result["total_frames"],2)
        self.assertTrue(result["all_mbap_protocol_zero"])
        self.assertTrue(result["all_transaction_ids_zero"])
        self.assertEqual(result["paired_read_replies"],1)
        self.assertFalse(result["allowed_live_reads"])

    def test_nonzero_protocol_and_transaction_not_false_all_zero(self):
        now=datetime.now(timezone.utc)
        data=[(now,packet(33,4,struct.pack(">HH",2,2),tx=3,proto=1))]
        with tempfile.TemporaryDirectory() as tmp:
            report=audit.audit(data,config_paths=[Path(tmp)/"before.bin",Path(tmp)/"after.bin"])
        self.assertFalse(report["all_mbap_protocol_zero"])
        self.assertFalse(report["all_transaction_ids_zero"])

    def test_transport_audit_never_pairs_different_transaction_ids(self):
        now=datetime.now(timezone.utc)
        q=packet(33,4,struct.pack(">HH",2,2),tx=1)
        r=packet(33,4,bytes.fromhex("0401830184"),tx=2)
        report=audit.audit([(now,q),(now+timedelta(milliseconds=5),r)])
        self.assertEqual(report["paired_read_replies"],0)
        self.assertNotIn(q.hex(),str(report))

    def test_capture_parser_preserves_invalid_protocol_evidence(self):
        import json
        now=datetime(2026,10,11,10,tzinfo=timezone.utc)
        valid=packet(33,4,struct.pack(">HH",2,2))
        invalid=packet(33,4,struct.pack(">HH",2,2),tx=3,proto=1)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"rx_2026-10-11.jsonl"
            rows=[{"timestamp":now.isoformat(),"hex":frame.hex()} for frame in (valid,invalid)]
            path.write_text("\n".join(map(json.dumps,rows))+"\n")
            result=audit.audit(audit.parse_messages(Path(tmp)))
        self.assertEqual(result["invalid_mbap"],1)
        self.assertEqual(result["total_frames"],2)
        self.assertIs(result["all_mbap_protocol_zero"],False)

    def test_empty_capture_proves_no_protocol_or_transaction(self):
        report=audit.audit([])
        self.assertIs(report["all_mbap_protocol_zero"],False)
        self.assertIs(report["all_transaction_ids_zero"],False)
        self.assertIs(report["allowed_live_reads"],False)

    def test_median_ms(self):
        s=audit.summarize_ms([0.01,0.012,0.013])
        self.assertEqual(s["median_ms"],12.0)
        self.assertEqual(audit.summarize_ms([])["count"],0)

    def test_never_connect_or_send(self):
        src=Path(audit.__file__).read_text()
        for forbidden in ("import socket","import serial","import subprocess","sendall(", "create_connection(", "urlopen(", "os.system("):
            self.assertNotIn(forbidden,src)

    def test_report_has_real_vs_unknown_boundary(self):
        now=datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            out=audit.audit([(now,packet(33,4,struct.pack(">HH",2,2)))],config_paths=[Path(tmp)/"before.bin",Path(tmp)/"after.bin"])
        md=audit.render_markdown(out)
        self.assertIn("Modbus-TCP",md)
        self.assertIn("KEINE eigenen Modbus-Leseanfragen",md)
        self.assertIn("Historische",md)

if __name__=="__main__":unittest.main()
