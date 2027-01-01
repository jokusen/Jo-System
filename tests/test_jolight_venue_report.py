from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
import xml.etree.ElementTree as ET

from JoLight.collision import first_beam_hit
from JoLight.spatial_demo import example_room
from JoLight.spatial import RoomModel
from JoLight.venue3d import Camera3D
from JoLight.venue3d_report import _svg


class VenueReportTests(unittest.TestCase):
    def test_bad_color_cannot_inject_svg_attributes(self):
        room=example_room()
        room.objects["box"]=replace(room.objects["box"],color='#fff" onload="alert(1)')
        camera=Camera3D((3,3,1))
        camera.reset_for_room(room.width,room.depth,room.height)
        svg=_svg(room,[],"<unsafe>",camera)
        self.assertNotIn("onload",svg)
        self.assertIn("&lt;unsafe&gt;",svg)
        ET.fromstring(svg)

    def test_blocked_beam_has_no_floor_ring(self):
        room=example_room()
        camera=Camera3D((3,3,1))
        camera.reset_for_room(room.width,room.depth,room.height)
        hit=first_beam_hit(room,(3,.4,2.5),(3,3.5,0))
        self.assertIsNotNone(hit)
        snap={"fixture":(3,.4,2.5),"target":(3,3.5,0),
              "beam_blocked":True,"beam_hit_point":hit.point,"rgb":(255,1,1),"name":"Mover"}
        svg=_svg(room,[snap],"Blocked",camera)
        self.assertIn("#ff5b5b",svg)
        self.assertNotIn('fill="none" stroke="#ff0101"',svg)

    def test_planner_changes_blocked_target_and_rechecks_direction(self):
        from JoLight.venue3d_report import snapshots
        before, after = snapshots(example_room())
        self.assertTrue(before[0]["beam_blocked"])
        self.assertFalse(after[0]["beam_blocked"])
        self.assertNotEqual(before[0]["target"],after[0]["target"])

    def test_html_cli_never_overwrites_and_accepts_room_without_fixtures(self):
        from JoLight.venue3d_report import main
        with TemporaryDirectory() as temp:
            path=Path(temp)/"room.json"
            path.write_text(json.dumps({"room":{"name":"<Demo>","width":6,"depth":4,"height":3}}))
            original=path.read_bytes()
            dest=Path(temp)/"preview.html"
            self.assertEqual(main(["--room",str(path),"--output",str(dest)]),0)
            report=dest.read_text()
            self.assertIn("&lt;Demo&gt;",report)
            self.assertEqual(report.count("<svg "),2)
            self.assertIn("0 virtuelle Leuchten",report)
            self.assertEqual(main(["--room",str(path),"--output",str(dest)]),2)
            self.assertEqual(dest.read_text(),report)
            self.assertEqual(main(["--room",str(path),"--output",str(path)]),2)
            self.assertEqual(path.read_bytes(),original)

    def test_synthetic_html_has_before_after(self):
        from JoLight.venue3d_report import render_report
        report=render_report(example_room())
        self.assertIn("1 geometrische Treffer",report)
        self.assertIn("0 geometrische Treffer",report)
        self.assertNotIn("<script",report)
        self.assertIn("alle Posen mit Seitenrolle Mitte",report)

    def test_patch_aware_preview_uses_real_sides_and_excludes_nonmoving(self):
        from JoLight.venue3d_report import snapshots
        from JoLight.fixtures import FixturePatch
        room=example_room()
        mover=room.fixtures.pop("Mover")
        room.objects.clear()
        for name,x,kind in (("Left",1,"moving_spot"),("Right",5,"moving_spot"),
                            ("Disabled",2,"moving_spot"),("Hazer",2.5,"haze"),
                            ("Effect",3,"effect"),("Orphan",4,"moving_spot")):
            room.fixtures[name]=replace(mover,name=name,x=x,kind=kind)
        patches=[FixturePatch("Left","spotone_11",1,side="left"),
                 FixturePatch("Right","spotone_11",12,side="right"),
                 FixturePatch("Disabled","spotone_11",23,enabled=False),
                 FixturePatch("Hazer","hz200_2",34),FixturePatch("Effect","superfly_5",36)]
        before,after=snapshots(room,"cross",patches=patches)
        self.assertEqual([x["name"] for x in before],["Left","Right"])
        self.assertEqual([x["name"] for x in after],["Left","Right"])
        self.assertGreater(before[0]["target"][0],3)
        self.assertLess(before[1]["target"][0],3)
        self.assertGreater(after[0]["target"][0],3)
        self.assertLess(after[1]["target"][0],3)
        fan,_=snapshots(room,"fan_out",patches=patches)
        self.assertLess(fan[0]["target"][0],3)
        self.assertGreater(fan[1]["target"][0],3)

    def test_combined_setup_cli_and_exclusion_note(self):
        from dataclasses import asdict
        from JoLight.venue3d_report import main
        room=example_room()
        fixture=room.fixtures["Mover"]
        raw={"patch":{"fixtures":[{"name":"Mover","profile":"spotone_11","address":1,"side":"left"},
              {"name":"Inactive","profile":"spotone_11","address":12,"enabled":False},
              {"name":"Fog","profile":"hz200_2","address":23},
              {"name":"Effect","profile":"superfly_5","address":25}]},
             "room":{"room":dict(name=room.name,width=room.width,depth=room.depth,height=room.height),
              "zones":[asdict(z) for z in room.zones.values()],
              "fixtures":[asdict(fixture),asdict(replace(fixture,name="Inactive"))],
              "objects":[asdict(o) for o in room.objects.values()]}}
        with TemporaryDirectory() as temp:
            path=Path(temp)/"setup.json"
            path.write_text(json.dumps(raw))
            original=path.read_bytes()
            dest=Path(temp)/"preview.html"
            self.assertEqual(main(["--setup",str(path),"--pattern","cross","--output",str(dest)]),0)
            report=dest.read_text()
            for value in ("1 virtuelle Leuchten","1 deaktiviert","1 manuell","1 ohne Bewegungsachsen"):
                self.assertIn(value,report)
            for name in ("Inactive","Fog","Effect"):
                self.assertNotIn(name,report)
            self.assertEqual(path.read_bytes(),original)

    def test_patch_aware_preview_rejects_missing_or_mismatched_moving_pose(self):
        from JoLight.venue3d_report import snapshots
        from JoLight.fixtures import FixturePatch
        room=example_room()
        with self.assertRaises(ValueError):
            snapshots(room,patches=[FixturePatch("Missing","spotone_11",1)])
        with self.assertRaises(ValueError):
            snapshots(room,patches=[FixturePatch("Mover","spotone_11",1,side="lef")])
        room.fixtures["Mover"]=replace(room.fixtures["Mover"],kind="effect")
        with self.assertRaises(ValueError):
            snapshots(room,patches=[FixturePatch("Mover","spotone_11",1)])
