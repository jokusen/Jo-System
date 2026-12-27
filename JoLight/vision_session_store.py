"""Portable persistence of VisionStore V1 rig maps and show summaries.

Use an explicit, trusted private directory, one writer for the rig map.
No camera, output, or video access; metadata is kept locally as supplied.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import tempfile
import time
import uuid

from .research_archive import _object, _time, _version
from .research_writer import _atomic_json, _identity, _json_bytes


def _number(value, maximum):
    if type(value) not in (int, float) or not 0 <= value <= maximum or not math.isfinite(value):
        raise ValueError("invalid numeric observation")
    return value


def _label(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 256:
        raise ValueError("invalid label")


def _rig(doc):
    _version(doc)
    _time(doc.get("created_at"))
    camera = doc.get("camera_index")
    if type(camera) is int:
        if camera < 0:
            raise ValueError("invalid camera index")
    elif isinstance(camera, str):
        _label(camera)
    elif not isinstance(camera, dict):
        raise ValueError("invalid camera source")
    roi = doc.get("roi")
    if not isinstance(roi, list) or len(roi) != 4:
        raise ValueError("invalid ROI")
    x0, y0, x1, y1 = (_number(v, 1) for v in roi)
    if not x0 < x1 or not y0 < y1:
        raise ValueError("empty or inverted ROI")
    rows = doc.get("fixtures")
    if not isinstance(rows, list) or len(rows) > 4096:
        raise ValueError("invalid rig entries")
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid rig entry")
        name = row.get("fixture")
        _label(name)
        if name in seen:
            raise ValueError("duplicate fixture")
        seen.add(name)
        if "screen_x" not in row or "screen_y" not in row:
            raise ValueError("missing coordinate")
        x, y = row["screen_x"], row["screen_y"]
        if x is None and y is None:
            pass  # The original failed localization has two null coordinates.
        else:
            _number(x, 1)
            _number(y, 1)
        if row.get("confidence") is not None:
            _number(row["confidence"], 1)
        for key in ("brightness", "coverage"):
            if key in row and row[key] is not None:
                _number(row[key], 1)
    _json_bytes(doc)  # Reject nonfinite or ambiguous values anywhere in the record.
    return doc


def _show(doc):
    _version(doc)
    _time(doc.get("created_at"))
    summary = doc.get("summary")
    if not isinstance(doc.get("metadata"), dict) or not isinstance(summary, dict):
        raise ValueError("missing show summary or metadata")
    frames = summary.get("frames")
    if type(frames) is not int or frames < 0:
        raise ValueError("invalid frame count")
    _number(summary.get("score"), 100)
    for key in ("brightness_mean", "brightness_p95", "saturation_mean", "motion_mean",
                "motion_p95", "coverage_mean", "overexposed_mean", "beat_alignment", "color_variation"):
        if key in summary and summary[key] is not None:
            _number(summary[key], 1)
    for key in ("duration_s", "visual_flashes_per_min"):
        if key in summary:
            _number(summary[key], 1e12)
    if "scenes" in summary:
        if not isinstance(summary["scenes"], list):
            raise ValueError("invalid scenes")
        for label in summary["scenes"]:
            _label(label)
    _json_bytes(doc)
    return doc


def read_show_session(path: str | Path):
    """Read an explicit V1 record; do not follow its optional video reference."""
    return _show(_object(Path(path)))


class VisionSessionStore:
    """Original rig_camera_map.json and sessions/show_*.json file layout.

    The rig map is the latest map, replaced atomically. Show summaries are
    immutable new files, including two recordings created in the same second.
    """
    def __init__(self, root: str | Path):
        root = Path(root)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("explicit existing private root required")
        self.root = root.resolve(strict=True)
        self.rig_path = self.root / "rig_camera_map.json"
        self.session_dir = self.root / "sessions"
        self._root_id = _identity(self.root, directory=True)[0]

    def _check_root(self):
        if _identity(self.root, directory=True)[0] != self._root_id:
            raise ValueError("private root changed")

    def save_rig_map(self, entries, camera_index, roi):
        self._check_root()
        doc = {"version": 1, "created_at": _time(time.time()), "camera_index": camera_index,
               "roi": list(roi), "fixtures": entries}
        raw = _json_bytes(_rig(doc))
        try:
            _identity(self.rig_path)
        except FileNotFoundError:
            pass
        _atomic_json(self.rig_path, raw)
        return self.rig_path

    def load_rig_map(self):
        self._check_root()
        try:
            _identity(self.rig_path)
        except FileNotFoundError:
            return None
        return _rig(_object(self.rig_path))

    def save_show_session(self, summary, metadata=None):
        self._check_root()
        doc = {"version": 1, "created_at": _time(time.time()),
               "metadata": {} if metadata is None else metadata, "summary": summary,
               "privacy": "No raw video stored by this writer."}
        raw = _json_bytes(_show(doc))
        self.session_dir.mkdir(exist_ok=True)
        _identity(self.session_dir, directory=True)
        # Publish only a complete flushed file and refuse an occupied name.
        # Hard-linking a sibling temp is atomic and never replaces an existing show.
        path = self.session_dir / f"show_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex}.json"
        fd, tmp = tempfile.mkstemp(prefix=".show-", suffix=".tmp", dir=self.session_dir)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(tmp, path)
        finally:
            os.unlink(tmp)
        return path
