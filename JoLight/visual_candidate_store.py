"""Private, bounded V3 fixture-learning candidate history.

Based on VisionStore.save_fixture_result. Stores reported results without
updating the active fixture profile or applying a model. Use an existing
trusted private directory, not a shared or adversarial filesystem.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import uuid

from . import visual_learning_summary as summary

ARCHIVE_NAME = "fixture_vision_candidates.json"
KIND = "jolight-visual-candidates-v1"


def _read_json(path: Path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected regular file")
    with path.open("rb") as stream:
        raw = stream.read(summary.MAX_BYTES + 1)
    if len(raw) > summary.MAX_BYTES:
        raise ValueError("JSON too large")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=summary._pairs,
                      parse_constant=summary._invalid_constant)


def _validate(data):
    if (not isinstance(data, dict) or set(data) != {"version", "kind", "runs"}
            or type(data["version"]) is not int or data["version"] != 3
            or data["kind"] != KIND or not isinstance(data["runs"], list)
            or len(data["runs"]) > summary.MAX_RUNS):
        raise ValueError("Invalid candidate archive")
    profiles = set()
    for row in data["runs"]:
        row = summary._object(row)
        fixture = summary._text(row.get("fixture"))
        profile = row.get("profile")
        profiles.add(fixture if profile in (None, "") else summary._text(profile))
        summary._number(row.get("created_at"), 0, 1e12)
    # Reuse the public V3 run and acceptance validation, including duplicate
    # run IDs and valid geometry for accepted results, for every profile.
    for profile in profiles:
        summary.summarize_profile(data, profile)
    return data


def read_archive(root):
    """Read only the explicit candidate file, never follow referenced paths."""
    return _validate(_read_json(Path(root) / ARCHIVE_NAME))


def validate_run(result):
    """Check a copied result against the existing V3 candidate schema, no I/O."""
    if not isinstance(result, dict) or "run_id" in result:
        raise ValueError("Expected result without assigned run ID")
    row = json.loads(json.dumps(result, allow_nan=False),
                     object_pairs_hook=summary._pairs,
                     parse_constant=summary._invalid_constant)
    _validate({"version":3,"kind":KIND,"runs":[row | {"run_id":"validation"}]})
    return row


def append_run(root, result):
    """Append one copied result, return its new UUID; no silent history loss.

    Cooperating writers use an exclusive lock. A stale lock after a killed
    process requires local inspection; no automatic recovery or lock removal.
    This is not a multi-file transaction or power-loss durability guarantee.
    """
    root = Path(root)
    if not root.is_dir():
        raise ValueError("Expected existing private directory")
    if not isinstance(result, dict) or "run_id" in result:
        raise ValueError("Expected result without assigned run ID")
    # JSON round trip rejects nonfinite/custom objects; metadata is retained
    # unchanged and never interpreted as an external file or command.
    row = json.loads(json.dumps(result, allow_nan=False),
                     object_pairs_hook=summary._pairs,
                     parse_constant=summary._invalid_constant)
    row["run_id"] = uuid.uuid4().hex
    def change(data):
        if len(data["runs"]) >= summary.MAX_RUNS:
            raise ValueError("Candidate history full; use a new private directory")
        data["runs"].append(row)
        return row["run_id"]

    return _update_archive(root / ARCHIVE_NAME,
                           {"version": 3, "kind": KIND, "runs": []},
                           _validate, change)


def _update_archive(path, initial, validate, change):
    """Update a bounded private JSON candidate archive under a cooperative lock."""
    root = path.parent
    lock = path.with_name(path.name + ".lock")
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    temporary = None
    try:
        try:
            data = validate(_read_json(path))
        except FileNotFoundError:
            data = initial
        result = change(data)
        validate(data)
        encoded = json.dumps(data, ensure_ascii=False, allow_nan=False,
                             indent=2).encode("utf-8")
        if len(encoded) > summary.MAX_BYTES:
            raise ValueError("Candidate archive too large")
        with tempfile.NamedTemporaryFile(dir=root, mode="wb", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        return result
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        lock.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("result", type=Path, help="copied V3 run JSON without run_id")
    args = parser.parse_args(argv)
    try:
        append_run(args.directory, _read_json(args.result))
        print("Candidate recorded; no active model changed.")
    except (OSError, ValueError, TypeError, RecursionError):
        print("Candidate not recorded; check local input, archive and lock.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
