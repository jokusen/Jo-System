"""Synthetic equivalents of the existing JoHome relay parser and inventory tests."""
import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoHome.shelly_inventory import inventory_snapshot, parse_bthome

NOW = 1700000000
A = "02:00:00:00:00:01"
B = "02:00:00:00:00:02"
C = "02:00:00:00:00:03"
SENSORS = [{"mac": A, "outdoor": False}, {"mac": B, "outdoor": True}]

def encoded(pid=1, temp=22.4, humidity=45, battery=89, extra=b""):
    b = bytearray([0x40, 0x00, pid, 0x01, battery, 0x2e, humidity, 0x45])
    b += int(round(temp * 10)).to_bytes(2, "little", signed=True)
    return base64.b64encode(b + extra).decode()

def page(*pairs, ts=NOW):
    devices = [{mac: {"last_seen": when, "sdata": {"fcd2": payload}}}
               for mac, when, payload in pairs]
    return {"ts": ts, "count": len(devices), "total": len(devices),
            "offset": 0, "devices": devices}

class InventoryTests(unittest.TestCase):
    def test_exact_protocol(self):
        self.assertEqual(parse_bthome(encoded(254,-8.2,72,91)), (254,91,72,-8.2))
        self.assertEqual(parse_bthome(encoded(extra=bytes([0xf0,0x11,0x00]))), (1,89,45,22.4))

    def test_invalid_payloads(self):
        for bad in ("not_base64!!", "", base64.b64encode(b"\x41\x00").decode(),
                    encoded(extra=b"\x00\x03"), encoded(extra=b"\x99\x01"),
                    encoded(battery=101), encoded(humidity=101), encoded(temp=85.1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_bthome(bad)

    def test_newest_and_unknown_deduplicated_no_macs(self):
        first = page((A,NOW-50,encoded(temp=22.1)),(C,NOW-40,encoded(temp=19.7)))
        second = page((A,NOW-5,encoded(temp=22.4)),(C,NOW-8,encoded(temp=19.9)))
        result = inventory_snapshot([first,second], SENSORS, now=NOW)
        self.assertEqual((result["state"],result["assigned_count"],result["unassigned_count"],
                          result["gateways_valid"]), ("ok",2,1,2))
        self.assertEqual(result["devices"][0]["temperature_c"],22.4)
        self.assertEqual(result["devices"][0]["gateway"],"Gateway 2")
        self.assertEqual(result["devices"][2]["temperature_c"],19.9)
        self.assertFalse(any(x["identity_verified"] or x["physical_sample_time_verified"] for x in result["devices"]))
        self.assertNotIn(A,json.dumps(result))
        self.assertNotIn(C,json.dumps(result))
        self.assertEqual(result["as_of"],NOW)

    def test_equal_timestamp_conflict(self):
        result = inventory_snapshot([page((C,NOW-5,encoded(temp=19))),
                                     page((C,NOW-5,encoded(temp=25)))],SENSORS,now=NOW)
        row=result["devices"][-1]
        self.assertEqual(row["status"],"conflict")
        self.assertIsNone(row["temperature_c"])
        self.assertIsNone(row["gateway"])

    def test_stale_and_future_not_valid(self):
        result = inventory_snapshot([page((B,NOW-601,encoded(temp=2)),
                                     (C,NOW+1,encoded()))],SENSORS,now=NOW)
        for row in result["devices"][1:]:
            self.assertEqual(row["status"],"stale")
            self.assertIsNone(row["temperature_c"])

    def test_indoor_plausibility_but_outdoor_range(self):
        result = inventory_snapshot([page((A,NOW-4,encoded(temp=60)),
                                           (B,NOW-4,encoded(temp=60)))],SENSORS,now=NOW)
        self.assertEqual(result["devices"][0]["status"],"invalid_value")
        self.assertIsNone(result["devices"][0]["temperature_c"])
        self.assertEqual(result["devices"][1]["temperature_c"],60)

    def test_malformed_page_and_invalid_mac(self):
        bad = page((C,NOW-4,encoded()),ts=NOW+300)
        good = page(("01:02:03:04:05:06",NOW-4,encoded()),
                    ("00:00:00:00:00:00",NOW-4,encoded()))
        result=inventory_snapshot([bad,good],SENSORS,now=NOW)
        self.assertEqual(result["gateways_valid"],1)
        self.assertEqual(result["unassigned_count"],0)
        for bad in (dict(page(),offset=False),dict(page(),offset=0.0),dict(page(),total=1)):
            self.assertEqual(inventory_snapshot([bad],SENSORS,now=NOW)["state"],"gateways_unavailable")

    def test_bounded_unassigned(self):
        pairs=[(f"02:00:00:00:01:{i:02x}",NOW-3,encoded()) for i in range(26)]
        result=inventory_snapshot([page(*pairs)],SENSORS,now=NOW)
        self.assertEqual(result["unassigned_count"],26)
        self.assertTrue(result["unassigned_truncated"])
        self.assertEqual(len(result["devices"]),22)

    def test_invalid_top_level(self):
        for kw in (dict(now=True),dict(now=-1),dict(now=1e100)):
            with self.assertRaises(ValueError):
                inventory_snapshot([page()],SENSORS,**kw)
        for sensors in (SENSORS+SENSORS,[{"mac":A,"outdoor":1}],[{"mac":"00:00:00:00:00:00","outdoor":True}]):
            with self.assertRaises(ValueError):
                inventory_snapshot([page()],sensors,now=NOW)
        with self.assertRaises(ValueError):
            inventory_snapshot([page()]*6,SENSORS,now=NOW)

    def test_cli_private_input_unchanged_and_duplicate_keys_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"snapshot.json"
            p.write_text(json.dumps({"as_of":NOW,"pages":[page((A,NOW-4,encoded()))],"sensors":SENSORS}))
            before=p.read_bytes()
            cmd=[sys.executable,"-B","-m","JoHome.shelly_inventory",str(p)]
            run=subprocess.run(cmd,capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(run.stdout)["devices"][0]["temperature_c"],22.4)
            self.assertNotIn(A,run.stdout)
            self.assertEqual(before,p.read_bytes())
            p.write_text('{"as_of":1700000000,"as_of":1700000001,"pages":[],"sensors":[]}')
            self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)
            p.write_bytes(b"x"*(384*1024+1))
            self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)
