"""Run the original semantic brain against synthetic music features, offline."""
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .brain import LightingBrain
from .models import AudioFeatures
from .scenes import SceneEngine


def run_demo():
    """No devices, audio recordings or persistent preference store required."""
    rows = []
    scenes = SceneEngine()
    with TemporaryDirectory(prefix="jolight-brain-") as directory:
        brain = LightingBrain(str(Path(directory) / "preferences.json"))
        for second in range(1, 21):
            energy = .15 if second < 10 else .75
            f = AudioFeatures(timestamp=float(second), energy=energy,
                              bass=energy, mid=.3, high=.2,
                              beat=bool(second % 2), bpm=120.0)
            intent = brain.update(f, f.timestamp)
            rows.append({"second": second, "intent": asdict(intent),
                         "table": asdict(scenes.resolve(intent, ["tischlicht"])),
                         "party": asdict(scenes.resolve(intent, ["partylicht"]))})
    return rows


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
