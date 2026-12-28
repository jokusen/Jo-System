"""Private V1 locator and beam observation writers based on VisionStore.

Only candidate history, not live rig maps, usable-hint flags, or executable
poses. Supply copied observations and an existing trusted private directory.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from . import locator_history as history
from .visual_candidate_store import _read_json, _update_archive

FILENAMES = {"locator": "locator_candidates.json",
             "beam": "beam_target_candidates.json"}
LIMITS = {"locator": history.LOCATOR_LIMIT, "beam": history.BEAM_LIMIT}


def _kind(kind):
    if kind not in FILENAMES:
        raise ValueError("Unknown observation kind")
    return "jolight-" + kind + "-candidates-v1"


def _validate(data, kind):
    if (not isinstance(data, dict) or set(data) != {"version", "kind", "fixtures"}
            or type(data["version"]) is not int or data["version"] != 1
            or data["kind"] != _kind(kind)):
        raise ValueError("Invalid candidate schema")
    fixtures = history._object(data["fixtures"])
    if len(fixtures) > 512:
        raise ValueError("Too many fixture records")
    for fixture, entry in fixtures.items():
        history._text(fixture)
        if not isinstance(entry, dict) or set(entry) != {"observations"}:
            raise ValueError("Invalid fixture record")
        rows = history._history(data, fixture, LIMITS[kind])
        seen = set()
        cameras = set()
        previous = -1
        for row in rows:
            stamp = history._number(row.get("created_at"), 0, 1e12)
            if stamp < previous:
                raise ValueError("Observation order is invalid")
            previous = stamp
            flag = history._bool(row.get("accepted"))
            camera = None
            if kind == "locator":
                camera = history._camera(row.get("camera_index"))
                cameras.add(camera)
                # Rejected and legacy observations remain diagnostic, but
                # malformed numeric fields must not enter the archive.
                history._text(row.get("coordinate_space"))
                for key in ("screen_x", "screen_y", "confidence",
                            "brightness", "coverage"):
                    history._optional(row, key)
                history._roi(row.get("suggested_roi"))
                if flag and row["coordinate_space"] == "full_frame_v2":
                    if (row.get("screen_x") is None or row.get("screen_y") is None
                            or row.get("confidence") is None):
                        raise ValueError("Incomplete accepted locator")
            key = (stamp, camera)
            if key in seen:
                raise ValueError("Duplicate or conflicting observation timestamp")
            seen.add(key)
        if kind == "locator":
            for camera in cameras:
                history.summarize_locator(data, fixture, camera)
        else:
            history.summarize_beam_targets(data, fixture)
    return data


def read_history(root, kind):
    _kind(kind)
    return _validate(_read_json(Path(root) / FILENAMES[kind]), kind)


def append_observation(root, kind, fixture, observation):
    """Preserve copied capture time, append without overwriting live models."""
    tag = _kind(kind)
    history._text(fixture)
    root = Path(root)
    if not root.is_dir():
        raise ValueError("Expected existing private directory")
    row = json.loads(json.dumps(history._object(observation), allow_nan=False),
                     object_pairs_hook=history._pairs,
                     parse_constant=history._invalid_constant)
    history._number(row.get("created_at"), 0, 1e12)

    def change(data):
        fixtures = data["fixtures"]
        entry = fixtures.setdefault(fixture, {"observations": []})
        rows = entry["observations"]
        if len(rows) >= LIMITS[kind]:
            raise ValueError("Fixture history full; use a new private directory")
        rows.append(row)
        rows.sort(key=lambda item: item["created_at"])
        return len(rows)

    return _update_archive(root / FILENAMES[kind],
                           {"version": 1, "kind": tag, "fixtures": {}},
                           lambda data: _validate(data, kind), change)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=tuple(FILENAMES))
    parser.add_argument("directory", type=Path)
    parser.add_argument("observation", type=Path)
    parser.add_argument("--fixture", required=True)
    args = parser.parse_args(argv)
    try:
        append_observation(args.directory, args.kind, args.fixture,
                           _read_json(args.observation))
        print("Candidate recorded; no active rig or beam target changed.")
    except (OSError, ValueError, TypeError, RecursionError):
        print("Candidate not recorded; check local input, archive and lock.",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
