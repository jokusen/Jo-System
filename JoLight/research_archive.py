"""Inspect a copied VisionLab fixture research directory without resuming it.

Adapted from VisionStore.load_fixture_research_observations and the manifest /
checkpoint written by the original fixture research session. Rows are counted
rather than silently dropped; no camera, DMX or candidate promotion.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import stat
import sys

from .setup_model import _unique_pairs, _reject_constant

MAX_JSON = 4 * 1024 * 1024
MAX_SAMPLES = 128 * 1024 * 1024
MAX_LINE = 1024 * 1024
MAX_ROWS = 100_000


def _regular(path: Path, limit: int) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise ValueError("unsupported archive member")
    return True


def _decode(raw: bytes) -> dict:
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                       parse_constant=_reject_constant)
    if not isinstance(value, dict):
        raise ValueError("expected object")
    return value


def _object(path: Path) -> dict:
    if not _regular(path, MAX_JSON):
        raise ValueError("missing archive member")
    with path.open("rb") as handle:
        raw = handle.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON:
        raise ValueError("archive member too large")
    return _decode(raw)


def _count(value) -> int:
    if type(value) is not int or not 0 <= value <= MAX_ROWS:
        raise ValueError("invalid row counter")
    return value


def _time(value) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 1e12 or not math.isfinite(value):
        raise ValueError("invalid recorded time")
    return float(value)


def _version(row):
    if type(row.get("version")) is not int or row["version"] != 1:
        raise ValueError("unsupported archive version")


def _classify(row: dict) -> tuple[str, int | None]:
    _version(row)
    _time(row.get("created_at"))
    if not isinstance(row.get("metrics"), dict):
        raise ValueError("missing metrics object")
    if row.get("phase") == "event":
        kind = row.get("kind")
        if not isinstance(kind, str) or not kind or type(row.get("channel")) is not int or row["channel"] != 0:
            raise ValueError("invalid event")
        return ("error" if kind == "error" else "event"), None
    step = _count(row.get("step_index"))
    channel = row.get("channel")
    if type(channel) is not int or not 1 <= channel <= 512:
        raise ValueError("invalid channel")
    if not isinstance(row.get("phase"), str) or not row["phase"]:
        raise ValueError("missing phase")
    return "step", step


def inspect_archive(directory: str | Path) -> dict:
    """Summarize an explicit, stable private archive copy; not live evidence."""
    root = Path(directory)
    if not root.is_dir() or root.is_symlink():
        raise ValueError("expected a copied research directory")
    manifest = _object(root / "manifest.json")
    _version(manifest)
    if manifest.get("kind") != "fixture_research":
        raise ValueError("unexpected archive kind")
    expected = _count(manifest.get("samples"))
    created = _time(manifest.get("created_at"))
    updated = _time(manifest.get("updated_at"))
    if updated < created:
        raise ValueError("invalid manifest chronology")
    finish = manifest.get("finished_at")
    if finish is not None and _time(finish) < created:
        raise ValueError("invalid finish time")

    sample_path = root / "samples.jsonl"
    present = _regular(sample_path, MAX_SAMPLES)
    recorded = invalid = total = events = errors = step_rows = bytes_read = 0
    indices: set[int] = set()
    if present:
        # Original reader iterated JSONL and quietly ignored decode errors.
        # Keep valid rows separate from corruption, including an incomplete tail.
        with sample_path.open("rb") as handle:
            while line := handle.readline(MAX_LINE + 1):
                bytes_read += len(line)
                total += 1
                if bytes_read > MAX_SAMPLES or total > MAX_ROWS or len(line) > MAX_LINE:
                    raise ValueError("sample archive limit exceeded")
                try:
                    if not line.endswith(b"\n"):
                        raise ValueError("incomplete record")
                    kind, index = _classify(_decode(line))
                except (ValueError, UnicodeError, RecursionError):
                    invalid += 1
                    continue
                recorded += 1
                if kind == "step":
                    step_rows += 1
                    indices.add(index)
                else:
                    events += 1
                    errors += kind == "error"
    status = ("unverified" if not present or invalid else
              "matches" if expected == recorded else "mismatch")
    checkpoint = None
    checkpoint_path = root / "checkpoint.json"
    if _regular(checkpoint_path, MAX_JSON):
        raw = _object(checkpoint_path)
        _version(raw)
        state = raw.get("state")
        if not isinstance(state, dict):
            raise ValueError("invalid checkpoint state")
        _time(raw.get("updated_at"))
        count = state.get("observation_count")
        count = _count(count) if count is not None else None
        index = state.get("next_index")
        index = _count(index) if index is not None else None
        checkpoint = {
            "observation_count": count,
            "next_index": index,
            "count_delta": recorded - count if count is not None and present and not invalid else None,
            "resume_verified": False,
        }
    # Never follow the manifest's candidate path or checkpoint's host folder.
    candidate = _regular(root / "candidate_fixture.json", MAX_JSON)
    candidate_status = "present_unverified" if candidate else "missing"
    return {
        "schema": "jolight-research-archive-inspection/v1",
        "sample_file": "present" if present else "missing",
        "manifest_samples": expected,
        "recorded_rows": recorded,
        "invalid_rows": invalid,
        "count_status": status,
        "count_delta": recorded - expected if present and not invalid else None,
        "step_rows": step_rows,
        "distinct_step_indices": len(indices),
        "repeated_step_rows": step_rows - len(indices),
        "event_rows": events,
        "error_events": errors,
        "finish_recorded": finish is not None,
        "candidate_file": candidate_status,
        "checkpoint": checkpoint,
        "physical_measurement_verified": False,
        "execution_authorized": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(inspect_archive(args.directory), indent=2, allow_nan=False))
        return 0
    except (OSError, ValueError, UnicodeError, RecursionError):
        print("Invalid or unavailable research archive copy.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
