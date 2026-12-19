"""Verify a bounded offline layout against an independently supplied index pin.

Metadata consistency only. No file reads, cloud checks, backup or deletion
authority. The trusted index pin must originate outside the observed bundle.
"""
import re
import time

from . import archive_layout as layout
from . import manifest_segments as codec

HEX = re.compile("[0-9a-f]{64}")


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest_string(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def verify_layout(index_raw, index_sha256, root, segments, recipe_raw, parts,
                  *, seconds=10):
    """Check all ordered metadata; reject omissions, substitutions and extras.

    segments and parts may be iterators. At most the indexed number of entries
    plus one is consumed. The existing bounded planner regenerates the expected
    part manifests from the restored parent. No source manifest is needed.
    """
    deadline = time.monotonic() + min(30, max(0, seconds))
    layout.check_time(deadline)
    need(type(index_raw) is bytes and 0 < len(index_raw) <= codec.MAX_JSON
         and digest_string(index_sha256)
         and codec.digest(index_raw) == index_sha256, "index pin")
    index = codec.decode(index_raw, codec.MAX_JSON)
    need(type(index) is dict and set(index) ==
         {"schema", "root_sha256", "shard_sha256", "recipe_sha256", "part_sha256"}
         and index["schema"] == "prospective-generation-index-v1", "index schema")
    need(digest_string(index["root_sha256"]) and
         digest_string(index["recipe_sha256"]), "index digest")
    for field, cap in (("shard_sha256", codec.MAX_SEGMENTS),
                       ("part_sha256", layout.MAX_PARTS)):
        pins = index[field]
        need(type(pins) is list and 0 < len(pins) <= cap
             and all(digest_string(x) for x in pins)
             and len(set(pins)) == len(pins), "index list")

    need(type(root) is bytes and 0 < len(root) <= codec.MAX_JSON
         and codec.digest(root) == index["root_sha256"], "root pin")
    iterator = iter(segments)
    blocks, total = [], len(root)
    sentinel = object()
    for pin in index["shard_sha256"]:
        layout.check_time(deadline)
        block = next(iterator, None)
        need(type(block) is bytes and 0 < len(block) <= codec.MAX_JSON
             and codec.digest(block) == pin, "segment pin")
        total += len(block)
        need(total <= codec.MAX_TOTAL, "segment total budget")
        blocks.append(block)
    need(next(iterator, sentinel) is sentinel, "extra segment")

    recipes = codec.decode(recipe_raw, codec.MAX_JSON)
    canonical_recipes = codec.encode(recipes)
    need(codec.digest(canonical_recipes) == index["recipe_sha256"], "recipe pin")
    restored = codec.restore_manifest(root, iter(blocks), index["root_sha256"])
    layout.check_time(deadline)
    expected_root, expected_blocks, expected_parts, expected_index = layout.plan_manifest(
        codec.encode(restored), canonical_recipes,
        seconds=max(0, deadline - time.monotonic()))
    need(root == expected_root and blocks == expected_blocks
         and index_raw == expected_index, "layout binding")
    iterator = iter(parts)
    part_bytes = 0
    for expected, pin in zip(expected_parts, index["part_sha256"]):
        layout.check_time(deadline)
        actual = next(iterator, None)
        need(type(actual) is bytes and 0 < len(actual) <= codec.MAX_JSON
             and codec.digest(actual) == pin and actual == expected, "part binding")
        part_bytes += len(actual)
        need(part_bytes <= layout.MAX_PART_METADATA, "part metadata budget")
    need(next(iterator, sentinel) is sentinel, "extra part")
    layout.check_time(deadline)
    return dict(files=len(restored["files"]), omissions=len(restored["omissions"]),
                segments=len(blocks), parts=len(expected_parts),
                part_metadata_bytes=part_bytes, metadata_verified=True,
                file_restore_verified=False, external_verified=False,
                authorizes_deletion=False)
