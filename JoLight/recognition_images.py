"""Private OFF/ON/difference image triplets in the original VisionStore layout.

Only caller-supplied BGR arrays are encoded. Nothing is captured or uploaded.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import struct
import tempfile
import zlib

LABELS = ("off", "on", "diff")
MAX_IMAGE_BYTES = 2_000_000_000
MAX_PIXELS = 4096 * 4096
MAX_IMAGE_FILES = 300_000
_NAME = re.compile(r"(.{1,512})_(off|on|diff)\.(jpg|png)")


def _png(image):
    height, width = image.shape[:2]
    rgb = image[..., ::-1]
    rows = b"".join(b"\x00" + rgb[y].tobytes() for y in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)

    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def encode_triplet(images):
    import numpy as np
    if not isinstance(images, (tuple, list)) or len(images) != 3:
        raise ValueError("exactly OFF, ON and difference images required")
    shape = None
    for image in images:
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                or image.ndim != 3 or image.shape[2] != 3
                or not all(1 <= n <= 4096 for n in image.shape[:2])
                or image.shape[0] * image.shape[1] > MAX_PIXELS
                or (shape is not None and shape != image.shape)):
            raise ValueError("matching bounded uint8 BGR images required")
        shape = image.shape
    try:
        import cv2
    except ImportError:
        cv2 = None
    if cv2 is None:
        return "png", tuple(_png(image) for image in images)
    encoded = []
    for image in images:
        ok, data = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if not ok or not data.size:
            raise OSError("JPEG encoding failed")
        encoded.append(data.tobytes())
    return "jpg", tuple(encoded)


def publish_triplet(directory: Path, sample_id: str, extension: str, data):
    """Flush all temp files, then exclusively publish each original flat name.

    If publication stops partway, retain already-linked files for inspection.
    No successful manifest update is made by this helper.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", sample_id) or extension not in ("jpg", "png"):
        raise ValueError("unsafe image identity")
    if len(data) != 3:
        raise ValueError("incomplete image triplet")
    targets = [directory / f"{sample_id}_{label}.{extension}" for label in LABELS]
    # Check both supported variants, not only the selected encoding.
    for label in LABELS:
        for ext in ("jpg", "png"):
            if os.path.lexists(directory / f"{sample_id}_{label}.{ext}"):
                raise FileExistsError("image sample already exists")
    temps = []
    try:
        for content in data:
            fd, name = tempfile.mkstemp(prefix=".triplet-", suffix=".tmp", dir=directory)
            temps.append(name)
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        for name, target in zip(temps, targets):
            os.link(name, target)
    finally:
        for name in temps:
            os.unlink(name)
    return targets


def inspect_inventory(root: Path, locator_ids: set[str], samples_valid: bool,
                      reported_sets: int, reported_bytes: int):
    """Check only names, file types and sizes; never open/decode image contents."""
    directory = root / "images"
    try:
        info = directory.lstat()
    except FileNotFoundError:
        return {"directory": "missing", "complete_sets": 0, "partial_sets": 0,
                "unassociated_sets": 0, "unrecognized_entries": 0, "image_bytes": 0,
                "count_status": "matches" if reported_sets == reported_bytes == 0 and samples_valid
                else "unverified"}
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("invalid images directory")
    groups = {}
    total = unrecognized = total_bytes = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            total += 1
            if total > MAX_IMAGE_FILES:
                raise ValueError("image inventory limit exceeded")
            match = _NAME.fullmatch(entry.name)
            info = entry.stat(follow_symlinks=False)
            if not match or not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
                unrecognized += 1
                continue
            sample, label, extension = match.groups()
            groups.setdefault(sample, set()).add((label, extension))
            total_bytes += info.st_size
    complete = partial = unassociated = 0
    for sample, members in groups.items():
        if sample not in locator_ids:
            unassociated += 1
        elif any(members == {(label, ext) for label in LABELS} for ext in ("jpg", "png")):
            complete += 1
        else:
            partial += 1
    status = ("unverified" if not samples_valid or partial or unassociated or unrecognized else
              "matches" if (complete, total_bytes) == (reported_sets, reported_bytes) else "mismatch")
    return {"directory": "present", "complete_sets": complete, "partial_sets": partial,
            "unassociated_sets": unassociated, "unrecognized_entries": unrecognized,
            "image_bytes": total_bytes, "count_status": status}
