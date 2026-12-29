#!/usr/bin/env python3
"""Read-only public JoLight delivery capsule codec and Git index verifier.

Compatible with the original v1 transport. No apply, stage, receipt or
network actions: validation is not authorization or proof tests ran.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any

from .validate_delivery_bundle import BundleError, git_read, loads_bundle, validate_bundle

BEGIN = "JOLIGHT_DELIVERY_CAPSULE_V1"
END = "JOLIGHT_DELIVERY_CAPSULE_END"
DEFAULT_MAX_COMMENT_CHARS = 55_000
MAX_COMMENT_INPUT_CHARS = 65_536
MAX_BUNDLE_BYTES = 2 * 1024 * 1024
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_SAFE_SCOPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
FORBIDDEN_CONTROL_PATHS = {
    ".gitattributes",
    ".gitmodules",
    "AGENTS.md",
    "tools/delivery_capsule.py",
    "tools/validate_delivery_bundle.py",
    "JoLight/delivery/delivery_capsule.py",
    "JoLight/delivery/validate_delivery_bundle.py",
}
FORBIDDEN_CONTROL_PREFIXES = (
    ".github/",
    "ops/delivery/",
    "JoLight/delivery/",
)
FORBIDDEN_CONTROL_BASENAMES = {
    ".gitattributes",
    "AGENTS.md",
}


class CapsuleError(ValueError):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _has_control_characters(value: str) -> bool:
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _safe_repo_path(path: str) -> None:
    if not isinstance(path, str) or not path:
        raise CapsuleError("empty repository path")
    if _has_control_characters(path):
        raise CapsuleError(f"repository path contains control characters: {path!r}")
    if "\\" in path or path.startswith("/") or path.endswith("/") or "//" in path:
        raise CapsuleError(f"unsafe repository path: {path}")
    parts = path.split("/")
    if any(part in ("", ".", "..") or part.casefold() == ".git" for part in parts):
        raise CapsuleError(f"unsafe repository path: {path}")
    if PurePosixPath(path).is_absolute():
        raise CapsuleError(f"unsafe repository path: {path}")


def _validate_branch(value: str) -> str:
    if not isinstance(value, str) or not _SAFE_BRANCH.fullmatch(value):
        raise CapsuleError("unsafe target_branch")
    parts = value.split("/")
    if (
        value.startswith("-")
        or value.endswith(".")
        or ".." in value
        or "//" in value
        or "@{" in value
        or value.endswith("/")
        or any(part.startswith(".") or part.endswith(".lock") for part in parts)
    ):
        raise CapsuleError("unsafe target_branch")
    return value


def _validate_scope(value: str) -> str:
    if not isinstance(value, str) or not _SAFE_SCOPE.fullmatch(value):
        raise CapsuleError("unsafe scope")
    return value


def render_capsule(bundle_bytes: bytes, *, max_comment_chars: int = DEFAULT_MAX_COMMENT_CHARS) -> str:
    if not isinstance(bundle_bytes, bytes) or not 1 <= len(bundle_bytes) <= MAX_BUNDLE_BYTES:
        raise CapsuleError("bundle size is outside the supported range")
    if type(max_comment_chars) is not int or not 1 <= max_comment_chars <= DEFAULT_MAX_COMMENT_CHARS:
        raise CapsuleError("invalid maximum comment size")
    try:
        bundle_metadata(loads_bundle(bundle_bytes))
    except BundleError as exc:
        raise CapsuleError(str(exc)) from exc

    compressed = gzip.compress(bundle_bytes, compresslevel=9, mtime=0)
    payload = base64.b64encode(compressed).decode("ascii")
    header = (
        f"{BEGIN} encoding=gzip+base64 bundle_sha256={_sha256(bundle_bytes)} "
        f"bundle_size={len(bundle_bytes)} compressed_sha256={_sha256(compressed)} "
        f"compressed_size={len(compressed)}"
    )
    lines = [header]
    lines.extend(payload[i:i + 120] for i in range(0, len(payload), 120))
    lines.append(END)
    rendered = "\n".join(lines) + "\n"
    if len(rendered) > max_comment_chars:
        raise CapsuleError(
            f"capsule comment is too large: {len(rendered)} > {max_comment_chars} characters"
        )
    return rendered


def _parse_header(line: str) -> dict[str, str]:
    parts = line.split()
    if not parts or parts[0] != BEGIN:
        raise CapsuleError("missing capsule begin marker")
    values: dict[str, str] = {}
    for item in parts[1:]:
        if "=" not in item:
            raise CapsuleError("malformed capsule header")
        key, value = item.split("=", 1)
        if not key or key in values:
            raise CapsuleError("duplicate or empty capsule header field")
        values[key] = value
    expected = {"encoding", "bundle_sha256", "bundle_size", "compressed_sha256", "compressed_size"}
    if set(values) != expected:
        raise CapsuleError("unexpected capsule header fields")
    if values["encoding"] != "gzip+base64":
        raise CapsuleError("unsupported capsule encoding")
    if not _SHA256.fullmatch(values["bundle_sha256"]) or not _SHA256.fullmatch(values["compressed_sha256"]):
        raise CapsuleError("invalid capsule digest")
    try:
        bundle_size = int(values["bundle_size"])
        compressed_size = int(values["compressed_size"])
    except ValueError as exc:
        raise CapsuleError("invalid capsule size") from exc
    if not (1 <= bundle_size <= MAX_BUNDLE_BYTES) or not (1 <= compressed_size <= MAX_BUNDLE_BYTES):
        raise CapsuleError("capsule size is outside the supported range")
    return values


def decode_capsule(comment: str, *, expected_sha256: str | None = None) -> bytes:
    if not isinstance(comment, str) or len(comment) > MAX_COMMENT_INPUT_CHARS:
        raise CapsuleError("comment must be bounded text")
    if expected_sha256 is not None and (type(expected_sha256) is not str or not _SHA256.fullmatch(expected_sha256)):
        raise CapsuleError("invalid expected sha256")
    begin_positions = [m.start() for m in re.finditer(r"(?m)^" + re.escape(BEGIN) + r"(?: |$)", comment)]
    end_positions = [m.start() for m in re.finditer(r"(?m)^" + re.escape(END) + r"\s*$", comment)]
    if len(begin_positions) != 1 or len(end_positions) != 1 or end_positions[0] <= begin_positions[0]:
        raise CapsuleError("comment must contain exactly one complete capsule")

    segment = comment[begin_positions[0]:]
    lines = segment.splitlines()
    header = _parse_header(lines[0])
    try:
        end_index = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == END)
    except StopIteration as exc:
        raise CapsuleError("missing capsule end marker") from exc
    b64 = "".join(line.strip() for line in lines[1:end_index])
    try:
        compressed = base64.b64decode(b64, validate=True)
    except Exception as exc:
        raise CapsuleError("invalid base64 capsule payload") from exc
    if len(compressed) != int(header["compressed_size"]):
        raise CapsuleError("compressed size mismatch")
    if _sha256(compressed) != header["compressed_sha256"]:
        raise CapsuleError("compressed sha256 mismatch")

    import zlib
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        bundle = dec.decompress(compressed, MAX_BUNDLE_BYTES + 1)
        if len(bundle) > MAX_BUNDLE_BYTES or dec.unconsumed_tail:
            raise CapsuleError("decoded bundle exceeds maximum size")
        remaining = MAX_BUNDLE_BYTES + 1 - len(bundle)
        bundle += dec.flush(remaining)
    except zlib.error as exc:
        raise CapsuleError("invalid gzip capsule payload") from exc
    if len(bundle) > MAX_BUNDLE_BYTES or dec.unconsumed_tail:
        raise CapsuleError("decoded bundle exceeds maximum size")
    if not dec.eof:
        raise CapsuleError("truncated gzip capsule payload")
    if dec.unused_data:
        raise CapsuleError("trailing gzip data is forbidden")
    if len(bundle) != int(header["bundle_size"]):
        raise CapsuleError("bundle size mismatch")
    digest = _sha256(bundle)
    if digest != header["bundle_sha256"]:
        raise CapsuleError("bundle sha256 mismatch")
    if expected_sha256 is not None and digest != expected_sha256:
        raise CapsuleError("bundle does not match expected sha256")
    try:
        bundle_metadata(loads_bundle(bundle))
    except BundleError as exc:
        raise CapsuleError(str(exc)) from exc
    return bundle


def load_bundle(path: str | Path) -> dict[str, Any]:
    with open(path, "rb") as handle:
        return loads_bundle(handle.read(MAX_BUNDLE_BYTES + 1))


def bundle_metadata(bundle: dict[str, Any]) -> dict[str, Any]:
    try:
        validate_bundle(bundle)
    except BundleError as exc:
        raise CapsuleError(str(exc)) from exc
    branch = _validate_branch(bundle.get("target_branch"))
    scope = _validate_scope(bundle.get("scope"))
    parent = bundle.get("parent_sha")
    if not isinstance(parent, str) or not re.fullmatch(r"[0-9a-f]{40}", parent):
        raise CapsuleError("invalid parent_sha")
    repository = bundle.get("repository")
    if not isinstance(repository, str) or "/" not in repository or _has_control_characters(repository):
        raise CapsuleError("invalid repository")
    message = bundle.get("commit_message")
    if not isinstance(message, str) or not message or "\0" in message:
        raise CapsuleError("invalid commit_message")
    files = bundle.get("files")
    if not isinstance(files, list) or not files:
        raise CapsuleError("bundle has no files")
    paths: list[str] = []
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise CapsuleError("invalid file entry")
        path = entry["path"]
        action = entry.get("action")
        mode = entry.get("mode")
        if action == "delete":
            if "mode" in entry:
                raise CapsuleError(f"delete entry must not contain mode: {path}")
        elif action in {"add", "update"}:
            if mode not in {"100644", "100755"}:
                raise CapsuleError(f"invalid regular-file mode: {path}")
        else:
            raise CapsuleError(f"invalid action: {path}")
        _safe_repo_path(path)
        if path.rsplit("/", 1)[-1].casefold() in {v.casefold() for v in FORBIDDEN_CONTROL_BASENAMES} or (
            path.casefold() in {v.casefold() for v in FORBIDDEN_CONTROL_PATHS}
            or any(path.casefold().startswith(prefix.casefold()) for prefix in FORBIDDEN_CONTROL_PREFIXES)
        ):
            raise CapsuleError(f"delivery capsule may not modify delivery-control path: {path}")
        paths.append(path)
    if len(paths) != len(set(paths)):
        raise CapsuleError("duplicate bundle path")
    return {
        "repository": repository,
        "parent_sha": parent,
        "target_branch": branch,
        "scope": scope,
        "commit_message": message,
        "paths": paths,
    }


def _parse_index_entries(raw: bytes) -> dict[str, list[tuple[int, bytes, str]]]:
    """Parse NUL-delimited ``git ls-files --stage -z`` output without pathspec ambiguity."""
    entries: dict[str, list[tuple[int, bytes, str]]] = {}
    for record in (item for item in raw.split(b"\0") if item):
        try:
            metadata, raw_path = record.split(b"\t", 1)
            mode, raw_oid, raw_stage = metadata.split(b" ")
            # Unchanged index entries may have arbitrary Unix filename bytes.
            # The changed-path check below still requires strict UTF-8.
            path = raw_path.decode("utf-8", "surrogateescape")
            oid = raw_oid.decode("ascii")
            stage = int(raw_stage)
        except (UnicodeDecodeError, ValueError) as exc:
            raise CapsuleError("invalid Git index entry") from exc
        entries.setdefault(path, []).append((stage, mode, oid))
    return entries


def _index_entries(root: Path) -> dict[str, list[tuple[int, bytes, str]]]:
    """Enumerate exact paths, stages, modes, and object IDs from the index."""
    proc = git_read(root, "ls-files", "--stage", "-z", check=True)
    return _parse_index_entries(proc.stdout)


def _read_blob(root: Path, oid: str) -> bytes:
    if not re.fullmatch(r"[0-9a-f]{40}", oid):
        raise CapsuleError("invalid index object ID")
    # Inspect size before reading; this format is text-only and bounded.
    size = git_read(root, "cat-file", "-s", oid, check=True)
    if int(size.stdout) > MAX_BUNDLE_BYTES:
        raise CapsuleError("staged blob exceeds bundle size limit")
    proc = git_read(root, "cat-file", "blob", oid)
    if proc.returncode != 0:
        raise CapsuleError(f"cannot read staged blob object: {oid}")
    return proc.stdout


def verify_index(bundle: dict[str, Any], root: Path) -> None:
    metadata = bundle_metadata(bundle)
    validate_bundle(bundle, parent_repo_root=str(root))
    head = git_read(root, "rev-parse", "HEAD", check=True).stdout.decode("ascii").strip()
    if head != metadata["parent_sha"]:
        raise CapsuleError("checkout HEAD differs from exact bundle parent")
    expected = sorted(metadata["paths"])
    proc = git_read(root, "diff", "--cached", "--name-only", "-z", "--no-renames",
                    "--no-ext-diff", "--no-textconv", "--ignore-submodules=none", head, "--", check=True)
    try:
        actual = sorted(
            item.decode("utf-8") for item in proc.stdout.split(b"\0") if item
        )
    except UnicodeDecodeError as exc:
        raise CapsuleError("staged path is not valid UTF-8") from exc
    if actual != expected:
        raise CapsuleError(f"staged path mismatch: expected={expected}, actual={actual}")

    index_entries = _index_entries(root)
    for entry in bundle["files"]:
        path = entry["path"]
        action = entry["action"]
        entries = index_entries.get(path, [])
        if action == "delete":
            if entries:
                raise CapsuleError(f"deleted path is still present in index: {path}")
            continue
        if not entries:
            raise CapsuleError(f"staged file is missing from index: {path}")
        if len(entries) != 1 or entries[0][0] != 0:
            raise CapsuleError(f"staged file does not have one stage-0 index entry: {path}")
        _stage, mode, oid = entries[0]
        if mode.decode("ascii") != entry["mode"]:
            raise CapsuleError(f"staged file mode mismatch: {path}")
        blob = _read_blob(root, oid)
        if _sha256(blob) != entry["sha256"]:
            raise CapsuleError(f"staged blob hash mismatch: {path}")


def _cmd_encode(args: argparse.Namespace) -> int:
    with open(args.bundle, "rb") as handle:
        data = handle.read(MAX_BUNDLE_BYTES + 1)
    sys.stdout.write(render_capsule(data, max_comment_chars=args.max_comment_chars))
    return 0


def _cmd_decode(args: argparse.Namespace) -> int:
    with open(args.comment_file, "r", encoding="utf-8") as handle:
        comment = handle.read(MAX_COMMENT_INPUT_CHARS + 1)
    data = decode_capsule(comment, expected_sha256=args.expected_sha256)
    if args.output is None:
        sys.stdout.buffer.write(data)
    else:
        # Explicit output only; never overwrite existing files.
        with open(args.output, "xb") as handle:
            handle.write(data)
    return 0


def _cmd_metadata(args: argparse.Namespace) -> int:
    print(json.dumps(bundle_metadata(load_bundle(args.bundle)), sort_keys=True))
    return 0


def _cmd_verify_index(args: argparse.Namespace) -> int:
    verify_index(load_bundle(args.bundle), Path(args.root))
    print(json.dumps({"ok": True, "index_checked": True, "authorization": False}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only delivery validation")
    sub = parser.add_subparsers(dest="command", required=True)
    enc = sub.add_parser("encode")
    enc.add_argument("bundle")
    enc.add_argument("--max-comment-chars", type=int, default=DEFAULT_MAX_COMMENT_CHARS)
    enc.set_defaults(func=_cmd_encode)
    dec = sub.add_parser("decode")
    dec.add_argument("--comment-file", required=True)
    dec.add_argument("--output")
    dec.add_argument("--expected-sha256")
    dec.set_defaults(func=_cmd_decode)
    meta = sub.add_parser("metadata")
    meta.add_argument("bundle")
    meta.set_defaults(func=_cmd_metadata)
    verify = sub.add_parser("verify-index")
    verify.add_argument("bundle")
    verify.add_argument("--root", required=True)
    verify.set_defaults(func=_cmd_verify_index)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (OSError, UnicodeError, CapsuleError, BundleError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
