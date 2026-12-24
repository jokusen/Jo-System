import unittest
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from dataclasses import replace

from JoLight.spatial import FixtureRef, RoomModel, Zone, FixturePose, VenueObject, target_point, spatial_metrics
from JoLight.spatial_demo import example_room
from JoLight.collision import first_beam_hit
from JoLight.models import ShowIntent
from JoLight.spatial import RoomModel
from JoLight.spatial_planner import SpatialPlanner


class SpatialPlannerTests(unittest.TestCase):
    def setUp(self):
        self.room=example_room()
        self.room.objects.clear()
        self.room.fixtures['Mover'] = replace(self.room.fixtures['Mover'], pan_gain=2.0)
        self.planner=SpatialPlanner(self.room)
        self.spot=FixtureRef('Mover', 'left')

    def test_zone_center_round_trip(self):
        intent=ShowIntent(position='dancefloor_center',movement=.7)
        point=self.planner.semantic_target(intent,self.spot,0.0)
        zone=self.room.zones['dancefloor']
        self.assertAlmostEqual(point[0],zone.center[0],places=6)
        self.assertAlmostEqual(point[1],zone.center[1],places=6)
        norm=self.planner.normalized_target(self.spot,point)
        self.assertIsNotNone(norm)
        pose=self.room.fixtures[self.spot.name]
        self.assertAlmostEqual(norm[0],pose.pan_center,places=6)
        self.assertAlmostEqual(norm[1],pose.tilt_center,places=6)

    def test_all_patterns_stay_inside_target_zone(self):
        patterns=['static','slow_fan','fan_out','cross','cross_sweep','orbit_slow','dancefloor_center']
        zone=self.room.zones['dancefloor']
        for pat in patterns:
            for i in range(400):
                point=self.planner.semantic_target(ShowIntent(position=pat,movement=.95),self.spot,i*.05)
                self.assertTrue(zone.contains(*point),f'{pat} escaped at {point}')

    def test_left_right_fan_is_mirrored(self):
        left=self.spot
        right=replace(left,name=left.name,side='right')
        # same room pose on purpose: test only semantic pattern symmetry
        intent=ShowIntent(position='fan_out',movement=.8)
        lp=self.planner.semantic_target(intent,left,0.0)
        rp=self.planner.semantic_target(intent,right,0.0)
        cx=self.room.zones['dancefloor'].center[0]
        self.assertAlmostEqual(lp[0]+rp[0],2*cx,places=6)
        self.assertAlmostEqual(lp[1],rp[1],places=6)

    def test_apply_injects_normalized_targets_without_dmx(self):
        out=self.planner.apply(ShowIntent(position='cross_sweep',movement=.6),self.spot,1.3)
        self.assertIsNotNone(out.target_pan)
        self.assertIsNotNone(out.target_tilt)
        self.assertIsNotNone(out.target_xy)
        self.assertGreaterEqual(out.target_pan,0.04); self.assertLessEqual(out.target_pan,.96)
        self.assertGreaterEqual(out.target_tilt,0.02); self.assertLessEqual(out.target_tilt,.96)


    def test_default_spot_gain_produces_useful_show_range(self):
        vals=[]
        for i in range(500):
            out=self.planner.apply(ShowIntent(position='cross_sweep',movement=.9),self.spot,i*.04)
            vals.append(out.target_pan)
        self.assertGreater(max(vals)-min(vals),.10)


    def test_existing_obstacle_avoidance(self):
        room = example_room()
        patch = FixtureRef("Mover")
        planner = SpatialPlanner(room)
        out = planner.apply(ShowIntent(position="dancefloor_center"), patch, 0)
        self.assertEqual(out.target_original_xy, room.zones["dancefloor"].center)
        self.assertTrue(out.obstacle_avoided)
        self.assertNotEqual(out.target_xy, out.target_original_xy)
        pose = room.fixtures["Mover"]
        self.assertIsNone(first_beam_hit(room, (pose.x,pose.y,pose.z), (*out.target_xy,0)))
        back = target_point(room, patch, {"pan":out.target_pan,"tilt":out.target_tilt})
        for a,b in zip(back, (*out.target_xy,0)):
            self.assertAlmostEqual(a,b)
        metrics = spatial_metrics(room, patch, [{"pan":out.target_pan, "tilt":out.target_tilt}], 20)
        self.assertEqual(metrics["beam_blocked_pct"], 0)
        self.assertEqual(metrics["target_zone_hit_pct"], 100)

    def test_blockage_not_resolved(self):
        room = example_room()
        room.objects["box"] = VenueObject("box", "Barrier", "wall", 3, 1.5, 0, 6, .4, 3.2)
        out = SpatialPlanner(room).apply(ShowIntent(position="zone_center"), FixtureRef("Mover"), 0)
        self.assertFalse(out.obstacle_avoided)
        self.assertEqual(out.target_xy, out.target_original_xy)
        self.assertEqual(out.obstacle_name, "Barrier")

    def test_missing_fixture_returns_unchanged(self):
        intent = ShowIntent()
        self.assertIs(self.planner.apply(intent, FixtureRef("unknown"), 0), intent)

    def test_trusted_local_room_json(self):
        raw = {"room":{"name":"Synthetic","width":6,"depth":6},
               "zones":[{"name":"room","x":0,"y":0,"width":6,"depth":6}],
               "fixtures":[{"name":"Example","x":1,"y":1,"kind":"moving_spot"}]}
        with TemporaryDirectory() as temp:
            path = Path(temp)/"room.json"
            path.write_text(json.dumps(raw))
            room=RoomModel.load(str(path))
            self.assertEqual(SpatialPlanner(room).semantic_target(ShowIntent(position="static"), FixtureRef("Example"), 0), (3,3))

    def test_metrics_motion(self):
        pose = self.room.fixtures["Mover"]
        states = [{"pan":pose.pan_center, "tilt":pose.tilt_center},
                  {"pan":pose.pan_center+.1, "tilt":pose.tilt_center}]
        result = spatial_metrics(self.room, self.spot, states, 20)
        self.assertAlmostEqual(result["target_path_length_m"], .35)
        self.assertAlmostEqual(result["target_speed_max_m_s"], 7.0)
