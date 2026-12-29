"""Write a new private VisionLab research session in the existing archive format.

Adapted from VisionStore's fixture research session persistence. Single writer,
explicit private root, no live camera, output, automatic resume or promotion.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time

from .research_archive import MAX_JSON, MAX_LINE, MAX_ROWS, MAX_SAMPLES, _classify, _count, _time, _decode


def _json_bytes(value, *, limit=MAX_JSON, line=False):
    if not isinstance(value, dict):
        raise ValueError("archive object required")
    try:
        raw = (json.dumps(value, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":") if line else None,
                          indent=None if line else 2) + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("invalid archive JSON") from exc
    if len(raw) > limit:
        raise ValueError("archive record too large")
    _decode(raw)  # Reject JSON key collisions before any write.
    return raw


def _atomic_json(path, raw):
    """Flush a unique sibling temp before replacement; no shared .tmp name."""
    fd, name = tempfile.mkstemp(prefix=".archive-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _identity(path, *, directory=False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not valid or (not directory and info.st_nlink != 1):
        raise ValueError("unexpected archive member type")
    return (info.st_dev, info.st_ino), info.st_size


def _text(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 256:
        raise ValueError("invalid session label")
    return value


class ResearchArchiveWriter:
    """One new directory per run. Do not share it with another writer.

    JSONL is flushed before the manifest. A failed manifest update leaves the
    actual row intact for research_archive.inspect_archive to diagnose.
    """
    def __init__(self, root: str | Path, *, fixture: str, profile: str,
                 channels: int, camera_index: int | str, plan: dict):
        root = Path(root)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("explicit existing private root required")
        root = root.resolve(strict=True)
        _text(fixture)
        _text(profile)
        if type(channels) is not int or not 1 <= channels <= 512:
            raise ValueError("invalid channel count")
        if type(camera_index) is not int:
            _text(camera_index)
        elif camera_index < 0:
            raise ValueError("invalid camera index")
        _json_bytes(plan)
        created = _time(time.time())
        self._directory = Path(tempfile.mkdtemp(prefix="fixture_research_", dir=root))
        self._dir_id, _ = _identity(self._directory, directory=True)
        self._lock = threading.Lock()
        self._closed = False
        self._poisoned = False
        self._manifest = {
            "version": 1, "kind": "fixture_research",
            "session_id": self._directory.name,
            "created_at": created, "updated_at": created, "fixture": fixture,
            "profile": profile, "channels": channels, "camera_index": camera_index,
            "plan": json.loads(_json_bytes(plan)), "samples": 0,
            "image_sets": 0, "image_bytes": 0,
            "privacy": "Metrics only. No raw image or video file created by this writer.",
        }
        self._manifest_raw = _json_bytes(self._manifest)
        self._sample_path = self._directory / "samples.jsonl"
        with self._sample_path.open("xb") as stream:
            stream.flush()
            os.fsync(stream.fileno())
        self._sample_id, self._size = _identity(self._sample_path)
        _atomic_json(self._directory / "manifest.json", self._manifest_raw)
        self._checkpoint_raw = None
        self._sample_digest = hashlib.sha256()

    @property
    def directory(self):
        return self._directory

    def _time(self):
        now = _time(time.time())
        if now < self._manifest["updated_at"]:
            raise ValueError("archive clock went backwards")
        return now

    def _check(self):
        if self._closed or self._poisoned:
            raise RuntimeError("archive writer closed or interrupted")
        try:
            if _identity(self._directory, directory=True)[0] != self._dir_id:
                raise ValueError("session directory changed")
            if _identity(self._sample_path) != (self._sample_id, self._size):
                raise ValueError("sample file changed; inspect archive")
            manifest = self._directory / "manifest.json"
            if _identity(manifest)[1] != len(self._manifest_raw):
                raise ValueError("manifest changed")
            if manifest.read_bytes() != self._manifest_raw:
                raise ValueError("manifest changed")
            checkpoint = self._directory / "checkpoint.json"
            if self._checkpoint_raw is None:
                if checkpoint.exists() or checkpoint.is_symlink():
                    raise ValueError("checkpoint appeared externally")
            elif (_identity(checkpoint)[1] != len(self._checkpoint_raw)
                  or checkpoint.read_bytes() != self._checkpoint_raw):
                raise ValueError("checkpoint changed")
            candidate = self._directory / "candidate_fixture.json"
            if candidate.exists() or candidate.is_symlink():
                raise ValueError("candidate appeared externally")
        except (OSError, ValueError):
            self._poisoned = True
            raise

    def _write_manifest(self, value, raw):
        _atomic_json(self._directory / "manifest.json", raw)
        self._manifest = value
        self._manifest_raw = raw

    def append(self, record: dict) -> Path:
        with self._lock:
            self._check()
            if not isinstance(record, dict) or set(record) & {"version", "created_at"}:
                raise ValueError("reserved observation field")
            now = self._time()
            row = {**record, "version": 1, "created_at": now}
            raw = _json_bytes(row, limit=MAX_LINE, line=True)
            # Validate the actual serialized record against the existing reader.
            _classify(json.loads(raw))
            if row["channel"] > self._manifest["channels"]:
                raise ValueError("channel outside declared fixture")
            count = self._manifest["samples"] + 1
            _count(count)
            if self._size + len(raw) > MAX_SAMPLES:
                raise ValueError("archive sample limit exceeded")
            manifest = self._manifest | {"samples": count, "updated_at": now}
            manifest_raw = _json_bytes(manifest)
            try:
                fd = os.open(self._sample_path, os.O_WRONLY | os.O_APPEND |
                             getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
                with os.fdopen(fd, "ab") as stream:
                    info = os.fstat(stream.fileno())
                    if ((info.st_dev, info.st_ino) != self._sample_id or
                            info.st_nlink != 1 or info.st_size != self._size
                            or not stat.S_ISREG(info.st_mode)):
                        raise ValueError("sample file changed before append")
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                self._size += len(raw)
                self._sample_digest.update(raw)
                self._write_manifest(manifest, manifest_raw)
            except (OSError, ValueError):
                self._poisoned = True
                raise
            return self._sample_path

    def _state(self, state):
        raw = _json_bytes(state)
        copy = json.loads(raw)
        if "observation_count" in copy:
            if _count(copy["observation_count"]) != self._manifest["samples"]:
                raise ValueError("checkpoint count does not match written rows")
        if "next_index" in copy:
            _count(copy["next_index"])
        return copy

    def checkpoint(self, state: dict) -> Path:
        with self._lock:
            self._check()
            path = self._directory / "checkpoint.json"
            raw = _json_bytes({"version": 1, "session_id": self._directory.name,
                               "state": self._state(state), "updated_at": self._time()})
            try:
                _atomic_json(path, raw)
                self._checkpoint_raw = raw
            except OSError:
                self._poisoned = True
                raise
            return path

    def checkpoint_snapshot(self):
        """Read the exact checkpoint owned by this writer, never an old run."""
        with self._lock:
            self._check()
            return None if self._checkpoint_raw is None else _decode(self._checkpoint_raw)

    def recorded_observations(self):
        """Read bounded, verified rows from the same still-owned session."""
        with self._lock:
            self._check()
            try:
                digest = hashlib.sha256()
                rows = []
                fd = os.open(self._sample_path, os.O_RDONLY |
                             getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
                with os.fdopen(fd, "rb") as stream:
                    def check_file():
                        info = os.fstat(stream.fileno())
                        if ((info.st_dev, info.st_ino) != self._sample_id or
                                info.st_nlink != 1 or info.st_size != self._size
                                or not stat.S_ISREG(info.st_mode)):
                            raise ValueError("sample file changed")
                    check_file()
                    size = 0
                    while raw := stream.readline(MAX_LINE + 1):
                        size += len(raw)
                        if (len(raw) > MAX_LINE or not raw.endswith(b"\n") or
                                size > MAX_SAMPLES or len(rows) >= MAX_ROWS):
                            raise ValueError("invalid archive sample limits")
                        row = _decode(raw)
                        _classify(row)
                        if row["channel"] > self._manifest["channels"]:
                            raise ValueError("channel outside declared fixture")
                        digest.update(raw)
                        rows.append(row)
                    check_file()
                if (size != self._size or len(rows) != self._manifest["samples"] or
                        digest.digest() != self._sample_digest.digest()):
                    raise ValueError("sample content changed; inspect archive")
                self._check()
                return tuple(rows)
            except (OSError, ValueError):
                self._poisoned = True
                raise

    def finish(self, state: dict, candidate: dict, reason: str = "completed"):
        with self._lock:
            self._check()
            now = self._time()
            path = self._directory / "candidate_fixture.json"
            raw = _json_bytes(candidate)
            manifest = self._manifest | {
                "updated_at": now, "finished_at": now, "finish_reason": _text(reason),
                "research_state": self._state(state), "candidate_file": path.name}
            manifest_raw = _json_bytes(manifest)
            try:
                _atomic_json(path, raw)
                self._write_manifest(manifest, manifest_raw)
            except OSError:
                self._poisoned = True
                raise
            self._closed = True
            return self._directory / "manifest.json", path
