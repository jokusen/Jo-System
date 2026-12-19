"""Pure, bounded metadata segmentation for JoData manifests (Python 3.10+).

No file content, backup authority, network access or deletion. The root digest
must be retained separately to detect a substituted manifest.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

MAX_JSON = 4 * 1024**2
MAX_TOTAL = 12 * 1024**2
MAX_ROWS = 30_000
ROWS_PER_SEGMENT = 1024
MAX_SEGMENTS = 128
FIELDS = ("files", "omissions")
HEX = re.compile(r"[0-9a-f]{64}")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def nonfinite(_):
    raise ValueError("nonfinite JSON value")


def decode(raw, limit):
    require(type(raw) is bytes and 0 < len(raw) <= limit, "JSON byte limit")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                          parse_constant=nonfinite)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("invalid JSON encoding or depth") from exc


def validate(manifest):
    require(type(manifest) is dict and manifest.get("schema") ==
            "jodata-project-cas-v1", "manifest schema")
    require(all(type(manifest.get(k)) is list and
                len(manifest[k]) <= MAX_ROWS for k in FIELDS), "row count")
    require(bool(manifest["files"]), "empty file list")
    paths = set()
    for row in manifest["files"]:
        require(type(row) is dict and set(row) == {"path", "size", "sha256"},
                "file entry fields")
        path = row["path"]
        require(type(path) is str and 0 < len(path) <= 4096 and
                "\\" not in path and ":" not in path and "\x00" not in path and
                all(x not in ("", ".", "..") for x in path.split("/")),
                "relative file path required")
        require(path not in paths, "duplicate file path")
        paths.add(path)
        require(type(row["size"]) is int and row["size"] >= 0 and
                type(row["sha256"]) is str and HEX.fullmatch(row["sha256"]),
                "file size or digest")
    for path in paths:
        prefix = path
        while "/" in prefix:
            prefix = prefix.rsplit("/", 1)[0]
            require(prefix not in paths, "file/directory path conflict")
    for row in manifest["omissions"]:
        require(type(row) is dict and set(row) == {"path", "reason"} and
                all(type(row[k]) is str for k in row), "omission fields")


def split_manifest(raw):
    """Return canonical root bytes and ordered segment bytes. No file writes."""
    parent = decode(raw, MAX_TOTAL)
    validate(parent)
    descriptors, blocks = [], []
    total = 0
    for field in FIELDS:
        for offset in range(0, len(parent[field]), ROWS_PER_SEGMENT):
            rows = parent[field][offset:offset + ROWS_PER_SEGMENT]
            block = encode({"schema": "prospective-manifest-shard-v1",
                            "field": field, "offset": offset, "rows": rows})
            total += len(block)
            require(len(block) <= MAX_JSON and total <= MAX_TOTAL and
                    len(blocks) < MAX_SEGMENTS, "segment budget")
            descriptors.append({"field": field, "offset": offset, "count": len(rows),
                                "bytes": len(block), "sha256": digest(block)})
            blocks.append(block)
    root = encode({"schema": "prospective-manifest-root-v1",
                   "metadata": {k: v for k, v in parent.items() if k not in FIELDS},
                   "counts": {k: len(parent[k]) for k in FIELDS},
                   "semantic_sha256": digest(encode(parent)), "shards": descriptors})
    require(len(root) <= MAX_JSON and total + len(root) <= MAX_TOTAL, "root budget")
    return root, blocks


def restore_manifest(root, segments, root_sha256):
    """Reconstruct metadata from ordered segments and a separately trusted pin."""
    require(type(root) is bytes and 0 < len(root) <= MAX_JSON and
            digest(root) == root_sha256, "root digest")
    doc = decode(root, MAX_JSON)
    require(type(doc) is dict and set(doc) ==
            {"schema", "metadata", "counts", "semantic_sha256", "shards"} and
            doc["schema"] == "prospective-manifest-root-v1", "root schema")
    metadata, counts, descriptors = (doc[k] for k in ("metadata", "counts", "shards"))
    require(type(metadata) is dict and not set(FIELDS).intersection(metadata),
            "metadata fields")
    require(type(counts) is dict and set(counts) == set(FIELDS) and
            all(type(n) is int and 0 <= n <= MAX_ROWS for n in counts.values()) and
            counts["files"] > 0, "root counts")
    expected = [(field, offset, min(ROWS_PER_SEGMENT, counts[field] - offset))
                for field in FIELDS
                for offset in range(0, counts[field], ROWS_PER_SEGMENT)]
    require(type(descriptors) is list and
            0 < len(descriptors) == len(expected) <= MAX_SEGMENTS, "segment count")
    restored = {**metadata, "files": [], "omissions": []}
    iterator, total = iter(segments), len(root)
    for (field, offset, count), desc in zip(expected, descriptors):
        require(type(desc) is dict and set(desc) ==
                {"field", "offset", "count", "bytes", "sha256"} and
                desc["field"] == field and type(desc["offset"]) is int and
                desc["offset"] == offset and type(desc["count"]) is int and
                desc["count"] == count, "segment descriptor")
        raw = next(iterator, None)
        require(type(raw) is bytes and 0 < len(raw) <= MAX_JSON and
                type(desc["bytes"]) is int and len(raw) == desc["bytes"] and
                digest(raw) == desc["sha256"], "segment digest or size")
        total += len(raw)
        require(total <= MAX_TOTAL, "total byte budget")
        block = decode(raw, MAX_JSON)
        require(type(block) is dict and set(block) ==
                {"schema", "field", "offset", "rows"} and
                block["schema"] == "prospective-manifest-shard-v1" and
                block["field"] == field and type(block["offset"]) is int and
                block["offset"] == offset and type(block["rows"]) is list and
                len(block["rows"]) == count, "segment structure")
        restored[field].extend(block["rows"])
    sentinel = object()
    require(next(iterator, sentinel) is sentinel, "unexpected extra segment")
    validate(restored)
    require(digest(encode(restored)) == doc["semantic_sha256"], "semantic digest")
    return restored


def main():
    parser = argparse.ArgumentParser(description="Manifest lokal im Speicher segmentieren und rückprüfen.")
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        with args.manifest.open("rb") as stream:
            raw = stream.read(MAX_TOTAL + 1)
        root, blocks = split_manifest(raw)
        pin = digest(root)
        recovered = restore_manifest(root, iter(blocks), pin)
        require(recovered == decode(raw, MAX_TOTAL), "round-trip mismatch")
    except (OSError, ValueError, UnicodeError, RecursionError):
        print("Manifestprüfung abgebrochen: ungültige Daten oder Ressourcengrenze.", file=sys.stderr)
        return 2
    print(json.dumps({"files": len(recovered["files"]),
                      "omissions": len(recovered["omissions"]),
                      "segments": len(blocks), "root_bytes": len(root),
                      "max_segment_bytes": max(map(len, blocks)),
                      "metadata_roundtrip": True,
                      "file_restore_verified": False}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
