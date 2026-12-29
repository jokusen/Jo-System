"""Fresh-camera lease on the existing engine test owner; no physical devices."""
import time
import unittest
from JoLight.engine import LightingEngine
from JoLight.models import ShowIntent
from JoLight.outputs import NullOutput
from JoLight.simulator import example_setup
from JoLight.output_ownership import OutputOwner


class VisionOwnedTimeout(unittest.TestCase):
    def make(self):
        patches,room=example_setup()
        engine=LightingEngine(patches,NullOutput(),room=room)
        self.addCleanup(engine.stop)
        engine.enable_output_safely()
        engine.start()
        return engine

    def test_owner_expires_without_fresh_camera_renewal(self):
        engine=self.make();owner=object()
        engine.acquire_test_override(owner,lease_timeout_s=.08)
        frame=engine.fixture_test_frame("Virtual spot",ShowIntent(intensity=.2),allow_position_takeover=True)
        engine.set_test_override(frame,owner=owner)
        end=time.monotonic()+1.
        while engine.output_owner is not OutputOwner.NONE and time.monotonic()<end:
            time.sleep(.01)
        self.assertEqual(engine.output_owner,OutputOwner.NONE)
        self.assertFalse(engine.test_override_active)
        with self.assertRaises((PermissionError,RuntimeError)):
            engine.set_test_override(frame,owner=owner)

    def test_nonblocking_transmission_ack_is_owner_and_generation_bound(self):
        engine=self.make();owner=object()
        engine.acquire_test_override(owner,lease_timeout_s=.5)
        frame=engine.fixture_test_frame("Virtual spot",ShowIntent(intensity=.2),allow_position_takeover=True)
        generation=engine.set_test_override(frame,owner=owner)
        end=time.monotonic()+.4
        while not engine.test_override_transmitted(generation,owner) and time.monotonic()<end:
            time.sleep(.005)
        self.assertTrue(engine.test_override_transmitted(generation,owner))
        self.assertFalse(engine.test_override_transmitted(generation,object()))
        receipt=engine.test_override_receipt_time(generation,owner)
        self.assertIsNotNone(receipt)
        self.assertLessEqual(receipt,time.monotonic())
        self.assertIsNone(engine.test_override_receipt_time(generation,object()))
        time.sleep(.04)
        self.assertEqual(engine.test_override_receipt_time(generation,owner),receipt)
        engine.cancel_test_override(owner=owner)
        self.assertFalse(engine.test_override_transmitted(generation,owner))
        self.assertIsNone(engine.test_override_receipt_time(generation,owner))

    def test_renew_only_current_owner_and_blackout_revokes(self):
        engine=self.make(); owner=object()
        engine.acquire_test_override(owner,lease_timeout_s=.5)
        with self.assertRaises((PermissionError,RuntimeError)):
            engine.renew_test_override(object())
        engine.renew_test_override(owner)
        engine.set_blackout(True)
        engine.set_blackout(False)
        with self.assertRaises((PermissionError,RuntimeError)):
            engine.renew_test_override(owner)
        self.assertEqual(engine.output_owner,OutputOwner.NONE)


if __name__=="__main__":
    unittest.main()
