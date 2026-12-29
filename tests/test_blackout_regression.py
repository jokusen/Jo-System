"""BLACKOUT regressions: real engine scheduling, in-memory NullOutput only."""
import threading
import unittest
from unittest.mock import patch

from JoLight.engine import LightingEngine
from JoLight.fixtures import FixturePatch
from JoLight.models import ShowIntent
from JoLight.outputs import NullOutput
from JoLight.output_ownership import OutputOwner


class RecordingOutput(NullOutput):
    def __init__(self):
        super().__init__()
        self.frames = []
        self.after_send = None
        self.error = None

    def send(self, dmx):
        if self.error is not None:
            raise self.error
        super().send(dmx)
        self.frames.append(bytes(dmx))
        if self.after_send is not None:
            self.after_send()


class BlackoutRegressionTests(unittest.TestCase):
    def setUp(self):
        self.output = RecordingOutput()
        self.engine = LightingEngine([FixturePatch("test-spot", "spotone_11", 1)], self.output)
        self.engine.enable_output_safely()
        self.engine.activate_show()
        self.intent = ShowIntent(mode="Party", scene="Party", intensity=0.7,
                                 movement=0.4, target_pan=0.61, target_tilt=0.43,
                                 strobe=0, haze=0)
        self.engine.set_intent(self.engine.latest_features, self.intent)
        self._one_tick()
        self.assertGreater(self.output.frames[-1][7], 0)
        self.position = self.output.frames[-1][:4]

    def _one_tick(self):
        # Terminate after the real worker hands one frame to NullOutput.
        self.output.after_send = lambda: setattr(self.engine, "_running", False)
        self.engine._running = True
        try:
            self.engine._run()
        finally:
            self.engine._running = False
            self.output.after_send = None

    def _delayed_tick(self, during_delay, *, override=False):
        selected = threading.Event()
        release = threading.Event()
        errors = []
        original_render = self.engine.render_frame
        pending = None
        if override:
            frame = bytearray(self.engine.safe_dark_frame())
            frame[7] = 210
            self.engine.set_test_override(frame)
            pending = self.engine._test_override

        def pause(frame):
            selected.set()
            if not release.wait(2):
                raise TimeoutError("Test did not release selected frame")
            # Finish the real iteration even if the corrected gate drops it.
            self.engine._running = False
            return frame

        def render(intent, now):
            return pause(original_render(intent, now))

        def copy_override(value):
            frame = bytearray(value)
            if value is pending and threading.current_thread() is worker:
                return pause(frame)
            return frame

        def run():
            try:
                self.engine._run()
            except Exception as exc:
                errors.append(exc)

        worker = threading.Thread(target=run)
        self.engine._running = True
        context = patch("JoLight.engine.bytearray", copy_override, create=True) if override else patch.object(
            self.engine, "render_frame", render)
        with context:
            worker.start()
            try:
                self.assertTrue(selected.wait(2), "Worker did not select its pending frame")
                during_delay()
                marker = len(self.output.frames)
            finally:
                release.set()
                worker.join(2)
                self.engine._running = False
            self.assertFalse(worker.is_alive(), "Engine worker did not finish")
            self.assertEqual(errors, [])
        return self.output.frames[marker:]

    def test_blackout_release_requires_new_show_activation(self):
        self.engine.set_blackout(True)
        self.engine.set_blackout(False)
        self._one_tick()
        self.assertEqual(self.output.frames[-1][7], 0, "Old show resumed without a new activation")
        self.assertFalse(self.engine.state.show_active)
        self.assertEqual(self.output.frames[-1][:4], self.position)

    def test_delayed_normal_frame_is_dropped_during_blackout(self):
        frames = self._delayed_tick(lambda: self.engine.set_blackout(True))
        self.assertTrue(self.engine.state.blackout)
        self.assertEqual(frames, [], "Cached bright frame overtook BLACKOUT")
        self.assertEqual(self.output.frames[-1][7], 0)
        self.assertEqual(self.output.frames[-1][:4], self.position)

    def test_delayed_normal_frame_stays_invalid_after_blackout_release(self):
        def blackout_and_release():
            self.engine.set_blackout(True)
            self.engine.set_blackout(False)
        frames = self._delayed_tick(blackout_and_release)
        self.assertEqual(frames, [], "Releasing BLACKOUT revived a pre-BLACKOUT frame")

    def test_queued_override_is_dropped_during_blackout(self):
        frames = self._delayed_tick(lambda: self.engine.set_blackout(True), override=True)
        self.assertEqual(frames, [], "Queued override bypassed BLACKOUT")
        self.assertFalse(self.engine.test_override_active)

    def test_queued_override_stays_invalid_after_blackout_release(self):
        def blackout_and_release():
            self.engine.set_blackout(True)
            self.engine.set_blackout(False)
        frames = self._delayed_tick(blackout_and_release, override=True)
        self.assertEqual(frames, [], "Releasing BLACKOUT revived a queued override")

    def test_cancelled_queued_override_cannot_overtake_dark_cleanup(self):
        frames = self._delayed_tick(lambda: self.engine.cancel_test_override(), override=True)
        self.assertEqual(frames, [], "Cancelled queued override overtook dark cleanup")

    def test_delayed_frame_stays_invalid_after_output_disable_and_rearm(self):
        def disable_and_rearm():
            self.engine.disable_output_safely()
            self.engine.enable_output_safely()
        frames = self._delayed_tick(disable_and_rearm)
        self.assertEqual(frames, [], "Rearming output revived a discarded show frame")

    def test_show_selected_during_blackout_does_not_start_on_release(self):
        self.engine.set_blackout(True)
        self.engine.activate_show()
        self.engine.set_intent(self.engine.latest_features, self.intent)
        self._one_tick()
        self.assertEqual(self.output.frames[-1][7], 0)
        self.engine.set_blackout(False)
        self._one_tick()
        self.assertEqual(self.output.frames[-1][7], 0, "Show armed during BLACKOUT resumed on release")

    def test_output_arming_cannot_release_blackout(self):
        self.engine.set_blackout(True)
        self.engine.enable_output_safely()
        self.assertTrue(self.engine.state.blackout)
        with self.assertRaises(RuntimeError):
            self.engine.set_test_override(bytes([255]) * 512)
        self._one_tick()
        self.assertEqual(self.output.frames[-1][7], 0)
        self.assertEqual(self.output.frames[-1][:4], self.position)

    def test_dark_send_failure_keeps_blackout_latched_and_show_stopped(self):
        self.output.error = OSError("simulated output failure")
        self.engine.set_blackout(True)
        self.assertTrue(self.engine.state.blackout)
        self.assertFalse(self.engine.state.show_active)
        self.output.error = None
        self._one_tick()
        self.assertEqual(self.output.frames[-1][7], 0)

    def test_blackout_before_first_output_sends_no_blind_frame(self):
        output = RecordingOutput()
        engine = LightingEngine([FixturePatch("test-spot", "spotone_11", 1)], output)
        engine.enable_output_safely()
        engine.set_blackout(True)
        engine.set_blackout(False)
        self.assertEqual(output.frames, [])
        self.assertFalse(engine.state.show_active)

    def test_blackout_owner_release_is_none_and_never_resumes_show(self):
        self.engine.set_blackout(True)
        self.assertEqual(self.engine.output_owner, OutputOwner.BLACKOUT)
        self.engine.set_blackout(False)
        self.assertEqual(self.engine.output_owner, OutputOwner.NONE)
        self.assertFalse(self.engine.state.show_active)


if __name__ == "__main__":
    unittest.main()
