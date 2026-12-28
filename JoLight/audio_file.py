"""Read-only local PCM WAV feature analysis; no audio device or light output."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import sys
import wave

import numpy as np

from .audio import AudioAnalyzer


def analyze_wav(path, blocksize: int = 2048):
    """Yield one feature record per block, timestamped in seconds from file start."""
    if not 512 <= blocksize <= 4096:
        raise ValueError("Blockgröße muss zwischen 512 und 4096 liegen")
    try:
        reader = wave.open(str(path), "rb")
    except RuntimeError as exc:
        # wave._Chunk.seek raises RuntimeError for invalid RIFF bounds.
        raise ValueError("Ungültige WAV-Chunk-Grenzen") from exc
    with reader as source:
        yield from analyze_pcm(source, blocksize)


def analyze_pcm(source, blocksize: int = 2048):
    """Analyze a caller-owned PCM WAV reader from its current beginning."""
    if type(blocksize) is not int or not 512 <= blocksize <= 4096:
        raise ValueError("Blockgröße muss zwischen 512 und 4096 liegen")
    channels, rate = source.getnchannels(), source.getframerate()
    if (source.getsampwidth() != 2 or channels not in (1, 2)
            or source.getcomptype() != "NONE" or not 8000 <= rate <= 192000):
        raise ValueError("Erwartet: PCM-WAV 16 Bit, mono/stereo, 8–192 kHz")
    analyzer = AudioAnalyzer(samplerate=rate, blocksize=blocksize)
    offset = 0
    total = source.getnframes()
    while offset < total:
        frames = min(blocksize, total - offset)
        try:
            raw = source.readframes(frames)
        except RuntimeError as exc:
            raise ValueError("Ungültige WAV-Chunk-Grenzen") from exc
        if len(raw) != frames * channels * 2:
            raise ValueError("WAV-Daten sind unvollständig")
        mono = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
        if channels == 2:
            mono = mono.reshape(-1, 2).mean(axis=1)
        yield analyzer.process_block(mono, timestamp=offset / rate)
        offset += frames


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", help="Lokale, rechtmäßig vorhandene PCM-WAV-Datei")
    args = parser.parse_args(argv)
    try:
        for record in analyze_wav(args.wav):
            print(json.dumps(asdict(record), allow_nan=False))
    except (OSError, EOFError, ValueError, wave.Error) as exc:
        print(f"WAV-Auswertung abgebrochen: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
