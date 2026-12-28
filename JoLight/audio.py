from __future__ import annotations
import math
import os
import threading
import time
from collections import deque
from typing import Callable, Optional

import numpy as np

from .models import AudioFeatures


class AudioAnalyzer:
    """Real-time audio feature extractor.

    Uses the optional `soundcard` package for WASAPI loopback on Windows.
    If unavailable, the GUI can still run in Demo mode.
    """

    def __init__(self, samplerate: int = 48000, blocksize: int = 2048, *, loopback_only: bool = False):
        if type(loopback_only) is not bool:
            raise ValueError("loopback_only must be boolean")
        self._loopback_only = loopback_only
        self.samplerate = int(samplerate)
        self.blocksize = int(blocksize)
        self._running = False
        self._lifecycle_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._callback: Optional[Callable[[AudioFeatures], None]] = None
        self._prev_mag: Optional[np.ndarray] = None
        self._flux_history = deque(maxlen=90)
        self._beat_times = deque(maxlen=16)
        self._last_beat = 0.0
        self._rms_ref = 0.03
        self._device_id: Optional[str] = None
        self.last_error: str = ""
        self.active_backend: str = ""

    @property
    def loopback_only(self) -> bool:
        return self._loopback_only

    @property
    def capture_active(self) -> bool:
        """Whether the capture worker has actually exited, not just been stopped."""
        with self._lifecycle_lock:
            return self._thread is not None and self._thread.is_alive()

    @staticmethod
    def available_loopbacks() -> list[tuple[str, str]]:
        """Return user-facing audio sources as ``(label, source_token)``.

        On Windows we prefer PyAudioWPatch WASAPI loopback. It opens the
        rendering endpoint in normal shared loopback mode and therefore can
        analyse Spotify, Windows Media Player, browsers etc. while they keep
        playing normally. ``soundcard`` stays as a fallback and for physical
        microphones.
        """
        out: list[tuple[str, str]] = []
        seen: set[str] = set()

        def add(label: str, token: str) -> None:
            if token in seen:
                return
            seen.add(token)
            out.append((label, token))

        if os.name == "nt":
            try:
                import pyaudiowpatch as pyaudio
                with pyaudio.PyAudio() as pa:
                    try:
                        default = pa.get_default_wasapi_loopback()
                    except Exception:
                        default = None
                    if default:
                        idx = int(default["index"])
                        add(f"Windows-Systemaudio (Standard) – {default['name']} [empfohlen]", f"pawp:{idx}")
                    try:
                        for dev in pa.get_loopback_device_info_generator():
                            idx = int(dev["index"])
                            add(f"Windows-Systemaudio – {dev['name']}", f"pawp:{idx}")
                    except Exception:
                        pass
            except Exception:
                pass

        try:
            import soundcard as sc
            for mic in sc.all_microphones(include_loopback=True):
                name = str(mic.name)
                ident = str(getattr(mic, "id", name))
                is_loop = bool(getattr(mic, "isloopback", False))
                kind = "Systemaudio" if is_loop else "Mikrofon"
                add(f"{kind} – {name} (SoundCard)", f"sc:{ident}")
        except Exception:
            pass
        return out

    def start(self, source_id: str, callback: Callable[[AudioFeatures], None]) -> None:
        # A backend read can outlive stop's bounded join. Never let a new
        # start reactivate that worker or replace its callback/source.
        with self._lifecycle_lock:
            if self._running:
                return
            if self._thread is not None and self._thread.is_alive():
                self.last_error = "Vorherige Audioaufnahme beendet sich noch"
                return
            self._callback = callback
            self._device_id = source_id
            self.last_error = ""
            self.active_backend = ""
            self._running = True
            self._thread = threading.Thread(target=self._run_source, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lifecycle_lock:
            self._running = False
            worker = self._thread
        # Do not hold the lifecycle lock during join: a callback can stop
        # its own worker, and competing stop/start calls must not deadlock.
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=1.0)
        with self._lifecycle_lock:
            if self._thread is worker and worker is not None and not worker.is_alive():
                self._thread = None

    def _signal_error(self, exc: Exception) -> None:
        self.last_error = f"{type(exc).__name__}: {exc}"
        self.active_backend = ""
        if self._callback:
            # Negative timestamp is used by GUI as an error sentinel.
            self._callback(AudioFeatures(timestamp=-1.0, bpm=0.0, beat_confidence=0.0,
                                         spectral_flux=0.0, rms=0.0, peak=0.0,
                                         energy=0.0, bass=0.0, mid=0.0, high=0.0,
                                         beat=False))
        self._running = False

    def _run_source(self) -> None:
        try:
            token = self._device_id or ""
            if token.startswith("pawp:"):
                self._run_pyaudiowpatch(int(token.split(":", 1)[1]))
            elif token.startswith("sc:"):
                self._run_soundcard(token.split(":", 1)[1])
            else:
                # Backwards compatibility with v1.9.6/v1.9.7 saved/display names.
                self._run_soundcard(token)
        except Exception as exc:
            if self._running:
                self._signal_error(exc)
        finally:
            self._running = False

    def _run_pyaudiowpatch(self, device_index: int) -> None:
        import pyaudiowpatch as pyaudio
        with pyaudio.PyAudio() as pa:
            dev = pa.get_device_info_by_index(int(device_index))
            if self._loopback_only and dev.get("isLoopbackDevice") is not True:
                raise RuntimeError("Selected WASAPI endpoint is not a loopback")
            channels = max(1, int(dev.get("maxInputChannels") or 2))
            # Use the endpoint's native shared-mode rate. This is important when
            # Spotify/Windows Player has already opened the device at 44.1/48 kHz.
            rate = int(round(float(dev.get("defaultSampleRate") or self.samplerate)))
            self.samplerate = rate
            frames = max(512, min(4096, int(self.blocksize)))
            with pa.open(format=pyaudio.paInt16, channels=channels, rate=rate,
                         frames_per_buffer=frames, input=True,
                         input_device_index=int(device_index)) as stream:
                self.active_backend = "WASAPI Loopback (PyAudioWPatch)"
                while self._running:
                    raw = stream.read(frames, exception_on_overflow=False)
                    if not self._running:
                        break
                    if not raw:
                        continue
                    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                    if channels > 1:
                        usable = (len(x) // channels) * channels
                        if usable <= 0:
                            continue
                        x = x[:usable].reshape(-1, channels)
                        # The first stereo pair is the useful program mix on the
                        # common Windows endpoints; avoid attenuating it by averaging
                        # many unused surround channels.
                        x = x[:, :min(2, channels)].mean(axis=1)
                    f = self.process_block(x)
                    if self._running and self._callback:
                        self._callback(f)

    def _run_soundcard(self, device_ref: str | None = None) -> None:
        import soundcard as sc
        mic = None
        if device_ref:
            try:
                mic = sc.get_microphone(id=device_ref, include_loopback=True)
            except Exception:
                pass
        if mic is None:
            mics = sc.all_microphones(include_loopback=True)
            mic = next((m for m in mics if str(m.name) == device_ref or str(getattr(m, "id", "")) == device_ref), None)
        if mic is None:
            raise RuntimeError(f"Audioquelle nicht gefunden: {device_ref}")
        if self._loopback_only and getattr(mic, "isloopback", None) is not True:
            raise RuntimeError("Selected SoundCard endpoint is not a loopback")
        with mic.recorder(samplerate=self.samplerate, channels=2,
                          blocksize=self.blocksize) as rec:
            self.active_backend = "WASAPI Loopback (SoundCard)" if bool(getattr(mic, "isloopback", False)) else "SoundCard Mikrofon"
            while self._running:
                data = rec.record(numframes=self.blocksize)
                if not self._running:
                    break
                if data is None or len(data) == 0:
                    continue
                mono = np.asarray(data, dtype=np.float32)
                if mono.ndim > 1:
                    mono = mono.mean(axis=1)
                f = self.process_block(mono)
                if self._running and self._callback:
                    self._callback(f)

    def process_block(self, mono: np.ndarray, timestamp: float | None = None) -> AudioFeatures:
        """Analyze one mono block.

        ``timestamp`` is optional for real-time use, but offline/batch analysis can
        supply deterministic audio time. This keeps beat/BPM estimation independent
        from how fast the computer processes a file.
        """
        now = time.monotonic() if timestamp is None else float(timestamp)
        x = np.asarray(mono, dtype=np.float32)
        if x.size == 0:
            return AudioFeatures(timestamp=now)
        x = np.nan_to_num(x)
        rms = float(np.sqrt(np.mean(x * x) + 1e-12))
        peak = float(np.max(np.abs(x)))

        # Slow AGC reference: follows louder material, decays slowly in quiet parts.
        target = max(0.005, rms)
        attack = 0.08 if target > self._rms_ref else 0.008
        self._rms_ref = (1.0 - attack) * self._rms_ref + attack * target
        energy = float(np.clip(rms / max(0.012, self._rms_ref * 1.8), 0.0, 1.0))

        window = np.hanning(len(x)).astype(np.float32)
        mag = np.abs(np.fft.rfft(x * window))
        freqs = np.fft.rfftfreq(len(x), 1.0 / self.samplerate)

        def band(lo: float, hi: float) -> float:
            mask = (freqs >= lo) & (freqs < hi)
            if not np.any(mask):
                return 0.0
            return float(np.sqrt(np.mean(mag[mask] ** 2)))

        bass_raw = band(40, 180)
        mid_raw = band(180, 2000)
        high_raw = band(2000, 12000)
        total = max(1e-9, bass_raw + mid_raw + high_raw)
        bass = float(np.clip((bass_raw / total) * 2.2, 0.0, 1.0))
        mid = float(np.clip((mid_raw / total) * 2.2, 0.0, 1.0))
        high = float(np.clip((high_raw / total) * 2.2, 0.0, 1.0))

        flux = 0.0
        if self._prev_mag is not None and len(self._prev_mag) == len(mag):
            diff = mag - self._prev_mag
            flux = float(np.mean(np.maximum(diff, 0.0)))
        self._prev_mag = mag
        self._flux_history.append(flux)

        beat = False
        if len(self._flux_history) >= 20:
            hist = np.asarray(self._flux_history, dtype=np.float64)
            med = float(np.median(hist))
            mad = float(np.median(np.abs(hist - med))) + 1e-9
            threshold = med + 4.0 * mad
            bass_gate = energy > 0.12 and bass > 0.20
            if flux > threshold and bass_gate and now - self._last_beat > 0.22:
                beat = True
                self._last_beat = now
                self._beat_times.append(now)

        bpm, conf = self._estimate_bpm()
        return AudioFeatures(timestamp=now, rms=rms, peak=peak, energy=energy,
                             bass=bass, mid=mid, high=high, spectral_flux=flux,
                             beat=beat, bpm=bpm, beat_confidence=conf)

    def _estimate_bpm(self) -> tuple[float, float]:
        if len(self._beat_times) < 4:
            return 0.0, 0.0
        times = np.asarray(self._beat_times, dtype=np.float64)
        intervals = np.diff(times)
        intervals = intervals[(intervals >= 0.25) & (intervals <= 1.0)]
        if len(intervals) < 3:
            return 0.0, 0.0
        med = float(np.median(intervals))
        bpm = 60.0 / med
        while bpm < 70.0:
            bpm *= 2.0
        while bpm > 180.0:
            bpm /= 2.0
        spread = float(np.median(np.abs(intervals - med)))
        conf = float(np.clip(1.0 - spread / max(0.03, med * 0.20), 0.0, 1.0))
        return bpm, conf


class DemoAudioSource:
    """Deterministic synthetic music features for testing without audio hardware."""
    def __init__(self):
        self.started = time.monotonic()
        self.last_beat_index = -1
        self.bpm = 124.0

    def next(self) -> AudioFeatures:
        now = time.monotonic()
        t = now - self.started
        period = 60.0 / self.bpm
        idx = int(t / period)
        beat = idx != self.last_beat_index
        if beat:
            self.last_beat_index = idx
        phrase = (math.sin(t * 0.12) + 1.0) * 0.5
        energy = 0.25 + 0.70 * phrase
        bass = 0.45 + (0.45 if beat else 0.0)
        mid = 0.45 + 0.15 * math.sin(t * 0.7)
        high = 0.35 + 0.15 * math.sin(t * 1.3 + 1.0)
        return AudioFeatures(timestamp=now, rms=energy * 0.1, peak=min(1.0, energy * 0.8),
                             energy=min(1.0, energy), bass=min(1.0, bass),
                             mid=max(0.0, min(1.0, mid)), high=max(0.0, min(1.0, high)),
                             spectral_flux=1.0 if beat else 0.1, beat=beat,
                             bpm=self.bpm, beat_confidence=0.95)
