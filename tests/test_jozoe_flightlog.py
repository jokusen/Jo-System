#!/usr/bin/env python3
"""RX11 flight-log format correctness tests, no ESP needed."""
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

SOURCE = Path(__file__).resolve().parents[1] / "JoZoe-RDKS" / "decode_flightlog.py"
spec = importlib.util.spec_from_file_location("rx11_decoder", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def segment(generation, items):
    seg = struct.pack("<II", m.SEG_MAGIC, generation)
    seg += struct.pack("<I", zlib.crc32(seg))
    for typ, boot, ms, payload in items:
        hdr = struct.pack("<IBBHIII", m.REC_MAGIC, 1, typ, len(payload),
                          boot, ms, zlib.crc32(payload))
        seg += hdr + payload
    return seg


class FlightLogFormatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, slot, data):
        p = self.root / f"jrx11_{slot}.bin"
        p.write_bytes(data)
        return p

    def test_decode_known_json_frame(self):
        payload = json.dumps({"model": "Renault-0435R", "id": "000001",
                              "pressure_kPa": 245.33, "temperature_C": 20.0, "rssi": -75}).encode()
        self.write(0, segment(3, [(1, 0x12345678, 12345, payload)]))
        slots, rows = m.decode(self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["decoded_json"]["id"], "000001")
        self.assertEqual(rows[0]["boot_id"], "12345678")
        self.assertEqual(rows[0]["uptime_ms"], 12345)
        self.assertEqual(slots[0][0], 3)

    def test_sort_by_generation_not_slot_number(self):
        self.write(0, segment(7, [(1, 1, 3000, b"new")]))
        self.write(3, segment(6, [(1, 2, 2000, b"old")]))
        _, rows = m.decode(self.root)
        self.assertEqual([r["segment_generation"] for r in rows], [6, 7])

    def test_raw_pulses_unchanged(self):
        pulse = list(range(40, 60))
        gap = list(range(80, 100))
        raw = m.PULSE_HDR.pack(b"PR01", 20, 1, 1_000_000, 4500, -85, 0, 0x12345678)
        raw += bytes(v for p,g in zip(pulse,gap) for v in (p,g))
        self.write(1, segment(1, [(2, 17, 500, raw)]))
        _, rows = m.decode(self.root)
        self.assertEqual(bytes.fromhex(rows[0]["payload_hex"]), raw)
        self.assertEqual(rows[0]["decoded_pulses"]["pulse_samples"], pulse)
        self.assertEqual(rows[0]["decoded_pulses"]["gap_samples"], gap)
        self.assertEqual(rows[0]["decoded_pulses"]["rssi_dbm"], -85)

    def test_reject_incomplete_pulse_packet(self):
        raw = m.PULSE_HDR.pack(b"PR01", 20, 1, 1_000_000, 4500, -85, 0, 1)
        self.write(1, segment(1, [(2, 17, 500, raw)]))
        with self.assertRaisesRegex(ValueError, "Incomplete pulse varuint"):
            m.decode(self.root)

    def test_detect_corrupt_crc(self):
        p = self.write(0, segment(1, [(1, 5, 400, b"payload")]))
        data = bytearray(p.read_bytes())
        data[-1] ^= 1
        p.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "CRC mismatch"):
            m.decode(self.root)

    def test_detect_torn_record(self):
        p = self.write(0, segment(1, [(1, 5, 400, b"payload")]))
        p.write_bytes(p.read_bytes()[:-2])
        with self.assertRaisesRegex(ValueError, "incomplete frame payload"):
            m.decode(self.root)

    def test_detect_corrupt_segment_header(self):
        p = self.write(0, segment(1, []))
        data = bytearray(p.read_bytes())
        data[4] ^= 0x80
        p.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "segment header"):
            m.decode(self.root)

    def test_payload_cap(self):
        self.write(0, segment(1, [(2, 5, 400, bytes(12289))]))
        with self.assertRaisesRegex(ValueError, "invalid frame header"):
            m.decode(self.root)

    def test_empty_archive(self):
        slots, rows = m.decode(self.root)
        self.assertEqual(slots, [])
        self.assertEqual(rows, [])

    def test_256k_partition_budget(self):
        self.assertLessEqual(4 * 64 * 1024, 448 * 1024)
        self.assertGreaterEqual(448 * 1024 - 4 * 64 * 1024, 128 * 1024)

    def test_existing_output_cannot_be_overwritten(self):
        source = self.write(0, segment(1, [(1, 1, 0, b"{}")]))
        before = source.read_bytes()
        result = subprocess.run([sys.executable, str(SOURCE), str(self.root),
                                 "--output", str(source)], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(source.read_bytes(), before)

    def test_cli_export_is_readonly_and_preserves_input(self):
        source = self.write(0, segment(1, [(1, 1, 0, b'{"value":7}')]))
        before = source.read_bytes()
        output = self.root / "export.jsonl"
        result = subprocess.run([sys.executable, str(SOURCE), str(self.root),
                                 "--output", str(output)], capture_output=True, check=True)
        self.assertIn(b"Valid records: 1", result.stdout)
        self.assertEqual(json.loads(output.read_text())["decoded_json"], {"value":7})
        self.assertEqual(source.read_bytes(), before)

    def test_segment_size_bound(self):
        p = self.write(0, segment(1, [(1, 1, i, b"x"*12288) for i in range(6)]))
        self.assertGreater(p.stat().st_size, 65536)
        with self.assertRaises(ValueError):
            m.decode(self.root)

    def test_invalid_slot_name_and_missing_directory(self):
        self.write(4, segment(1, []))
        with self.assertRaises(ValueError):
            m.decode(self.root)
        with self.assertRaises(ValueError):
            m.decode(self.root / "missing")

    def test_symbolic_link_not_followed(self):
        p = self.root / "real.bin"
        p.write_bytes(segment(1, []))
        try:
            (self.root / "jrx11_0.bin").symlink_to(p)
        except (OSError, NotImplementedError):
            self.skipTest("symlink not available")
        with self.assertRaises(ValueError):
            m.decode(self.root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
