import unittest
from datetime import datetime, timezone
import base64
from JoHome.heating_overview import heating_panel
from JoEnergy.heating_snapshot import evaluate

NOW="2020-01-01T12:00:00+00:00"
EPOCH=1577880000
REG=[{"unit":7,"fc":4,"address0":12,"raw":75,"sample_id":1,"observed_at":NOW,"quality":"current"},
     {"unit":7,"fc":3,"address0":2,"raw":370,"sample_id":1,"observed_at":NOW,"quality":"current"}]
ROOMS=[{"name":"Room A","target_c":21,"local_slot":"Sensor 1","cloud_slot":"Sensor 2"},
       {"name":"Outside","target_c":None,"local_slot":"Sensor 2","cloud_slot":"Sensor 1"}]
LOCAL={"source":"shelly_local_ble_relay","state":"partial","as_of":EPOCH,"devices":[
    {"assigned":True,"room":"Sensor 1","status":"recent","temperature_c":20.1,"gateway_age_seconds":40},
    {"assigned":True,"room":"Sensor 2","status":"recent","temperature_c":7.1,"gateway_age_seconds":20}]}
CLOUD={"source":"shelly_cloud_copy","state":"ok","as_of":EPOCH,"readings":[
    {"sensor":"Sensor 1","online":True,"status_recent":True,"status_quality":"recent_unverified","temperature_c":7.2,"cloud_status_age_seconds":10,"cloud_status_updated_at":"2020-01-01T11:59:50+00:00"},
    {"sensor":"Sensor 2","online":True,"status_recent":True,"status_quality":"recent_unverified","temperature_c":19.8,"cloud_status_age_seconds":12,"cloud_status_updated_at":"2020-01-01T11:59:48+00:00"}]}

def report(**changes):
    data={"as_of":NOW,"registers":REG,"heating_unit":7,"meter_unit":8,"rooms":ROOMS,"local":LOCAL,"cloud":CLOUD}
    data.update(changes)
    return heating_panel(data)

class HeatingPanelTests(unittest.TestCase):
    def test_explicit_mapping_and_common_view(self):
        r=report()
        self.assertFalse(r["control_enabled"])
        self.assertEqual(r["lg"]["heating_target_c"],37.0)
        self.assertEqual(r["lg"]["outdoor_c"],7.5)
        self.assertEqual(r["rooms"][0]["local"]["difference_k"],0.9)
        self.assertEqual(r["rooms"][0]["cloud"]["difference_k"],1.2)
        self.assertAlmostEqual(r["rooms"][0]["local_minus_cloud_k"],0.3)
        self.assertEqual(r["rooms"][1]["local_minus_lg_outdoor_k"],-0.4)
        self.assertIsNone(r["recommended_curve"]["recommended_shift_k"])
        self.assertFalse(r["physical_sample_time_verified"])
    def test_aged_local_not_reused(self):
        old=dict(LOCAL,as_of=EPOCH-590)
        r=report(local=old)
        self.assertIsNone(r["rooms"][0]["local"]["temperature_c"])
        self.assertIsNone(r["rooms"][0]["local_minus_cloud_k"])
        self.assertEqual(r["rooms"][0]["cloud"]["temperature_c"],19.8)
    def test_future_and_duplicate_slot_fail(self):
        for local in [dict(LOCAL,as_of=EPOCH+1),dict(LOCAL,devices=LOCAL["devices"]+[LOCAL["devices"][0]])]:
            with self.subTest(local=local),self.assertRaises(ValueError):
                report(local=local)
    def test_stale_heating_and_bad_temperature(self):
        regs=[dict(x,observed_at="2020-01-01T11:58:00+00:00") for x in REG]
        local=dict(LOCAL,devices=[dict(LOCAL["devices"][0],temperature_c=10**1000),LOCAL["devices"][1]])
        r=report(registers=regs,local=local)
        self.assertIsNone(r["lg"]["outdoor_c"])
        self.assertIsNone(r["rooms"][0]["local"]["temperature_c"])
        self.assertIsNone(r["rooms"][1]["local_minus_lg_outdoor_k"])
    def test_same_sensor_not_assigned_twice(self):
        with self.assertRaises(ValueError):
            report(rooms=[ROOMS[0],dict(ROOMS[1],local_slot="Sensor 1")])
    def test_unavailable_source_stays_missing(self):
        r=report(local=None)
        self.assertIsNone(r["rooms"][0]["local"]["temperature_c"])
        self.assertEqual(r["rooms"][0]["cloud"]["temperature_c"],19.8)
    def test_wrong_report_type_rejected(self):
        with self.assertRaises(ValueError):
            report(local=CLOUD)
    def test_actual_reader_inputs(self):
        from JoHome.shelly_inventory import inventory_snapshot
        from JoHome.shelly_cloud_status import analyze
        local=inventory_snapshot([None],[{"mac":"02:00:00:00:00:01","outdoor":False}],now=EPOCH)
        cloud=analyze({"as_of":EPOCH,"device_ids":["example1"],"rows":[]})
        r=report(local=local,cloud=cloud)
        self.assertIsNone(r["rooms"][0]["local"]["temperature_c"])
        self.assertIsNone(r["rooms"][1]["cloud"]["temperature_c"])

    def test_real_reader_positive_join(self):
        from JoHome.shelly_inventory import inventory_snapshot
        from JoHome.shelly_cloud_status import analyze
        mac="02:00:00:00:00:01"
        encoded=base64.b64encode(bytes([0x40,0x01,89,0x2e,42,0x45])+(201).to_bytes(2,"little")).decode()
        page={"ts":EPOCH,"count":1,"total":1,"offset":0,"devices":[{mac:{"last_seen":EPOCH-5,"sdata":{"fcd2":encoded}}}]}
        local=inventory_snapshot([page],[{"mac":mac,"outdoor":False}],now=EPOCH)
        cloud=analyze({"as_of":EPOCH,"device_ids":["EXAMPLE01","EXAMPLE02"],"rows":[{"id":"EXAMPLE02","gen":"GBLE","code":"SBHT-203C","online":True,"status":{"_updated":"2020-01-01T11:59:50+00:00","packetid:0":{"id":0,"pid":1},"temperature:0":{"tC":19.8}}}]})
        r=report(local=local,cloud=cloud)
        self.assertEqual(r["rooms"][0]["local"]["temperature_c"],20.1)
        self.assertEqual(r["rooms"][0]["cloud"]["temperature_c"],19.8)
        self.assertEqual(r["rooms"][0]["local_minus_cloud_k"],0.3)
    def test_old_local_snapshot_partial_count_remains_visible(self):
        # Older offline inventory used "ok" whenever at least one gateway read.
        local=dict(LOCAL,source="shelly_local_ble_relay_snapshot",state="ok",
                   gateway_count=2,gateways_valid=1)
        result=report(local=local)
        self.assertEqual(result["room_source"]["local"],"partial")
        self.assertEqual(result["rooms"][0]["local"]["temperature_c"],20.1)
        self.assertFalse(result["control_enabled"])

    def test_contradictory_local_gateway_counts_rejected(self):
        for fields in ({"state":"ok","gateway_count":2,"gateways_valid":0},
                       {"state":"partial","gateway_count":2,"gateways_valid":2},
                       {"state":"partial","gateway_count":2,"gateways_valid":True},
                       {"state":"partial","gateway_count":2},
                       {"state":"ok","gateway_count":1,"gateways_valid":2}):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                report(local=LOCAL|fields)

    def test_cloud_timestamp_conflict(self):
        cloud=dict(CLOUD,readings=[CLOUD["readings"][0],dict(CLOUD["readings"][1],cloud_status_updated_at="2020-01-01T11:40:00+00:00")])
        self.assertIsNone(report(cloud=cloud)["rooms"][0]["cloud"]["temperature_c"])
    def test_reference_overlaps_across_function_codes(self):
        collision={"unit":7,"fc":4,"address0":10002,"raw":500,"sample_id":1,"observed_at":NOW,"quality":"current"}
        self.assertIsNone(report(registers=[collision])["lg"]["heating_target_c"])
        self.assertEqual(report(registers=REG+[collision])["lg"]["heating_target_c"],37.0)

    def test_lg_values_share_health_temperature_bounds(self):
        regs = [dict(REG[0], raw=65000), dict(REG[1], raw=901),
                dict(REG[0], address0=3, raw=901),
                dict(REG[0], address0=2, raw=65235)]
        result = report(registers=regs)
        self.assertEqual(result["lg"]["outdoor_c"], -53.6)
        for key in ("heating_target_c", "flow_c", "return_c"):
            with self.subTest(key=key):
                self.assertIsNone(result["lg"][key])
        self.assertFalse(result["control_enabled"])

    def test_local_cloud_coverage_counts_valid_rooms_not_gateways(self):
        rows = ROOMS + [
            dict(name="No mappings",target_c=20,local_slot=None,cloud_slot=None),
            dict(name="Local missing",target_c=20,local_slot="Sensor 3",cloud_slot="Sensor 3"),
            dict(name="Local only",target_c=20,local_slot="Sensor 4",cloud_slot=None),
        ]
        local = dict(LOCAL,devices=LOCAL["devices"]+[
            dict(LOCAL["devices"][0],room="Sensor 4",temperature_c=0)])
        cloud = dict(CLOUD,readings=[CLOUD["readings"][0],
            dict(CLOUD["readings"][1],status_recent=False),
            dict(CLOUD["readings"][1],sensor="Sensor 3")])
        r = report(rooms=rows,local=local,cloud=cloud)
        self.assertEqual(r["room_coverage"],dict(total=5,local_mapped=4,
            cloud_mapped=3,local_recent=3,cloud_recent=2,both_recent=1,
            local_only=2,cloud_only=1,neither=1))
        self.assertEqual(r["room_source"]["local"],"partial")
        self.assertFalse(r["physical_sample_time_verified"])

    def test_empty_and_unmapped_are_not_local_coverage(self):
        self.assertEqual(report(rooms=[])["room_coverage"],
            dict(total=0,local_mapped=0,cloud_mapped=0,local_recent=0,
                 cloud_recent=0,both_recent=0,local_only=0,cloud_only=0,neither=0))
        r=report(rooms=[dict(name="Unmapped",target_c=21,local_slot=None,cloud_slot=None)])
        self.assertEqual(r["room_coverage"]["neither"],1)
        self.assertEqual(r["room_coverage"]["local_recent"],0)

    def test_indoor_bounds_match_local_reader(self):
        for value, expected in ((55,55.0),(50.1,50.1),(55.1,None),(-30,-30.0),(-30.1,None)):
            with self.subTest(value=value):
                local=dict(LOCAL,devices=[dict(LOCAL["devices"][0],temperature_c=value)])
                self.assertEqual(report(local=local)["rooms"][0]["local"]["temperature_c"],expected)
