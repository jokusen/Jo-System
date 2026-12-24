import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

NUMPY_AVAILABLE = importlib.util.find_spec("numpy") is not None


@unittest.skipUnless(NUMPY_AVAILABLE, "optional NumPy audio dependency")
class AudioFileTests(unittest.TestCase):
    def make_wav(self, root, frequency=100, channels=1, width=2):
        import numpy as np
        path = Path(root) / "input.wav"
        sample = (12000 * np.sin(2 * np.pi * frequency * np.arange(4800) / 48000)).astype("<i2")
        if channels == 2:
            sample = np.repeat(sample, 2)
        with wave.open(str(path), "wb") as file:
            file.setparams((channels, width, 48000, 0, "NONE", "not compressed"))
            file.writeframes(sample.tobytes())
        return path

    def test_audio_file_cli_and_input_preservation(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.make_wav(root)
            before = path.read_bytes()
            run = subprocess.run([sys.executable, "-m", "JoLight.audio_file", str(path)],
                                 capture_output=True, text=True, check=True)
            rows = [json.loads(line) for line in run.stdout.splitlines()]
            self.assertEqual(len(rows), 3)
            self.assertEqual([r["timestamp"] for r in rows], [0, 2048/48000, 4096/48000])
            self.assertTrue(all(r["bass"] > r["mid"] and r["bass"] > r["high"] for r in rows))
            self.assertTrue(all(.20 < r["rms"] < .30 for r in rows))
            self.assertEqual(path.read_bytes(), before)

    def test_stereo_and_high_frequency(self):
        from JoLight.audio_file import analyze_wav
        with tempfile.TemporaryDirectory() as root:
            path = self.make_wav(root, frequency=5000, channels=2)
            rows = list(analyze_wav(path))
            self.assertEqual(len(rows), 3)
            self.assertGreater(rows[0].high, rows[0].bass)
            self.assertGreater(rows[0].high, rows[0].mid)

    def test_reject_unsupported_width(self):
        from JoLight.audio_file import analyze_wav
        with tempfile.TemporaryDirectory() as root:
            path = self.make_wav(root, width=1)
            with self.assertRaises(ValueError):
                list(analyze_wav(path))

    def test_empty_and_malformed_file(self):
        from JoLight.audio_file import analyze_wav
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "empty.wav"
            with wave.open(str(path), "wb") as file:
                file.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                file.writeframes(b"")
            self.assertEqual(list(analyze_wav(path)), [])
            path.write_bytes(b"not a wave file")
            run = subprocess.run([sys.executable, "-m", "JoLight.audio_file", str(path)],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)
            self.assertEqual(run.stdout, "")

    def test_silence_and_bpm_estimation(self):
        import numpy as np
        from JoLight.audio import AudioAnalyzer
        analyzer = AudioAnalyzer()
        silence = analyzer.process_block(np.zeros(2048), timestamp=0)
        self.assertLess(silence.energy, .001)
        self.assertFalse(silence.beat)
        self.assertEqual(silence.bpm, 0)
        # Repeated abrupt bass bursts over silent blocks; deterministic audio time.
        t = np.arange(2048) / 48000
        burst = .6 * np.sin(2 * np.pi * 100 * t)
        beats = []
        for i in range(180):
            features = analyzer.process_block(burst if i % 12 == 0 else np.zeros(2048),
                                              timestamp=(i+1)*2048/48000)
            if features.beat:
                beats.append(features)
        self.assertGreaterEqual(len(beats), 4)
        self.assertAlmostEqual(beats[-1].bpm, 117.1875, places=5)
        self.assertGreater(beats[-1].beat_confidence, .9)

    def test_silent_wav_has_zero_spectral_bands(self):
        from JoLight.audio_file import analyze_wav
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "silence.wav"
            with wave.open(str(path), "wb") as file:
                file.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                file.writeframes(bytes(4096))
            row, = analyze_wav(path)
            self.assertEqual((row.bass, row.mid, row.high), (0., 0., 0.))

    def test_oversized_riff_chunk_reports_invalid_input(self):
        import struct
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "broken.wav"
            path.write_bytes(b"RIFF" + struct.pack("<I", 12) + b"WAVEJUNK"
                             + struct.pack("<I", 100))
            run = subprocess.run([sys.executable, "-m", "JoLight.audio_file", str(path)],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertEqual(run.stdout, "")
            self.assertIn("WAV-Auswertung abgebrochen:", run.stderr)
            self.assertNotIn("Traceback", run.stderr)

    def test_blocked_capture_cannot_restart_before_worker_exits(self):
        import threading
        from unittest.mock import patch
        from JoLight.audio import AudioAnalyzer
        analyzer = AudioAnalyzer()
        entered, release = threading.Event(), threading.Event()

        def blocked():
            entered.set()
            release.wait(5)

        with patch.object(analyzer, "_run_source", side_effect=blocked) as backend:
            analyzer.start("first", lambda row: None)
            old = analyzer._thread
            try:
                self.assertTrue(entered.wait(2))
                analyzer.stop()
                self.assertTrue(old.is_alive())
                analyzer.start("second", lambda row: None)
                self.assertIs(analyzer._thread, old)
                self.assertFalse(analyzer._running)
                self.assertEqual(backend.call_count, 1)
            finally:
                release.set()
                old.join(2)
                analyzer.stop()
            analyzer.start("second", lambda row: None)
            analyzer._thread.join(2)
            analyzer.stop()
            self.assertEqual(backend.call_count, 2)

    def test_stopped_soundcard_discards_late_block(self):
        import threading
        from contextlib import nullcontext
        from types import SimpleNamespace
        from unittest.mock import patch
        import numpy as np
        from JoLight.audio import AudioAnalyzer
        analyzer = AudioAnalyzer()
        entered, release = threading.Event(), threading.Event()
        records = []

        def record(**kwargs):
            entered.set()
            release.wait(5)
            return np.ones((2048, 2), dtype=np.float32)

        mic = SimpleNamespace(recorder=lambda **kw: nullcontext(SimpleNamespace(record=record)))
        fake = SimpleNamespace(get_microphone=lambda **kw: mic)
        with patch.dict(sys.modules, {"soundcard": fake}):
            analyzer.start("sc:example", records.append)
            old = analyzer._thread
            try:
                self.assertTrue(entered.wait(2))
                analyzer.stop()
            finally:
                release.set()
                old.join(2)
                analyzer.stop()
            self.assertFalse(old.is_alive())
            self.assertEqual(records, [])
