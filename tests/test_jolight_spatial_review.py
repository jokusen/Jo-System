import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from JoLight.collision import first_beam_hit
from JoLight.models import ShowIntent
from JoLight.scan_import import load_scan
from JoLight.spatial import FixtureRef, Zone, VenueObject, spatial_metrics, target_point
from JoLight.spatial_demo import example_room
from JoLight.spatial_planner import SpatialPlanner


class SpatialReviewTests(unittest.TestCase):
    def test_stage_target_and_inverse_use_correct_zone(self):
        room = example_room()
        room.objects.clear()
        room.zones["stage"] = Zone("stage", "Stage", 0, 0, 6, 1)
        plan = SpatialPlanner(room)
        patch = FixtureRef("Mover")
        result = plan.apply(ShowIntent(position="stage"), patch, 0)
        self.assertEqual(result.target_original_xy, (3, .5))
        self.assertEqual(result.target_xy, (3, .5))
        back = target_point(room, patch, {"pan": result.target_pan, "tilt": result.target_tilt})
        for a,b in zip(back, (3, .5, 0)):
            self.assertAlmostEqual(a,b)

    def test_stage_obstacle_search_stays_in_stage_zone(self):
        room = example_room()
        room.objects.clear()
        room.fixtures["Mover"] = replace(room.fixtures["Mover"], x=3, y=5, z=2.5)
        room.zones["stage"] = Zone("stage", "Stage", 0, 0, 6, 1)
        room.objects["small"]=VenueObject("small","Blocker","box",3,1.5,0,.2,.2,2)
        patch=FixtureRef("Mover")
        out=SpatialPlanner(room).apply(ShowIntent(position="stage"),patch,0)
        self.assertEqual(out.target_original_xy, (3,.5))
        self.assertTrue(out.obstacle_avoided)
        self.assertTrue(room.zones["stage"].contains(*out.target_xy))
        self.assertIsNone(first_beam_hit(room,(3,5,2.5),(*out.target_xy,0)))

    def test_constant_speed_has_no_initial_window_acceleration(self):
        room=example_room()
        room.objects.clear()
        patch=FixtureRef("Mover")
        pose=room.fixtures["Mover"]
        values=[{"pan":pose.pan_center + i*.1/pose.pan_span_m*pose.pan_gain,
                 "tilt":pose.tilt_center} for i in range(8)]
        r=spatial_metrics(room,patch,values,20)
        self.assertAlmostEqual(r["target_speed_max_m_s"],2)
        self.assertAlmostEqual(r["target_accel_max_m_s2"],0,places=7)
        self.assertAlmostEqual(r["target_accel_mean_m_s2"],0,places=7)
        self.assertEqual(r["target_accel_sample_count"],4)
        self.assertEqual(spatial_metrics(room,patch,values[:3],20)["target_accel_sample_count"],0)

    def test_obj_and_ply_sampling_includes_tail(self):
        count=60000
        expected=(count-1)/10000
        with TemporaryDirectory() as d:
            root=Path(d)
            obj=root/"room.obj"; ply=root/"room.ply"
            obj.write_text("".join(f"v {i/10000} 0 {4.5 if i==5 else 0}\n" for i in range(count)))
            ply.write_text(f"ply\nformat ascii 1.0\nelement vertex {count}\nproperty float x\nproperty float y\nproperty float z\nend_header\n"+"".join(f"{i/10000} 0 {4.5 if i==5 else 0}\n" for i in range(count)))
            for path in (obj,ply):
                scan=load_scan(str(path),up_axis="Z")
                self.assertEqual(len(scan.points),50000)
                self.assertAlmostEqual(scan.width,expected)
                self.assertAlmostEqual(scan.height,4.5)

    def test_roomplan_yaw_and_rotated_bounds(self):
        c=math.sqrt(.5)
        columns=[[c,0,c,0],[0,1,0,0],[-c,0,c,0],[3,1,2,1]]
        row_major=[list(row) for row in zip(*columns)]
        transforms=([a for col in columns for a in col],columns,{"columns":columns},row_major)
        with TemporaryDirectory() as d:
            path=Path(d)/"room.json"
            for t in transforms:
                with self.subTest(transform=t):
                    path.write_text(json.dumps({"walls":[{"dimensions":[4,2,.2],"transform":t}]}))
                    scan=load_scan(str(path))
                    self.assertAlmostEqual(scan.objects[0]["rotation_deg"],45)
                    self.assertAlmostEqual(scan.width,4.2*c)
                    self.assertAlmostEqual(scan.depth,4.2*c)

    def test_roomplan_relative_elevation_is_origin_independent(self):
        def transform(y):
            return [1,0,0,0,0,1,0,0,0,0,1,0,0,y,0,1]
        with TemporaryDirectory() as d:
            path=Path(d)/"room.json"
            rows=[]
            for offset in (0,-2):
                path.write_text(json.dumps({"walls":[{"dimensions":[4,3,.1],"transform":transform(1.5+offset)}],
                    "objects":[{"category":"shelf","dimensions":[1,.5,.5],"transform":transform(2.25+offset)}]}))
                scan=load_scan(str(path))
                rows.append((scan.height, [o["z"] for o in scan.objects], scan.points))
            self.assertEqual(rows[0],rows[1])
            self.assertEqual(rows[0][1],[0,2])
