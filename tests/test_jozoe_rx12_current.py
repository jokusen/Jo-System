"""Current RX12/13 split-ring fixtures; no vehicle, no private IDs."""
import json
from pathlib import Path
import struct
import tempfile
import unittest

from test_jozoe_flightlog import segment, m as decoder
import test_jozoe_sync as legacy

PRIORITY = struct.Struct("<IHhhBB")

def sample(sensor=0x010101, version=1):
    return PRIORITY.pack(sensor, 24533, 1300, -65, 0xc0, version)

class CurrentRingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_decodes_both_current_streams_without_merging_generation_order(self):
        (self.root/"jrx12_sensor_0.bin").write_bytes(segment(5,[(4,1,60000,sample())]))
        (self.root/"jrx12_diag_0.bin").write_bytes(segment(5,[(1,1,70000,b'{"value":7}')]))
        slots,rows=decoder.decode(self.root)
        self.assertEqual(len(slots),2)
        self.assertEqual([r["stream"] for r in rows],["sensor","diagnostic"])
        self.assertEqual(rows[0]["decoded_json"],{"model":"Renault-0435R","id":"010101","pressure_kPa":245.33,"temperature_C":13.0,"rssi":-65,"flags":"c0"})
        self.assertEqual(rows[1]["decoded_json"],{"value":7})

    def test_bad_priority_payload_and_wrong_stream_rejected(self):
        p=self.root/"jrx12_sensor_0.bin"
        for payload in (sample(version=2),sample(sensor=0),b"bad"):
            with self.subTest(payload=payload):
                p.write_bytes(segment(1,[(4,1,0,payload)]))
                with self.assertRaises(ValueError):decoder.decode(self.root)
        p.write_bytes(segment(1,[(1,1,0,b"{}")]))
        with self.assertRaises(ValueError):decoder.decode(self.root)

    def test_diagnostic_ring_size_bound(self):
        p=self.root/"jrx12_diag_0.bin"
        p.write_bytes(segment(1,[(1,1,i,b"x"*12288) for i in range(2)]))
        self.assertGreater(p.stat().st_size,24576)
        with self.assertRaises(ValueError):decoder.decode(self.root)

    def test_mixed_legacy_and_current_snapshot_rejected(self):
        (self.root/"jrx11_0.bin").write_bytes(segment(1,[]))
        (self.root/"jrx12_sensor_0.bin").write_bytes(segment(1,[]))
        with self.assertRaises(ValueError):decoder.decode(self.root)


class CurrentSyncTests(unittest.TestCase):
    setUp=legacy.SyncTests.setUp
    payload=legacy.SyncTests.payload
    fake=legacy.SyncTests.fake
    run_sync=legacy.SyncTests.run_sync
    def current(self):
        sensor=segment(2,[(4,1,60000,sample())])
        diag=segment(10,[(1,1,61000,b"{}")])
        manifest={"format":"jrx12-v1","boot_id":"1a","slots":[
            {"slot":0,"generation":2,"size":len(sensor)},
            {"slot":3,"generation":10,"size":len(diag)}]}
        return sensor,diag,manifest

    def test_current_snapshot_get_only_and_separate_streams(self):
        sensor,diag,manifest=self.current()
        result,opener=self.run_sync([self.payload(manifest),sensor,diag,self.payload(manifest)])
        self.assertEqual(result["format"],"jrx12-host-snapshot-v1")
        self.assertEqual((self.dest/"jrx12_sensor_0.bin").read_bytes(),sensor)
        self.assertEqual((self.dest/"jrx12_diag_0.bin").read_bytes(),diag)
        self.assertEqual([x.get_method() for x in [c.args[0] for c in opener.open.call_args_list]],["GET"]*4)
        self.assertEqual([r["stream"] for r in decoder.decode(self.dest)[1]],["sensor","diagnostic"])

    def test_reject_stream_mismatch_even_at_valid_crc(self):
        sensor,diag,manifest=self.current()
        manifest["slots"][0]["size"]=len(diag)
        manifest["slots"][0]["generation"]=10
        with self.assertRaises(ValueError):
            self.run_sync([self.payload(manifest),diag])
        self.assertFalse(self.dest.exists())

    def test_reject_format_change_between_manifests(self):
        sensor,diag,manifest=self.current()
        before={"format":"jrx12-v1","boot_id":"1a","slots":[manifest["slots"][0]]}
        after={**before,"format":"jrx11-v1"}
        with self.assertRaises(ValueError):
            self.run_sync([self.payload(before),sensor,self.payload(after)])
        self.assertFalse(self.dest.exists())

    def test_reject_large_diagnostic_slot_before_transfer(self):
        _,_,manifest=self.current()
        manifest["slots"][1]["size"]=24577
        with self.assertRaises(ValueError):
            self.run_sync([self.payload(manifest)])
        self.assertFalse(self.dest.exists())
