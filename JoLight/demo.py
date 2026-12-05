"""Offline demo: turn synthetic music features into semantic lighting cues."""
from dataclasses import asdict
import json

from .models import AudioFeatures, ShowIntent
from .scenes import SceneEngine
from .structure import MusicStructureTracker


def run_demo() -> list[dict]:
    tracker = MusicStructureTracker()
    tracker.reset(0.0)
    scenes = SceneEngine()
    cues = []
    for second in range(1, 21):
        energy = 0.15 if second < 10 else 0.65
        audio = AudioFeatures(
            timestamp=float(second), energy=energy, bass=energy,
            beat=bool(second % 2), bpm=120.0,
        )
        section, confidence = tracker.update(audio, audio.timestamp)
        base = ShowIntent(section=section, intensity=energy)
        cue = scenes.resolve(base, ("front", "wash"))
        cues.append({
            "second": second, "structure_confidence": confidence,
            "cue": asdict(cue),
        })
    return cues


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
