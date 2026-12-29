import unittest
from pathlib import Path

from JoLight.engine import LightingEngine
from JoLight.fixtures import FixturePatch
from JoLight.outputs import NullOutput
from JoLight.test_models import BuildIdentity
from JoLight.test_profiles import load_test_profile
from JoLight.test_runtime_services import TestRuntimeServices, runtime_readiness, static_preflight


class SpyCamera:
    def __init__(self):
        self.connect_calls = 0
        self.capture_calls = 0
        self.closed = False

    def connect(self):
        self.connect_calls += 1
        return self.status()

    def status(self):
        return {
            "connected": self.connect_calls > 0,
            "calcam": {"connected": True, "device_id": "synthetic-calcam"},
            "kicam_left": {"connected": True, "device_id": "synthetic-left"},
            "kicam_right": {"connected": True, "device_id": "synthetic-right"},
            "errors": {},
        }

    def capture(self, **kwargs):
        self.capture_calls += 1
        raise AssertionError("preflight/readiness must not capture")

    def close(self):
        self.closed = True


class SpyPower:
    def __init__(self):
        self.set_calls = 0

    def set_power(self, channel_id, enabled):
        self.set_calls += 1
        raise AssertionError("power must not be switched")


class TestServicesTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parents[1]
        self.profile = load_test_profile(root / "JoLight" / "examples" / "lab_dry_run" / "test_profile.json")
        self.output = NullOutput()
        self.engine = LightingEngine([FixturePatch("Spot", "spotone_11", 1)], self.output)
        self.camera = SpyCamera()
        self.power = SpyPower()
        self.services = TestRuntimeServices(
            self.engine, self.camera, self.power, "rig", "null",
            BuildIdentity("test", "a" * 40),
        )

    def test_static_preflight_has_no_camera_output_or_power_side_effects(self):
        health = static_preflight(self.services, self.profile)
        self.assertTrue(all(item.ready for item in health))
        self.assertEqual(self.camera.connect_calls, 0)
        self.assertEqual(self.camera.capture_calls, 0)
        self.assertEqual(self.power.set_calls, 0)
        self.assertEqual(self.output.last, bytes(512))
    def test_runtime_readiness_connects_cameras_but_never_sends_or_switches_power(self):
        self.engine.enable_output_safely()
        health = runtime_readiness(self.services, self.profile)
        by_name = {item.name: item for item in health}
        self.assertEqual(self.camera.connect_calls, 1)
        self.assertTrue(by_name["camera:calcam"].ready)
        self.assertTrue(by_name["camera:kicam_left"].ready)
        self.assertTrue(by_name["camera:kicam_right"].ready)
        self.assertTrue(by_name["central_output"].ready)
        self.assertEqual(self.power.set_calls, 0)
        self.assertEqual(self.output.last, bytes(512))

    def test_power_none_never_calls_set_power(self):
        static_preflight(self.services, self.profile)
        runtime_readiness(self.services, self.profile)
        self.assertEqual(self.power.set_calls, 0)


if __name__ == "__main__":
    unittest.main()
