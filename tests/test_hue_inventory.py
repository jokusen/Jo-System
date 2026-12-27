import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from JoLight.hue_inventory import parse_lights, parse_rooms, preferred_room, summarize_hue_snapshot, inventory_report, main

def lamp(name="Synthetic A", **state):
    return {"name": name, "type": "Extended color light", "state": state}

class HueInventoryTests(unittest.TestCase):
    def test_cli_with_standard_library_only(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"private.json"
            p.write_text(json.dumps({"lights":{"1":lamp(reachable=True,on=True)},"groups":{}}))
            proc=subprocess.run([sys.executable,"-S","-B","-m","JoLight.hue_inventory",str(p)],
                                cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=10)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["lights"],1)
    def test_inventory_and_room(self):
        lights = parse_lights({"1": lamp(reachable=True,on=True,bri=127,xy=[.2,.3]), "2": lamp("Synthetic B",reachable=False,on=False)})
        self.assertTrue(lights[0].supports_color)
        self.assertFalse(lights[1].reachable)
        rooms = parse_rooms({"1":{"type":"Room","name":"Demo","lights":["1"]},"0":{"type":"LightGroup","lights":["1","2"]}})
        self.assertEqual(preferred_room(rooms,room_id="1").light_ids, ("1",))
        self.assertEqual(len(rooms),1)
    def test_temperature_only_is_not_color_capable(self):
        lights = parse_lights({"1":{"type":"Color temperature light","state":{"reachable":True,"ct":250}},
                              "2":{"type":"Color light","state":{"reachable":True}},
                              "3":{"type":"Extended color light","state":{"reachable":True}}})
        by_id={light.light_id:light for light in lights}
        self.assertFalse(by_id["1"].supports_color)
        self.assertTrue(by_id["1"].supports_temperature)
        self.assertTrue(by_id["2"].supports_color)
        self.assertTrue(by_id["3"].supports_color)
    def test_explicit_selection_never_falls_back(self):
        rooms=parse_rooms({"1":{"type":"Room","name":"Demo","lights":["1"]}})
        self.assertIsNone(preferred_room(rooms,room_id="99"))
        self.assertIsNone(preferred_room(rooms,room_name="Missing"))
    def test_ambiguous_names(self):
        rooms=parse_rooms({"1":{"type":"Room","name":"Demo","lights":["1"]},"2":{"type":"Zone","name":"demo","lights":["2"]}})
        self.assertIsNone(preferred_room(rooms,room_name="Demo"))
    def test_reachability_is_not_invented(self):
        for state in ({"on":True},{"reachable":"false","on":True}):
            with self.assertRaises(ValueError): parse_lights({"1":lamp(**state)})
    def test_snapshot_missing_is_not_off_or_zero(self):
        report=summarize_hue_snapshot({"1":{"on":True,"bri":127},"2":{"on":True},"3":{"bri":254},"4":{"on":False}})
        self.assertEqual((report["lights_on"],report["lights_off"],report["lights_unknown"]), (2,1,1))
        self.assertEqual(report["on_brightness_percent_min"],50)
        self.assertEqual(report["on_brightness_known"],1)
        for state in ({"on":"false"},{"on":True,"bri":255},{"on":True,"bri":True}):
            with self.assertRaises(ValueError): summarize_hue_snapshot({"1":state})
    def test_dangling_and_duplicate_room_ids(self):
        data={"lights":{"1":lamp(reachable=True,on=True,bri=127)},
              "groups":{"1":{"type":"Room","name":"Demo","lights":["1","2"]}},"room_id":"1"}
        r=inventory_report(data)
        self.assertEqual(r["selected_missing_lights"],1)
        self.assertFalse(r["physical_measurement_verified"])
        self.assertNotIn("Synthetic A",json.dumps(r))
        data["groups"]["1"]["lights"]=["1","1"]
        with self.assertRaises(ValueError): inventory_report(data)
    def test_cli_rejects_duplicate_and_error_payload(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"private.json"
            for raw in ('{"lights":{},"lights":{},"groups":{}}','{"lights":[{"error":{"description":"private"}}],"groups":{}}'):
                p.write_text(raw)
                self.assertEqual(main([str(p)]),2)

if __name__=="__main__": unittest.main()
