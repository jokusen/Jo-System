"""Explicit local system-audio check using the existing JoLight AudioAnalyzer.

Port of audio_loopback_check.py: inspect short feature output, without
recording audio to disk, controlling playback or falling back to a microphone.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
import threading
import time
import sys

from .audio import AudioAnalyzer


@dataclass(frozen=True)
class LoopbackResult:
    status: str
    frames: int
    max_energy: float | None
    max_rms: float | None


def list_loopbacks(analyzer=None):
    if analyzer is None:
        analyzer = AudioAnalyzer(loopback_only=True)
    result = []
    for label, token in analyzer.available_loopbacks():
        if ((label.startswith("Windows-Systemaudio") and token.startswith("pawp:")
             and token[5:].isascii() and token[5:].isdigit())
                or (label.startswith("Systemaudio – ") and token.startswith("sc:")
                    and bool(token[3:]))):
            result.append((label, token))
    return result


def run_check(source, *, duration=6.0, analyzer=None):
    """Collect aggregate feature counters only; report cleanup separately."""
    if type(duration) not in (int, float) or not 0 < duration <= 30 or not math.isfinite(duration):
        raise ValueError("invalid test duration")
    if analyzer is None:
        analyzer = AudioAnalyzer(loopback_only=True)
    if not analyzer.loopback_only or analyzer.capture_active:
        raise ValueError("requires unused loopback-only analyzer")
    if not isinstance(source, str) or sum(token == source for _, token in list_loopbacks(analyzer)) != 1:
        raise ValueError("explicit currently listed loopback required")
    failed = threading.Event()
    lock = threading.Lock()
    frames = 0
    peak_energy = peak_rms = None
    accepting = True

    def callback(features):
        nonlocal frames, peak_energy, peak_rms
        with lock:
            if not accepting:
                return
            values = (features.timestamp, features.energy, features.rms)
            if (not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values)
                    or features.energy > 1):
                failed.set()
                return
            frames += 1
            peak_energy = max(peak_energy or 0, features.energy)
            peak_rms = max(peak_rms or 0, features.rms)

    start_error = False
    try:
        analyzer.start(source, callback)
        start = time.monotonic()
        while not failed.is_set() and analyzer.capture_active:
            remaining = duration - (time.monotonic() - start)
            if remaining <= 0:
                break
            failed.wait(min(.05, remaining))
    except Exception:
        start_error = True
    finally:
        with lock:
            accepting = False
        try:
            analyzer.stop()
        except Exception:
            return LoopbackResult("cleanup_unconfirmed", frames, peak_energy, peak_rms)
    if analyzer.capture_active:
        status = "cleanup_unconfirmed"
    elif start_error or failed.is_set() or analyzer.last_error:
        status = "capture_failed"
    elif not frames:
        status = "no_frames"
    elif peak_energy < .05:
        status = "low_signal"
    else:
        status = "signal_detected"
    return LoopbackResult(status, frames, peak_energy, peak_rms)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true", help="list only loopback endpoints; no capture")
    action.add_argument("--source", help="explicit token from --list, starts a local feature check")
    parser.add_argument("--seconds", type=float, default=6.)
    args = parser.parse_args(argv)
    if args.list:
        for label, token in list_loopbacks():
            print(json.dumps({"label": label, "source": token}, ensure_ascii=False))
        return 0
    try:
        result = run_check(args.source, duration=args.seconds)
    except ValueError:
        print("Invalid or unavailable loopback selection", file=sys.stderr)
        return 2
    print(json.dumps(asdict(result), allow_nan=False))
    return {"signal_detected": 0, "capture_failed": 3, "no_frames": 4,
            "low_signal": 5, "cleanup_unconfirmed": 6}[result.status]


if __name__ == "__main__":
    raise SystemExit(main())
