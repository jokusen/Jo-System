import copy
import unittest
from JoLight.venue_audit import analyze_room, render_report

def room():
    return {"room":{"name":"fictional","width":8,"depth":8,"height":3},
            "zones":[{"name":"room","label":"model","x":0,"y":0,"width":8,"depth":8}],
            "fixtures":[{"name":"example","kind":"moving","x":4,"y":0,"z":3,"target_zone":"room"}],
            "objects":[]}

def obstacle(width=.3):
    return {"id":"object","name":"partition","type":"custom","x":4,"y":2,"z":0,
            "width":width,"depth":.2,"height":3,
            "light_behavior":"obstacle","beam_blocking":True}

class VenueAuditTests(unittest.TestCase):
    def test_virtual_clear_and_no_hardware_claim(self):
        report=analyze_room(room())
        self.assertEqual(report["fixtures"][0]["status"],"clear_centerline")
        self.assertFalse(report["physical_clearance_verified"])
        self.assertFalse(report["hardware_output"])

    def test_obstacle_uses_existing_search(self):
        raw=room()
        raw["objects"]=[obstacle()]
        result=analyze_room(raw)["fixtures"][0]
        self.assertEqual(result["status"],"alternative_centerline")
        self.assertEqual(result["hit_object"],"partition")
        self.assertNotEqual(result["candidate"],result["desired"])

    def test_wall_blocks_and_no_alternative_is_invented(self):
        raw=room()
        raw["objects"]=[obstacle(8)]
        result=analyze_room(raw)["fixtures"][0]
        self.assertEqual(result["status"],"blocked_centerline")
        self.assertIsNone(result["candidate"])

    def test_same_point_and_unknown_zone_not_reported_clear(self):
        raw=room()
        raw["fixtures"][0].update(x=4,y=4,z=0)
        self.assertEqual(analyze_room(raw)["fixtures"][0]["status"],"not_evaluated")
        raw["fixtures"][0]["target_zone"]="missing"
        with self.assertRaises(ValueError):
            analyze_room(raw)

    def test_object_report_uses_effective_behavior_not_guessed_template(self):
        raw=room()
        obj=obstacle()
        obj["beam_blocking"]=False
        raw["objects"]=[obj]
        result=analyze_room(raw)
        self.assertEqual(result["fixtures"][0]["status"],"clear_centerline")
        self.assertFalse(result["objects"][0]["effective_blocking"])
        self.assertEqual(result["objects"][0]["type"],"custom")
        self.assertIsNone(result["objects"][0]["template"])
        self.assertEqual(result["objects"][0]["declared_behavior"],"obstacle")

    def test_unknown_behavior_rejected_and_target_surface_not_blocking(self):
        raw=room()
        obj=obstacle()
        obj["light_behavior"]="unknown"
        raw["objects"]=[obj]
        with self.assertRaises(ValueError):
            analyze_room(raw)
        obj["light_behavior"]="target_surface"
        self.assertFalse(analyze_room(raw)["objects"][0]["effective_blocking"])

    def test_input_unchanged_and_html_escape(self):
        raw=room()
        raw["fixtures"][0]["name"]="<script>alert(1)</script>"
        raw["objects"]=[obstacle()]
        before=copy.deepcopy(raw)
        doc=render_report(raw)
        self.assertIn("&lt;script&gt;",doc)
        self.assertNotIn("<script>",doc)
        self.assertIn("Zielzone",doc)
        self.assertIn("Keine physische",doc)
        self.assertEqual(raw,before)

    def test_cli_private_detached_snapshot(self):
        import json
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"room.json"
            data=json.dumps(room()).encode()
            path.write_bytes(data)
            cmd=[sys.executable,"-B","-m","JoLight.venue_audit",str(path)]
            result=subprocess.run(cmd,text=True,capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn("Mittellinie frei im Modell",result.stdout)
            self.assertEqual(path.read_bytes(),data)
            path.write_text('{"room": {}, "room": {}}')
            rejected=subprocess.run(cmd,text=True,capture_output=True,timeout=10)
            self.assertEqual(rejected.returncode,2)
            self.assertEqual(rejected.stdout,"")
