"""Existing VisionStore long-learning recognition dataset, without live resume.

V1 manifest and JSONL metrics records. An explicit trusted private folder,
single writer, optional explicit private image triplets, no model promotion or hardware actions.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import sys
import threading
import time
import uuid

from .research_archive import MAX_JSON, MAX_LINE, MAX_ROWS, MAX_SAMPLES, _count, _decode, _object, _regular, _time, _version
from .research_writer import _atomic_json, _identity, _json_bytes
from .vision_autonomy import LongLearningPlan, MODE_DATASET
from .recognition_images import MAX_IMAGE_BYTES, encode_triplet, inspect_inventory, publish_triplet


def _label(value, *, empty=False, limit=256):
    if not isinstance(value, str) or not (0 if empty else 1) <= len(value) <= limit:
        raise ValueError("invalid dataset label")
    return value


def _session_plan(snapshot):
    copy = _decode(_json_bytes(snapshot))
    plan = LongLearningPlan.from_snapshot(copy)
    return copy, plan


def _sample(raw):
    _version(raw)
    _time(raw.get("created_at"))
    _label(raw.get("sample_id"), limit=512)
    kind = _label(raw.get("kind"))
    _label(raw.get("fixture"), empty=True)
    if not isinstance(raw.get("payload"), dict):
        raise ValueError("invalid sample payload")
    _json_bytes(raw, limit=MAX_LINE, line=True)
    return kind


def inspect_dataset(directory: str | Path, *, include_images: bool = False):
    """Inspect a stable copy; optional image inventory uses names and sizes only."""
    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("explicit dataset directory required")
    manifest = _object(root / "manifest.json")
    _version(manifest)
    _label(manifest.get("session_id"))
    _, plan = _session_plan(manifest.get("plan"))
    if plan.session_id != manifest["session_id"]:
        raise ValueError("manifest and plan session mismatch")
    expected = _count(manifest.get("samples"))
    created = _time(manifest.get("created_at"))
    updated = _time(manifest.get("updated_at"))
    if updated < created:
        raise ValueError("invalid manifest chronology")
    finish = manifest.get("finished_at")
    # The original records finish after its last manifest update.
    if finish is not None and _time(finish) < updated:
        raise ValueError("invalid dataset finish time")
    if finish is not None and plan.is_running:
        raise ValueError("finished manifest still has a running plan")
    images = _count(manifest.get("image_sets"))
    image_bytes = manifest.get("image_bytes")
    if type(image_bytes) is not int or image_bytes < 0:
        raise ValueError("invalid reported image bytes")
    path = root / "samples.jsonl"
    present = _regular(path, MAX_SAMPLES)
    recorded = invalid = duplicate = total = total_bytes = errors = calibrations = locators = 0
    seen = set()
    locator_ids = set()
    if present:
        with path.open("rb") as stream:
            while line := stream.readline(MAX_LINE + 1):
                total += 1
                total_bytes += len(line)
                if total > MAX_ROWS or total_bytes > MAX_SAMPLES or len(line) > MAX_LINE:
                    raise ValueError("dataset size limit exceeded")
                try:
                    if not line.endswith(b"\n"):
                        raise ValueError("torn record")
                    row = _decode(line)
                    kind = _sample(row)
                except (ValueError, UnicodeError, RecursionError):
                    invalid += 1
                    continue
                identity = row["sample_id"]
                if identity in seen:
                    duplicate += 1
                    continue
                seen.add(identity)
                recorded += 1
                errors += kind == "error"
                calibrations += kind == "calibration"
                locators += kind == "locator"
                if kind == "locator":
                    locator_ids.add(identity)
    status = ("unverified" if not present or invalid or duplicate else
              "matches" if expected == recorded else "mismatch")
    result = {
        "schema": "jolight-recognition-dataset-inspection/v1",
        "sample_file": "present" if present else "missing",
        "manifest_samples": expected, "recorded_rows": recorded,
        "invalid_rows": invalid, "duplicate_rows": duplicate,
        "count_status": status,
        "count_delta": recorded - expected if present and not invalid and not duplicate else None,
        "locator_rows": locators, "calibration_rows": calibrations, "error_rows": errors,
        "plan_mode": plan.settings.mode, "plan_status": plan.status,
        "reported_completed_runs": plan.completed_runs,
        "reported_accepted_runs": plan.accepted_runs,
        "finish_recorded": finish is not None,
        "reported_image_sets": images, "reported_image_bytes": image_bytes,
        "image_content_verified": False, "physical_measurement_verified": False,
        "profile_promotion_authorized": False, "execution_authorized": False,
    }
    if include_images:
        result["image_inventory"] = inspect_inventory(root, locator_ids, status == "matches", images, image_bytes)
    return result


@dataclass(frozen=True, slots=True)
class CalibrationReceipt:
    sample_id: str
    candidate_status: str
    candidate_run_id: str | None = None
    candidate_error: str | None = None


class RecognitionDatasetWriter:
    """Create one new V1 session; existing session ID collisions are errors.

    Appends are flushed before manifest updates. A manifest failure poisons
    this writer so inspection can diagnose the row/count discrepancy.
    """
    def __init__(self, dataset_root: str | Path, snapshot: dict, camera_index: int | str,
                 *, max_image_bytes: int = MAX_IMAGE_BYTES):
        root = Path(dataset_root)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("explicit existing private dataset root required")
        root = root.resolve(strict=True)
        copy, plan = _session_plan(snapshot)
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", plan.session_id)
                or not plan.is_running):
            raise ValueError("invalid new session ID or state")
        if type(camera_index) is int:
            if camera_index < 0:
                raise ValueError("invalid camera index")
        else:
            _label(camera_index)
        if type(max_image_bytes) is not int or not 0 <= max_image_bytes <= MAX_IMAGE_BYTES:
            raise ValueError("invalid image storage limit")
        self._max_image_bytes = max_image_bytes
        self._locator_ids = set()
        self._image_ids = set()
        self._image_directory_id = None
        now = _time(time.time())
        self.directory = root / plan.session_id
        self._manifest = {"version": 1, "session_id": plan.session_id, "created_at": now,
                          "updated_at": now, "camera_index": camera_index, "plan": copy,
                          "samples": 0, "image_sets": 0, "image_bytes": 0,
                          "privacy": "Metrics and optional private OFF/ON/difference stills; no video."}
        self._manifest_raw = _json_bytes(self._manifest)
        self.directory.mkdir(mode=0o700)  # Exclusive creation; no silent resume.
        self._directory_id, _ = _identity(self.directory, directory=True)
        self._sample_path = self.directory / "samples.jsonl"
        with self._sample_path.open("xb") as stream:
            stream.flush()
            os.fsync(stream.fileno())
        self._sample_id, self._size = _identity(self._sample_path)
        self._manifest_path = self.directory / "manifest.json"
        _atomic_json(self._manifest_path, self._manifest_raw)
        self._lock = threading.RLock()
        self._poisoned = self._closed = False

    def _check(self):
        if self._closed or self._poisoned:
            raise RuntimeError("dataset closed or interrupted")
        try:
            if _identity(self.directory, directory=True)[0] != self._directory_id:
                raise ValueError("dataset directory changed")
            if _identity(self._sample_path) != (self._sample_id, self._size):
                raise ValueError("sample file changed")
            if (_identity(self._manifest_path)[1] != len(self._manifest_raw)
                    or self._manifest_path.read_bytes() != self._manifest_raw):
                raise ValueError("manifest changed")
        except (OSError, ValueError):
            self._poisoned = True
            raise

    def _now(self):
        now = _time(time.time())
        if now < self._manifest["updated_at"]:
            raise ValueError("dataset clock moved backwards")
        return now

    def _update(self, value, raw):
        try:
            _atomic_json(self._manifest_path, raw)
        except (OSError, ValueError):
            self._poisoned = True
            raise
        self._manifest, self._manifest_raw = value, raw

    def append(self, kind: str, fixture: str, payload: dict):
        with self._lock:
            self._check()
            if self._manifest["plan"]["status"] != "running":
                raise ValueError("plan is terminal")
            now = self._now()
            identity = f"{time.time_ns()}_{uuid.uuid4().hex}"
            row = {"version": 1, "sample_id": identity, "created_at": now,
                   "kind": kind, "fixture": fixture, "payload": payload}
            raw = _json_bytes(row, limit=MAX_LINE, line=True)
            _sample(_decode(raw))
            count = _count(self._manifest["samples"] + 1)
            if self._size + len(raw) > MAX_SAMPLES:
                raise ValueError("dataset sample limit exceeded")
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
                self._update(manifest, manifest_raw)
            except (OSError, ValueError):
                self._poisoned = True
                raise
            if kind == "locator":
                self._locator_ids.add(identity)
            return self._sample_path, identity

    def record_calibration(self, result: dict, *, candidate_root=None):
        """Route one copied result like the original persist_calibration_result.

        Use the checkpointed plan, not caller-provided mode or authority. A
        recognition dataset never touches the candidate store. Other modes
        retain a linked *candidate*, not an active model. Two archives are not
        an atomic transaction; a partial result is explicit and not replayed.
        """
        from .visual_candidate_store import append_run, validate_run
        with self._lock:
            self._check()
            plan = self._manifest["plan"]
            if plan["status"] != "running" or plan["active_fixture"] is None:
                raise ValueError("checkpoint a running plan with an active fixture first")
            if not isinstance(result, dict) or set(result) & {"run_id","dataset_sample_id","dataset_session_id"}:
                raise ValueError("invalid or already assigned calibration result")
            row = _decode(_json_bytes(result, limit=MAX_LINE))
            camera = self._manifest["camera_index"]
            if (row.get("fixture") != plan["active_fixture"] or
                    type(row.get("camera_index")) is not type(camera) or row.get("camera_index") != camera or
                    type(row.get("accepted_for_learning")) is not bool or
                    ("cycle" in row and (type(row["cycle"]) is not int or row["cycle"] != plan["cycle"]))):
                raise ValueError("calibration does not match checkpointed fixture, camera or cycle")
            _time(row.get("created_at"))
            dataset_only = plan["settings"]["mode"] == MODE_DATASET
            if not dataset_only:
                if candidate_root is None:
                    raise ValueError("explicit existing private candidate root required")
                root = Path(candidate_root)
                if root.is_symlink() or not root.is_dir():
                    raise ValueError("explicit existing private candidate root required")
                validate_run(row)  # Reject bad candidate data before either append.
            _, sample_id = self.append("calibration", row["fixture"], row)
            if dataset_only:
                return CalibrationReceipt(sample_id, "dataset_only")
            linked = row | {"dataset_session_id":plan["session_id"],"dataset_sample_id":sample_id}
            try:
                run_id = append_run(root, linked)
            except (OSError,ValueError,TypeError,RecursionError) as exc:
                # The dataset row and manifest already exist. The candidate
                # write could have failed after replace; do not retry blindly.
                return CalibrationReceipt(sample_id,"candidate_unconfirmed",
                                          candidate_error=type(exc).__name__)
            return CalibrationReceipt(sample_id,"recorded",run_id)

    def save_detection_images(self, sample_id: str, images):
        """Store exactly one private triplet only for a written locator sample.

        An explicit enabled recognition-dataset plan and an explicit call are
        required. The byte ceiling applies to all images written by this writer.
        """
        with self._lock:
            self._check()
            plan = self._manifest["plan"]
            if (plan["status"] != "running" or plan["settings"]["mode"] != MODE_DATASET
                    or plan["settings"]["save_detection_images"] is not True):
                raise ValueError("detection images not enabled for this session")
            if (not isinstance(sample_id, str) or sample_id not in self._locator_ids
                    or sample_id in self._image_ids):
                raise ValueError("unknown or already recorded locator sample")
            extension, encoded = encode_triplet(images)
            added = sum(map(len, encoded))
            count = _count(self._manifest["image_sets"] + 1)
            total = self._manifest["image_bytes"] + added
            if total > self._max_image_bytes:
                return []
            now = self._now()
            manifest = self._manifest | {"image_sets": count, "image_bytes": total,
                                         "updated_at": now}
            raw = _json_bytes(manifest)
            directory = self.directory / "images"
            try:
                if self._image_directory_id is None:
                    directory.mkdir(mode=0o700)
                    self._image_directory_id = _identity(directory, directory=True)[0]
                elif _identity(directory, directory=True)[0] != self._image_directory_id:
                    raise ValueError("image directory changed")
                paths = publish_triplet(directory, sample_id, extension, encoded)
                self._update(manifest, raw)
            except (OSError, ValueError):
                self._poisoned = True
                raise
            self._image_ids.add(sample_id)
            return paths

    def _plan(self, snapshot):
        copy, plan = _session_plan(snapshot)
        prior = self._manifest["plan"]
        # Terminal snapshots may legitimately advance only the observation
        # clock and derived remaining time; no plan state may change.
        clock_fields = {"updated_at", "remaining_s"}
        terminal_changed = (prior["status"] != "running" and
                            any(copy[k] != prior[k] for k in prior if k not in clock_fields))
        if (plan.session_id != prior["session_id"] or copy["settings"] != prior["settings"]
                or copy["started_at"] != prior["started_at"]
                or copy["updated_at"] < prior["updated_at"]
                or any(copy[k] < prior[k] for k in ("completed_runs", "accepted_runs",
                                                   "diagnostic_runs", "locator_failures"))
                or terminal_changed):
            raise ValueError("checkpoint belongs to another or earlier plan")
        return copy, plan

    def checkpoint(self, snapshot):
        with self._lock:
            self._check()
            copy, _ = self._plan(snapshot)
            manifest = self._manifest | {"plan": copy, "updated_at": self._now()}
            self._update(manifest, _json_bytes(manifest))
            return self._manifest_path

    def finish(self, snapshot, reason: str):
        with self._lock:
            self._check()
            copy, plan = self._plan(snapshot)
            if plan.is_running:
                raise ValueError("finish requires terminal plan")
            now = self._now()
            manifest = self._manifest | {"plan": copy, "updated_at": now,
                                         "finished_at": now, "finish_reason": _label(reason)}
            self._update(manifest, _json_bytes(manifest))
            self._closed = True
            return self._manifest_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--image-inventory", action="store_true")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(inspect_dataset(args.directory, include_images=args.image_inventory), allow_nan=False, indent=2))
    except (OSError, ValueError, UnicodeError, RecursionError):
        print("Invalid or unavailable recognition dataset copy.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
