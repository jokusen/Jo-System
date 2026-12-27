"""JoLight offline system check adapted from the existing doctor.py.

Checks the shipped software and an optional copied setup. Device dependencies
are discovered but never initialized. No live configuration, camera, audio,
network, hardware output, or user profile is accessed.
"""
from __future__ import annotations

import argparse
from importlib.util import find_spec
import json
import math
from pathlib import Path
import stat
import sys

REFERENCE = Path(__file__).resolve().parent / "examples" / "recipe_reference"
MAX_SETUP = 1024 * 1024


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _dependency_presence() -> dict:
    # Original doctor imports and then invokes audio/camera backends. Here
    # discovery alone must never masquerade as an operational device test.
    modules = ["numpy", "soundfile", "soundcard", "cv2", "requests"]
    if sys.platform == "win32":
        modules.append("pyaudiowpatch")
    result = {}
    for name in modules:
        try:
            status = "discoverable" if find_spec(name) is not None else "missing"
        except (ImportError, ValueError, OSError):
            status = "unknown"
        result[name] = {"status": status, "runtime_verified": False}
    return result


def _reference_library() -> dict:
    from .fixtures import SpotOne11, WashQ14, CrownFX22, SuperflyXS5, Hz200
    from .recipes import RecipeLibrary
    from .teacher import TeacherLibrary

    # Use shipped reference data, not an installed patch or learned overlays.
    profiles = [cls() for cls in (SpotOne11, WashQ14, CrownFX22, SuperflyXS5, Hz200)]
    _require([p.channels for p in profiles] == [11, 14, 22, 5, 2],
             "unexpected reference channel counts")
    library = RecipeLibrary.from_root(str(REFERENCE), include_overlay=False)
    _require(bool(library.colors and library.positions and library.recipes),
             "reference library empty")
    _require(all((r.color is None or r.color in library.colors)
                 and (r.position is None or r.position in library.positions)
                 for r in library.recipes), "missing recipe preset")
    _require(len({r.name for r in library.recipes}) == len(library.recipes),
             "duplicate recipe")
    teacher = TeacherLibrary()
    _require(all(teacher.profile(mode).look_hold_bars > 0
                 for mode in ("Dinner", "Rock", "Party", "Arbeitslicht")),
             "missing reference teacher profiles")
    return {"fixture_profiles": len(profiles), "recipes": len(library.recipes),
            "colors": len(library.colors), "positions": len(library.positions),
            "teacher_source": "built_in_fallback"}


def _artnet_roundtrip() -> dict:
    from .artdmx import build_packet, decode_packet
    # Original doctor builds a zeroed 512-channel frame and checks 530 bytes.
    # Also decode the fields and verify the entire payload in memory.
    frame = bytes(512)
    packet = build_packet(frame, 0, 1)
    result = decode_packet(packet)
    _require(len(packet) == 530 and result.data == frame
             and result.universe == 0 and result.sequence == 1,
             "ArtDmx roundtrip failed")
    return {"packet_bytes": len(packet), "channels": len(result.data)}


def _virtual_projection() -> dict:
    from .spatial_demo import example_room
    from .spatial_planner import SpatialPlanner
    from .venue3d import Camera3D, Projector3D
    room = example_room()
    SpatialPlanner(room)
    camera = Camera3D((room.width / 2, room.depth / 2, 1.0))
    camera.reset_for_room(room.width, room.depth, room.height)
    projection = Projector3D(camera, 1000, 700).project(camera.target)
    _require(projection is not None and all(math.isfinite(x) for x in projection)
             and abs(projection[0] - 500) < 1e-6
             and abs(projection[1] - 350) < 1e-6 and projection[2] > 0,
             "virtual centre projection failed")
    return {"zones": len(room.zones), "objects": len(room.objects)}


def _virtual_dark_frame() -> dict:
    from .fixtures import FixturePatch
    from .models import ShowIntent
    from .offline_frames import OfflineFrameRenderer
    from .outputs import NullOutput
    renderer = OfflineFrameRenderer([FixturePatch("Example", "spotone_11", 1)])
    output = NullOutput()
    _require(output.last == bytes(512), "memory backend initial bytes")
    # Explicit virtual blackout, not a proof of live engine startup or blackout.
    renderer.state.blackout = True
    frame = renderer.render_frame(ShowIntent(intensity=1), 0.0)
    output.send(frame)
    _require(output.last == bytes(512), "virtual blackout not zero")
    return {"channels": len(output.last), "mode": "explicit_virtual_blackout"}


def _private_setup(path: Path) -> dict:
    from .setup_model import SetupDocument, _unique_pairs, _reject_constant
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_size <= MAX_SETUP,
             "expected bounded regular setup copy")
    with path.open("rb") as f:
        raw = f.read(MAX_SETUP + 1)
    _require(len(raw) <= MAX_SETUP, "setup too large")
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                     parse_constant=_reject_constant)
    _require(isinstance(doc, dict) and {"patch", "room"} <= set(doc)
             and not set(doc) - {"patch", "room", "suggest_profile"},
             "invalid setup snapshot")
    model = SetupDocument(doc["patch"], doc["room"])
    report = model.report()
    enabled = [row for row in report["fixtures"] if row["enabled"]]
    _require(bool(enabled), "empty active patch")
    return {"enabled_fixtures": len(enabled),
            "missing_poses": sum(row["pose"] is None for row in enabled),
            "hazer_manual_review": sum(row["kind"] == "haze" for row in enabled)}


def run_check(*, strict=False, setup: Path | None = None) -> dict:
    checks = {}
    # Import and exercise each independent public software component even
    # if another one fails. Raw exception strings may contain private paths.
    for name, run in (("reference_library", _reference_library),
                      ("artnet_roundtrip", _artnet_roundtrip),
                      ("virtual_projection", _virtual_projection),
                      ("virtual_dark_frame", _virtual_dark_frame)):
        try:
            checks[name] = {"status": "passed", **run()}
        except Exception:
            checks[name] = {"status": "failed"}
    if setup is None:
        checks["private_setup"] = {"status": "not_requested"}
    else:
        try:
            checks["private_setup"] = {"status": "passed", **_private_setup(Path(setup))}
        except Exception:
            checks["private_setup"] = {"status": "failed"}
    dependencies = _dependency_presence()
    dependency_presence = all(x["status"] == "discoverable" for x in dependencies.values())
    offline_passed = all(x["status"] != "failed" for x in checks.values())
    return {
        "schema": "jolight-offline-doctor/v1",
        "python": ".".join(map(str, sys.version_info[:3])),
        "checks": checks,
        "dependencies": dependencies,
        "strict_dependency_presence": strict,
        "dependency_presence_passed": dependency_presence,
        "offline_checks_passed": offline_passed,
        "success": offline_passed and (dependency_presence or not strict),
        "hardware_verified": False,
        "execution_authorized": False,
        "live_engine_start_verified": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true",
                        help="also require discoverability of original host dependencies")
    parser.add_argument("--setup", type=Path, help="explicit local setup snapshot copy")
    args = parser.parse_args(argv)
    result = run_check(strict=args.strict, setup=args.setup)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
