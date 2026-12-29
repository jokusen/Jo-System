import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from JoLight import audio_loopback_check as check
from JoLight.audio import AudioAnalyzer


class FakeAnalyzer(AudioAnalyzer):
    def __init__(self, mode):
        super().__init__(loopback_only=True)
        self.mode = mode
        self.release = threading.Event()
        self.fixture_ready = threading.Event()

    def start(self, source_id, callback):
        super().start(source_id, callback)
        # A simulated frame/error must have been delivered before the short
        # measurement window starts. Do not rely on a thread being scheduled
        # within 20 ms while other CI tasks are running.
        if self.mode in ("signal", "silence", "failure"):
            if not self.fixture_ready.wait(2):
                raise RuntimeError("synthetic loopback fixture did not start")

    def available_loopbacks(self):
        return [('Windows-Systemaudio (Standard) – Test', 'pawp:1'),
                ('Systemaudio – Test (SoundCard)', 'sc:loop'),
                ('Mikrofon – Test (SoundCard)', 'sc:mic')]

    def _run_source(self):
        self.active_backend = 'synthetic'
        if self.mode == 'failure':
            self._signal_error(RuntimeError('private detail'))
            self.fixture_ready.set()
            return
        if self.mode == 'blocked':
            self.release.wait(3)
            return
        if self.mode != 'no_frames':
            data = np.zeros(2048) if self.mode == 'silence' else np.full(2048, .25)
            self._callback(self.process_block(data))
            self.fixture_ready.set()
        while self._running:
            time.sleep(.001)


class LoopbackCheckTests(unittest.TestCase):
    def test_explicit_loopbacks_only(self):
        a = FakeAnalyzer('silence')
        self.assertEqual([x[1] for x in check.list_loopbacks(a)], ['pawp:1', 'sc:loop'])
        with self.assertRaises(ValueError):
            check.run_check('sc:mic', analyzer=a, duration=.01)
        self.assertFalse(a.capture_active)

    def test_features_not_raw_audio(self):
        a = FakeAnalyzer('signal')
        result = check.run_check('pawp:1', analyzer=a, duration=.02)
        self.assertEqual(result.status, 'signal_detected')
        self.assertEqual(result.frames, 1)
        self.assertGreater(result.max_rms, .2)
        self.assertFalse(a.capture_active)

    def test_delayed_fixture_start_does_not_race_capture_window(self):
        original = FakeAnalyzer._run_source

        def delayed(analyzer):
            time.sleep(.04)
            return original(analyzer)

        with patch.object(FakeAnalyzer, "_run_source", delayed):
            result = check.run_check("pawp:1", analyzer=FakeAnalyzer("signal"), duration=.02)
        self.assertEqual(result.status, "signal_detected")
        self.assertEqual(result.frames, 1)

    def test_silence_distinct_from_no_frames(self):
        for mode, status in [('silence','low_signal'),('no_frames','no_frames')]:
            with self.subTest(mode=mode):
                result = check.run_check('sc:loop', analyzer=FakeAnalyzer(mode), duration=.02)
                self.assertEqual(result.status, status)

    def test_error_does_not_expose_backend_details(self):
        result = check.run_check('pawp:1', analyzer=FakeAnalyzer('failure'), duration=.02)
        self.assertEqual(result.status, 'capture_failed')
        self.assertNotIn('private detail', repr(result))

    def test_blocked_worker_disclosed_and_not_restarted(self):
        a = FakeAnalyzer('blocked')
        try:
            result = check.run_check('pawp:1', analyzer=a, duration=.01)
            self.assertEqual(result.status, 'cleanup_unconfirmed')
            self.assertTrue(a.capture_active)
            with self.assertRaises(ValueError):
                check.run_check('pawp:1', analyzer=a, duration=.01)
        finally:
            a.release.set()
            a.stop()
        self.assertFalse(a.capture_active)

    def test_soundcard_reidentified_as_mic_rejected_before_recorder(self):
        a = AudioAnalyzer(loopback_only=True)
        calls = []
        mic = SimpleNamespace(isloopback=False, recorder=lambda **kw: calls.append(kw))
        with patch.dict(sys.modules, {'soundcard':SimpleNamespace(get_microphone=lambda **kw:mic)}):
            with self.assertRaises(RuntimeError):
                a._run_soundcard('previously-loopback')
        self.assertEqual(calls, [])

    def test_wasapi_reidentified_as_nonloopback_rejected_before_open(self):
        calls = []
        class Device:
            def __enter__(self): return self
            def __exit__(self, *exc): pass
            def get_device_info_by_index(self, index):
                return {'isLoopbackDevice':False,'maxInputChannels':2}
            def open(self, **kw): calls.append(kw)
        a = AudioAnalyzer(loopback_only=True)
        with patch.dict(sys.modules, {'pyaudiowpatch':SimpleNamespace(PyAudio=Device)}):
            with self.assertRaises(RuntimeError):
                a._run_pyaudiowpatch(1)
        self.assertEqual(calls, [])

    def test_non_loopback_only_injected_analyzer_refused(self):
        with self.assertRaises(ValueError):
            check.run_check('sc:loop', analyzer=AudioAnalyzer(), duration=.01)


if __name__ == '__main__':
    unittest.main()
