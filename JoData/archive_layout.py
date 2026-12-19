"""Offline archive metadata planner. No archive creation or backup authority."""
from pathlib import PurePosixPath
import re
import time

from . import manifest_segments as codec

SOURCE_CAP = 32 * 1024**2
ENTRY_CAP = 1024
DIR_CAP = 2048
MAX_PARTS = 4096
MAX_PART_METADATA = 64 * 1024**2


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_time(deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError("planning time budget")


def validate_rows(rows):
    codec.validate(dict(schema="jodata-project-cas-v1", files=rows, omissions=[]))
    sizes = {}
    for row in rows:
        digest, size = row["sha256"], row["size"]
        need(digest not in sizes or sizes[digest] == size, "conflicting digest size")
        sizes[digest] = size


def expand(parent, recipes, deadline):
    validate_rows(parent["files"])
    need(type(recipes) is list and len(recipes) <= codec.MAX_ROWS, "recipe count")
    bypath = {}
    for recipe in recipes:
        need(type(recipe) is dict and set(recipe) == {"path", "size", "sha256", "chunks"}
             and type(recipe["path"]) is str and recipe["path"] not in bypath,
             "recipe fields")
        bypath[recipe["path"]] = recipe
    rows = []
    for row in parent["files"]:
        check_time(deadline)
        if row["size"] <= SOURCE_CAP:
            need(row["path"] not in bypath, "unexpected recipe")
            rows.append(row)
        else:
            recipe = bypath.pop(row["path"], None)
            need(recipe is not None and type(recipe["size"]) is int
                 and all(recipe[k] == row[k] for k in ("path", "size", "sha256")),
                 "recipe binding")
            chunks = recipe["chunks"]
            need(type(chunks) is list and 0 < len(chunks) <= codec.MAX_ROWS
                 and len(rows) + len(chunks) <= codec.MAX_ROWS, "chunk count")
            validate_rows(chunks)
            need(sum(c["size"] for c in chunks) == row["size"], "chunk size")
            for i, chunk in enumerate(chunks):
                check_time(deadline)
                need(chunk["path"] == f'.jodata-chunks/{row["sha256"]}/{i:06d}'
                     and chunk["size"] == min(SOURCE_CAP, row["size"] - i * SOURCE_CAP)
                     and chunk["size"] > 0, "chunk layout")
            rows.extend(chunks)
        need(len(rows) <= codec.MAX_ROWS, "expanded entry limit")
    need(not bypath, "extra recipe")
    validate_rows(rows)
    return rows


def partition(rows, deadline):
    validate_rows(rows)
    parts, current, dirs, size = [], [], set(), 0
    for row in rows:
        check_time(deadline)
        need(row["size"] <= SOURCE_CAP, "object size")
        ancestors = set(PurePosixPath(row["path"]).parents)
        need(len(ancestors) <= DIR_CAP, "path depth")
        if current and (len(current) >= ENTRY_CAP or size + row["size"] > SOURCE_CAP
                        or len(dirs | ancestors) > DIR_CAP):
            parts.append(current)
            need(len(parts) < MAX_PARTS, "part count")
            current, dirs, size = [], set(), 0
        current.append(row)
        dirs.update(ancestors)
        size += row["size"]
    if current:
        parts.append(current)
    need(bool(parts), "empty layout")
    return parts


def plan_manifest(parent_raw, recipe_raw, *, seconds=10):
    """Return root, ordered segments, ordered part manifests and index bytes.

    Input is bounded JSON metadata. Large files require independently prepared
    chunk recipes; no file content is read or checked by this module.
    """
    deadline = time.monotonic() + min(30, max(0, seconds))
    check_time(deadline)
    parent = codec.decode(parent_raw, codec.MAX_TOTAL)
    codec.validate(parent)
    generation = parent.get("generation")
    need(type(generation) is str and re.fullmatch("[0-9a-f]{32}", generation),
         "generation identity")
    need(type(parent.get("project")) is str
         and re.fullmatch("[A-Za-z0-9_-]+", parent["project"]), "project identity")
    recipes = codec.decode(recipe_raw, codec.MAX_JSON)
    root, segments = codec.split_manifest(parent_raw)
    pin = codec.digest(root)
    recipe_pin = codec.digest(codec.encode(recipes))
    rows = expand(parent, recipes, deadline)
    groups = partition(rows, deadline)
    parts, total = [], 0
    for i, entries in enumerate(groups):
        check_time(deadline)
        part_id = codec.digest(f"{generation}:layout-v3:{i}:{pin}:{recipe_pin}".encode())[:32]
        data = {**{k: v for k, v in parent.items() if k not in ("files", "omissions")},
                "files": entries, "omissions": parent["omissions"],
                "original_file_recipes": recipes, "layout_version": 3,
                "coverage_scope": "PART_OF_PROJECT_GENERATION",
                "generation": part_id, "parent_generation": generation,
                "parent_root_sha256": pin, "recipe_sha256": recipe_pin,
                "part_index": i, "parts_total": len(groups)}
        raw = codec.encode(data)
        total += len(raw)
        need(len(raw) <= codec.MAX_JSON and total <= MAX_PART_METADATA,
             "part metadata budget")
        parts.append(raw)
    index = codec.encode(dict(schema="prospective-generation-index-v1",
                              root_sha256=pin,
                              shard_sha256=[codec.digest(b) for b in segments],
                              recipe_sha256=recipe_pin,
                              part_sha256=[codec.digest(b) for b in parts]))
    need(len(index) <= codec.MAX_JSON, "index budget")
    check_time(deadline)
    return root, segments, parts, index
