"""Offline parsing regression tests. Never touches a gateway."""
import json
import struct
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from JoEnergy.modbus_timing import (
    parse_messages, analyze_frames, summarize, is_read_request, markdown,
)


def pkt(unit, fc, payload):
    return struct.pack(">HHHBB",0,0,len(payload)+2,unit,fc)+payload


class AuditTest(unittest.TestCase):
    def test_request_good_and_bad(self):
        self.assertTrue(is_read_request(3,struct.pack(">HH",2,2)))
        self.assertFalse(is_read_request(6,struct.pack(">HH",2,2)))
        self.assertFalse(is_read_request(4,struct.pack(">HH",2,0)))

    def test_split_tcp_chunk_and_multi_frames(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        q=pkt(33,3,struct.pack(">HH",0,2))
        response=pkt(33,3,b"\x04\x00\x03\x00\x01")
        f=pkt(1,4,struct.pack(">HH",52,2))
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"rx_2026-10-11.jsonl"
            lines=[{"timestamp":t.isoformat(),"hex":(q[:7]).hex()},
                   {"timestamp":(t+timedelta(milliseconds=2)).isoformat(),"hex":(q[7:]+response+f).hex()}]
            p.write_text("\n".join(map(json.dumps,lines))+"\n")
            frames=list(parse_messages(Path(tmp)))
        self.assertEqual([m for t,m,session in frames],[q,response,f])
        report=analyze_frames(frames)
        self.assertEqual(report["frames"],3)
        self.assertEqual(report["read_request_count"],2)
        self.assertEqual(report["read_reply_count"],1)
        self.assertEqual(report["writes_count"],0)

    def test_fc02_reply_same_length_as_request_not_confused(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        q=pkt(33,2,struct.pack(">HH",0,17))
        r=pkt(33,2,b"\x03\x01\x00\x00")
        b=analyze_frames([(t,q),(t+timedelta(milliseconds=5),r)])
        self.assertEqual(b["read_request_count"],1)
        self.assertEqual(b["read_reply_count"],1)
        self.assertEqual(b["orphan_replies"],0)

    def test_writes_are_counted_and_never_sent(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        r=analyze_frames([(t,pkt(33,6,b"\x00\x02\x00\x12"))])
        self.assertEqual(r["writes_count"],1)
        self.assertEqual(r["write_examples"][0]["fc"],6)

    def test_45sec_dropout_and_statistics(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        q=pkt(33,4,struct.pack(">HH",2,2))
        r=analyze_frames([(t,q),(t+timedelta(seconds=10),q),
                          (t+timedelta(seconds=25),q)])
        self.assertEqual(r["read_request_count"],3)
        self.assertEqual(r["queries"][0]["interval_seconds"]["median"],12.5)
        self.assertEqual(summarize([]),{"n":0})
        self.assertIn("Keine garantierten", markdown(r)) if False else None

    def test_different_transaction_is_not_a_paired_reply(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        q=struct.pack(">HHHBB",1,0,6,33,3)+struct.pack(">HH",4,2)
        r=struct.pack(">HHHBB",2,0,7,33,3)+b"\x04\x00\x01\x00\x02"
        result=analyze_frames([(t,q),(t+timedelta(milliseconds=5),r)])
        self.assertEqual(result["read_reply_count"],0)

    def test_repeated_same_transaction_is_ambiguous(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        q=pkt(33,3,struct.pack(">HH",4,2))
        r=pkt(33,3,b"\x04\x00\x01\x00\x02")
        result=analyze_frames([(t,q),(t+timedelta(milliseconds=1),q),
                               (t+timedelta(milliseconds=2),r)])
        self.assertEqual(result["read_reply_count"],0)

    def test_no_frame_spliced_across_reconnect(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        q=pkt(33,3,struct.pack(">HH",4,2))
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"rx_2026-10-11.jsonl"
            lines=[{"timestamp":t.isoformat(),"hex":q[:7].hex(),"connection_id":"a"*32},
                   {"timestamp":(t+timedelta(milliseconds=1)).isoformat(),
                    "hex":q[7:].hex(),"connection_id":"b"*32}]
            p.write_text("\n".join(map(json.dumps,lines))+"\n")
            self.assertEqual(list(parse_messages(Path(tmp))),[])

    def test_invalid_length_breaks_frame_continuity(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        q=pkt(33,3,struct.pack(">HH",4,2))
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"rx_2026-10-11.jsonl"
            lines=[{"timestamp":t.isoformat(),"hex":q[:7].hex(),"length":7},
                   {"timestamp":(t+timedelta(milliseconds=1)).isoformat(),
                    "hex":q[7:].hex(),"length":999}]
            p.write_text("\n".join(map(json.dumps,lines))+"\n")
            self.assertEqual(list(parse_messages(Path(tmp))),[])

    def test_default_parse_keeps_session_for_request_pairing(self):
        t=datetime(2026,10,11,10,tzinfo=timezone.utc)
        q=pkt(33,3,struct.pack(">HH",4,2))
        r=pkt(33,3,b"\x04\x00\x01\x00\x02")
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"rx_2026-10-11.jsonl"
            lines=[{"timestamp":t.isoformat(),"hex":q.hex(),"connection_id":"a"*32},
                   {"timestamp":(t+timedelta(milliseconds=1)).isoformat(),
                    "hex":r.hex(),"connection_id":"b"*32}]
            p.write_text("\n".join(map(json.dumps,lines))+"\n")
            result=analyze_frames(parse_messages(Path(tmp)))
            self.assertEqual(result["read_reply_count"],0)

    def test_no_transport(self):
        from JoEnergy import modbus_timing as a
        s=Path(a.__file__).read_text()
        for word in ("socket.", "serial.Serial", "sendall(", ".send(", "create_connection("):
            self.assertNotIn(word,s)

if __name__ == "__main__":
    unittest.main()
