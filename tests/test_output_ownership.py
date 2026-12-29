import threading
import time
import unittest

from JoLight.engine import LightingEngine
from JoLight.fixtures import FixturePatch
from JoLight.output_ownership import OutputOwner
from JoLight.outputs import NullOutput


class BlockingOutput(NullOutput):
    def __init__(self):
        super().__init__()
        self.frames = []
        self.bright_selected = threading.Event()
        self.release_bright = threading.Event()

    def send(self, dmx):
        frame = bytes(dmx)
        self.frames.append(frame)
        if frame[7] > 0 and not self.release_bright.is_set():
            self.bright_selected.set()
            self.release_bright.wait(2)
        super().send(frame)


class OutputOwnershipTests(unittest.TestCase):
    def make_engine(self, output=None):
        return LightingEngine([FixturePatch("Spot", "spotone_11", 1)], output or NullOutput())

    def test_priority_is_blackout_admin_manual_autonomous_normal(self):
        engine = self.make_engine()
        engine.claim_output_owner(OutputOwner.NORMAL_SHOW)
        engine.claim_output_owner(OutputOwner.AUTONOMOUS_TEST, preempt=True)
        engine.claim_output_owner(OutputOwner.MANUAL_OPERATOR, preempt=True)
        engine.claim_output_owner(OutputOwner.ADMIN_OVERRIDE, preempt=True)
        engine.claim_output_owner(OutputOwner.BLACKOUT, preempt=True)
        self.assertEqual(engine.output_owner, OutputOwner.BLACKOUT)
    def test_lower_or_equal_owner_cannot_preempt(self):
        engine = self.make_engine()
        engine.claim_output_owner(OutputOwner.MANUAL_OPERATOR)
        with self.assertRaises(PermissionError):
            engine.claim_output_owner(OutputOwner.AUTONOMOUS_TEST, preempt=True)
        with self.assertRaises(PermissionError):
            engine.claim_output_owner(OutputOwner.MANUAL_OPERATOR, preempt=True)
        self.assertEqual(engine.output_owner, OutputOwner.MANUAL_OPERATOR)

    def test_release_owner_cannot_leave_prepared_show_or_calibration_active(self):
        engine=self.make_engine()
        engine.activate_show()
        engine.release_output_owner(OutputOwner.NORMAL_SHOW)
        self.assertFalse(engine.state.show_active)
        owner=object()
        engine.acquire_test_override(owner)
        frame=bytearray(512);frame[7]=180
        engine.set_test_override(frame,owner=owner)
        engine.release_output_owner(OutputOwner.AUTONOMOUS_TEST)
        self.assertFalse(engine.test_override_active)
        self.assertIsNone(engine._test_override_owner)
        self.assertEqual(engine.output_owner,OutputOwner.NONE)

    def test_manual_claim_revokes_old_show_stop_transition(self):
        engine=self.make_engine()
        engine.enable_output_safely()
        engine.activate_show()
        engine._has_transmitted_frame=True
        engine._last_transmitted_dmx=bytes(512)
        engine.deactivate_show()
        self.assertIsNotNone(engine._show_stop_transition)
        before=engine._output_generation
        engine.claim_output_owner(OutputOwner.MANUAL_OPERATOR,preempt=True)
        self.assertIsNone(engine._show_stop_transition)
        self.assertGreater(engine._output_generation,before)

    def test_ownerless_override_must_acquire_valid_ownership(self):
        for owner in (OutputOwner.MANUAL_OPERATOR,OutputOwner.ADMIN_OVERRIDE):
            engine=self.make_engine()
            engine.enable_output_safely()
            engine.claim_output_owner(owner)
            with self.assertRaises(PermissionError):
                engine.set_test_override(bytes(512))
            self.assertFalse(engine.test_override_active)
            self.assertEqual(engine.output_owner,owner)
        engine=self.make_engine()
        engine.set_test_override(bytes(512))
        self.assertEqual(engine.output_owner,OutputOwner.AUTONOMOUS_TEST)
        engine.cancel_test_override()
        self.assertEqual(engine.output_owner,OutputOwner.NONE)

    def test_ownerless_override_can_preempt_normal_show_but_cannot_resume_it(self):
        engine=self.make_engine()
        engine.enable_output_safely()
        engine.activate_show()
        engine.set_test_override(bytes(512))
        self.assertFalse(engine.state.show_active)
        self.assertEqual(engine.output_owner,OutputOwner.AUTONOMOUS_TEST)
        engine.set_test_override(None)
        self.assertFalse(engine.state.show_active)
        self.assertEqual(engine.output_owner,OutputOwner.NONE)

    def test_manual_takeover_safe_darks_and_invalidates_autonomous_frame_before_owner_changes(self):
        output = BlockingOutput()
        engine = self.make_engine(output)
        engine.enable_output_safely()
        token = object()
        engine.acquire_test_override(token)
        frame = bytearray(engine.safe_dark_frame())
        frame[7] = 200
        engine.set_test_override(frame, owner=token)
        engine._running = True
        worker = threading.Thread(target=engine._run)
        worker.start()
        self.assertTrue(output.bright_selected.wait(1))

        finished = threading.Event()
        takeover = threading.Thread(target=lambda: (
            engine.claim_output_owner(OutputOwner.MANUAL_OPERATOR, preempt=True), finished.set()))
        takeover.start()
        time.sleep(0.03)
        self.assertFalse(finished.is_set())
        output.release_bright.set()
        self.assertTrue(finished.wait(1))
        engine._running = False
        worker.join(1); takeover.join(1)
        self.assertEqual(engine.output_owner, OutputOwner.MANUAL_OPERATOR)
        self.assertIsNone(engine._test_override)
        self.assertEqual(output.frames[-1][7], 0)


if __name__ == "__main__":
    unittest.main()
