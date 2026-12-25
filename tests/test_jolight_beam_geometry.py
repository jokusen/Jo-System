import unittest
import math
from types import SimpleNamespace as NS

from JoLight.collision import first_beam_hit, beam_visibility
from JoLight.avoidance import find_clear_target


def obstacle(name, x=4, y=3, width=2, depth=.2, height=2.5,
             rotation_deg=0, beam_blocking=True, light_behavior="obstacle"):
    return NS(id=name, name=name, type="box", x=x, y=y, z=0,
              width=width, depth=depth, height=height, rotation_deg=rotation_deg,
              beam_blocking=beam_blocking, light_behavior=light_behavior)


def room(*objects):
    return NS(objects={o.id: o for o in objects})


class BeamGeometryTests(unittest.TestCase):
    origin = (4, 1, 2)
    target = (4, 5, 0)

    def test_wall_hit(self):
        found = first_beam_hit(room(obstacle("wall")), self.origin, self.target)
        self.assertIsNotNone(found)
        self.assertEqual(found.object_id, "wall")
        self.assertGreater(found.fraction, 0)
        self.assertLess(found.fraction, 1)

    def test_nonblocking_and_target_surface(self):
        for item in (obstacle("decor", beam_blocking=False),
                     obstacle("screen", light_behavior="target")):
            self.assertIsNone(first_beam_hit(room(item), self.origin, self.target))

    def test_origin_containing_mount_ignored(self):
        truss = obstacle("mount", y=1, depth=.4, height=2.4)
        self.assertIsNone(first_beam_hit(room(truss), self.origin, self.target))

    def test_rotated_box(self):
        found = first_beam_hit(room(obstacle("rotated", width=3, rotation_deg=45)),
                               (2,1,2), (6,5,0))
        self.assertIsNotNone(found)

    def test_nearest_obstacle_and_ignore(self):
        near, far = obstacle("near", y=2), obstacle("far", y=4)
        self.assertEqual(first_beam_hit(room(far,near), self.origin,self.target).object_id, "near")
        self.assertEqual(first_beam_hit(room(far,near), self.origin,self.target,
                         ignore_ids=("near",)).object_id,"far")

    def test_unblocked_and_zero_length(self):
        self.assertEqual(beam_visibility(room(), self.origin, self.target)["visible_fraction"], 1.)
        self.assertIsNone(first_beam_hit(room(obstacle("wall")), self.origin,self.origin))

    def test_alternate_target(self):
        site = room(obstacle("narrow", width=.4))
        zone = NS(x=2,y=4,width=4,depth=2)
        xy, hit, changed = find_clear_target(site,self.origin,(4,5),zone)
        self.assertTrue(changed)
        self.assertEqual(hit.object_id,"narrow")
        self.assertIsNone(first_beam_hit(site,self.origin,(*xy,0.)))
        self.assertTrue(2 <= xy[0] <= 6 and 4 <= xy[1] <= 6)

    def test_zone_inset_cannot_exceed_maximum_correction(self):
        site = room(obstacle("narrow", x=0, width=.1))
        zone = NS(x=0, y=4, width=10, depth=2)
        xy, hit, changed = find_clear_target(site, (0,1,2), (0,5), zone,
                                             max_radius=.1)
        self.assertFalse(changed)
        self.assertEqual(xy, (0,5))
        self.assertEqual(hit.object_id, "narrow")
        # A larger permitted radius still permits a clear target.
        xy, hit, changed = find_clear_target(site, (0,1,2), (0,5), zone,
                                             max_radius=.3)
        self.assertTrue(changed)
        self.assertLessEqual(math.dist(xy, (0,5)), .3 + 1e-9)
        self.assertIsNone(first_beam_hit(site, (0,1,2), (*xy,0.)))

    def test_no_alternate_target_preserves_blocker(self):
        site = room(obstacle("wide",width=20))
        xy, hit, changed = find_clear_target(site,self.origin,(4,5),NS(x=3,y=4,width=2,depth=2))
        self.assertFalse(changed)
        self.assertEqual(xy,(4,5))
        self.assertIsNotNone(hit)


if __name__ == "__main__":
    unittest.main()
