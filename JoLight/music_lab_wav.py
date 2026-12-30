"""Existing Music Lab audio-to-virtual-light analysis on a local PCM WAV.

Uses the same public Brain, recipes, fixture renderer and scoring as the
simulator. Only bundled fictional geometry is used; no audio playback,
download, device, physical output, implicit learned configuration or user data export.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import statistics
from tempfile import TemporaryDirectory
import wave

import numpy as np

from .audio import AudioAnalyzer
from .audio_file import analyze_pcm
from .brain import LightingBrain
from .fixtures import PROFILES
from .music_lab import _reference, evaluate_track
from .offline_frames import OfflineFrameRenderer, decode_fixture_state
from .recipe_learning import REFERENCE_ROOT
from .recipes import RecipeEngine, RecipeLibrary
from .simulator import example_setup
from .setup_model import SetupDocument, _unique_pairs, _reject_constant
from .room_editor_model import parse_room

MAX_SECONDS = 1200
MAX_BYTES = 192 * 1024 * 1024
MAX_BLOCKS = 100000


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


AUDIO_FORMATS = {".wav":"WAV", ".flac":"FLAC", ".ogg":"OGG",
                 ".mp3":"MP3", ".aif":"AIFF", ".aiff":"AIFF"}


def _validate_bounds(rate, frames, blocksize):
    if (not 8000 <= rate <= 192000 or not 0 <= frames <= rate * MAX_SECONDS
            or (frames + blocksize - 1) // blocksize > MAX_BLOCKS):
        raise ValueError("audio exceeds analysis limits")


def _soundfile_features(source, blocksize):
    # The original Music Lab used soundfile and downmixed all audio to mono.
    # Decode incrementally instead of allocating or caching the whole recording.
    analyzer=AudioAnalyzer(samplerate=source.samplerate,blocksize=blocksize)
    total=source.frames
    offset=0
    while offset<total:
        count=min(blocksize,total-offset)
        data=source.read(count,dtype="float32",always_2d=True)
        if data.shape!=(count,source.channels) or not np.isfinite(data).all():
            raise ValueError("incomplete or invalid decoded samples")
        # Lossy decoders can legitimately overshoot full scale. Preserve that
        # signal, but reject extreme float inputs before averaging or squaring.
        if np.max(np.abs(data))>np.finfo(np.float32).max**0.25:
            raise ValueError("decoded samples exceed numeric analysis range")
        mono=data.mean(axis=1)
        if not np.isfinite(mono).all():
            raise ValueError("invalid mono samples")
        yield analyzer.process_block(mono,timestamp=offset/source.samplerate)
        offset+=count
    if len(source.read(1)):
        raise ValueError("unexpected additional decoded samples")


@contextmanager
def _audio_source(stream, blocksize, audio_format):
    if audio_format=="WAV":
        with wave.open(stream,"rb") as source:
            rate,frames=source.getframerate(),source.getnframes()
            _validate_bounds(rate,frames,blocksize)
            yield rate,frames,analyze_pcm(source,blocksize)
    else:
        try:
            import soundfile as sf
        except ImportError as exc:
            raise RuntimeError("soundfile unavailable") from exc
        with sf.SoundFile(stream,mode="r") as source:
            if source.format!=audio_format or source.channels not in (1,2):
                raise ValueError("unexpected audio format or channel count")
            rate,frames=source.samplerate,source.frames
            _validate_bounds(rate,frames,blocksize)
            yield rate,frames,_soundfile_features(source,blocksize)


def _select_virtual_setup(setup):
    """Reuse the original Music Lab's local patch/room choice, as a detached copy."""
    if setup is None:
        patch, room = example_setup()
        scope = "fictional_reference"
    else:
        if not isinstance(setup, dict) or set(setup) != {"patch", "room"}:
            raise ValueError("expected detached patch and room")
        document = SetupDocument(setup["patch"], setup["room"])
        patch = document.validated_patches()
        room = parse_room(setup["room"])
        scope = "local_copy"
    active = [p for p in patch if p.enabled]
    lights = [p for p in active if not ({"haze", "fan"} & set(PROFILES[p.profile].capabilities))]
    moving = [p for p in lights if {"position.pan", "position.tilt"} &
              set(PROFILES[p.profile].capabilities)]
    if not lights:
        raise ValueError("no enabled light fixtures")
    if any(p.name not in room.fixtures for p in moving):
        raise ValueError("enabled moving fixture missing room pose")
    # Hazer/fan is manual-only. Do not include those fixtures in Music Lab renders.
    return lights, room, scope, dict(lights=len(lights), moving=len(moving),
                                     manual_excluded=len(active)-len(lights),
                                     disabled=len(patch)-len(active))


def load_setup_copy(path):
    """Read one explicitly specified regular setup snapshot, never active defaults."""
    path = Path(path)
    before = path.lstat()
    limit = 1024*1024
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
        raise ValueError("regular bounded setup copy required")
    with path.open("rb") as stream:
        if _identity(os.fstat(stream.fileno())) != _identity(before):
            raise ValueError("setup copy changed before read")
        data = stream.read(limit+1)
        if len(data) > limit or _identity(os.fstat(stream.fileno())) != _identity(before):
            raise ValueError("setup copy changed during read")
    raw = json.loads(data, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
    if not isinstance(raw,dict):
        raise ValueError("explicit setup object required")
    _select_virtual_setup(raw)
    return raw


def analyze_track(path, reference, blocksize=2048, *, setup=None):
    """Analyze the explicitly chosen, trusted local PCM WAV."""
    return _analyze_track(path,reference,blocksize,"WAV",setup=setup)


def analyze_local_audio(path, reference, blocksize=2048, *, library=None, setup=None):
    """Analyze one supported local file with the same virtual rendering path."""
    audio_format=AUDIO_FORMATS.get(Path(path).suffix.lower())
    if audio_format is None:
        raise ValueError("unsupported audio format")
    result=_analyze_track(path,reference,blocksize,audio_format,library=library,setup=setup)
    return dict(result,schema="jolight.music-lab-audio/v1",audio_format=audio_format,
                decode_integrity_verified=False)


def _analyze_track(path, reference, blocksize, audio_format, *, library=None, setup=None):
    """Per-block semantic requests, not measured physical duty cycles."""
    mode, _, _ = _reference(reference)
    patch, room, scope, fixture_counts = _select_virtual_setup(setup)
    if type(blocksize) is not int or not 512 <= blocksize <= 4096:
        raise ValueError("invalid block size")
    path = Path(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_BYTES:
        raise ValueError("regular bounded audio required")
    with path.open("rb") as stream, TemporaryDirectory() as work:
        if _identity(os.fstat(stream.fileno())) != _identity(before):
            raise ValueError("audio changed before analysis")
        with _audio_source(stream,blocksize,audio_format) as (rate,frames,features):
            duration = frames / rate
            brain = LightingBrain(str(Path(work)/"unused-learning.json"))
            brain.set_mode(mode)
            cap_by_name = {p.name:PROFILES[p.profile].capabilities for p in patch}
            moving = {n for n,caps in cap_by_name.items()
                      if "position.pan" in caps or "position.tilt" in caps}
            lights = {n for n,caps in cap_by_name.items() if not ({"haze","fan"} & set(caps))}
            strobe_names = {n for n,caps in cap_by_name.items()
                            if any(c.startswith("strobe") for c in caps)}
            if library is None:
                library = RecipeLibrary.from_root(str(REFERENCE_ROOT),include_overlay=False)
            engine = OfflineFrameRenderer(patch,room,RecipeEngine(library))
            bpms, bpm_conf, energies, movements, intensities = [], [], [], [], []
            sections, recipes = Counter(), Counter()
            beat_count = unsafe_hits = accent_count = strobe_count = changes = 0
            previous = None
            peak = 0.0
            for feat in features:
                t = feat.timestamp
                intent = brain.update(feat,now=t)
                frame = engine.render_frame(intent,t)
                beat_count += int(feat.beat)
                peak = max(peak,feat.peak)
                if feat.bpm > 0 and feat.beat_confidence > .15:
                    bpms.append(float(feat.bpm))
                    bpm_conf.append(float(feat.beat_confidence))
                energies.append(float(feat.energy))
                fi = engine.last_fixture_intents
                mv = [v.movement for n,v in fi.items() if n in moving]
                li = [v for n,v in fi.items() if n in lights]
                st = [v.strobe for n,v in fi.items() if n in strobe_names]
                movements.append(statistics.fmean(mv) if mv else 0.0)
                intensities.append(statistics.fmean(v.intensity for v in li) if li else intent.intensity)
                accent_count += int(max((v.accent for v in li),default=intent.accent)>.5)
                strobe_count += int(max(st,default=0.0)>.04)
                look = tuple((n,v.recipe,v.primary,v.secondary,v.position)
                             for n,v in fi.items() if n in lights)
                changes += int(previous is not None and previous != look)
                previous = look
                recipes.update(v.recipe for v in fi.values() if v.recipe)
                sections[str(intent.section or "steady")] += 1
                for p in patch:
                    state=decode_fixture_state(p,frame)
                    unsafe_hits += int(bool(state.get("reset",0) or state.get("auto",0)
                                            or state.get("sound",0)))
        if _identity(os.fstat(stream.fileno())) != _identity(before):
            raise ValueError("audio changed during analysis")
    blocks=len(energies)
    metrics=dict(duration=duration,analysis_blocks=blocks,
                 detected_bpm=statistics.median(bpms) if bpms else 0.0,
                 movement_mean=statistics.fmean(movements) if blocks else 0.0,
                 intensity_mean=statistics.fmean(intensities) if blocks else 0.0,
                 accent_duty_pct=100.0*accent_count/max(1,blocks),
                 strobe_request_duty_pct=100.0*strobe_count/max(1,blocks),
                 look_changes_per_min=changes*60.0/max(1.0,duration),
                 sections=dict(sections),unsafe_hits=unsafe_hits)
    # Exact zero mono signal is not evidence that music was analyzed.
    result=evaluate_track(metrics,reference) if peak>0 else None
    status=("no_signal" if result is None else
            "insufficient_analysis" if result["score"] is None else "analyzed")
    return dict(schema="jolight.music-lab-wav/v1",status=status,
                reference=reference,metrics=metrics,evaluation=result,
                samplerate=rate,signal_peak=peak,beats=beat_count,
                energy_mean=statistics.fmean(energies) if blocks else 0.0,
                bpm_confidence=statistics.fmean(bpm_conf) if bpm_conf else 0.0,
                recipes=dict(recipes.most_common(12)),virtual_reference_setup=(setup is None),
                setup_scope=scope,fixture_counts=fixture_counts,
                hardware_verified=False,output_enabled=False,independent_validation=False)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav",type=Path,help="Local lawfully held PCM WAV")
    parser.add_argument("--mode",choices=("Auto","Dinner","Rock","Party","Arbeitslicht"),default="Auto")
    parser.add_argument("--bpm",type=float)
    parser.add_argument("--section",action="append",default=[])
    parser.add_argument("--setup-copy",type=Path,help="Explicit detached patch/room JSON copy")
    args=parser.parse_args(argv)
    try:
        setup=load_setup_copy(args.setup_copy) if args.setup_copy is not None else None
        result=analyze_track(args.wav,dict(expected_mode=args.mode,expected_bpm=args.bpm,
                             expected_sections=args.section,use_for_training=False),setup=setup)
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,wave.Error,EOFError,RuntimeError,OverflowError,RecursionError):
        parser.exit(2,"Local WAV analysis rejected or incomplete\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
