#!/usr/bin/env python3
"""Validate a JoLight Delivery Bundle v1 without third-party dependencies."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any

_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SAFE_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_SAFE_SCOPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_TOP_KEYS = {
    "schema", "repository", "parent_sha", "target_branch", "scope",
    "commit_message", "files", "tests", "hardware_action", "unified_patch", "notes",
}
_FILE_KEYS = {"path", "action", "mode", "sha256", "content_utf8"}
_TEST_KEYS = {"name", "status", "command", "details"}
_REGULAR_MODES = {"100644", "100755"}


class BundleError(ValueError):
    pass


MAX_BUNDLE_BYTES = 2 * 1024 * 1024


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise BundleError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(value):
    raise BundleError("non-finite JSON value")


def loads_bundle(raw: bytes) -> dict[str, Any]:
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= MAX_BUNDLE_BYTES:
        raise BundleError("bundle size is outside the supported range")
    try:
        bundle = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                            parse_constant=_reject_constant)
        if type(bundle) is not dict:
            raise BundleError("bundle root must be an object")
        # Reject lone surrogate characters, including JSON escape sequences.
        json.dumps(bundle, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (UnicodeError, ValueError, RecursionError, TypeError) as exc:
        if isinstance(exc, BundleError):
            raise
        raise BundleError("bundle must be strict UTF-8 JSON") from exc
    return bundle


def git_read(root: str | Path, *args: str, check: bool = False):
    """Read trusted local checkout metadata; no hooks, lazy fetch or writes."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="")
    try:
        return subprocess.run(
            ["git", "-C", str(root), "-c", "core.fsmonitor=false",
             "-c", "core.hooksPath=" + os.devnull, "-c", "protocol.allow=never", *args],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
            timeout=10, check=check,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BundleError("local Git metadata read failed") from exc


def _reject_unknown(mapping: dict[str, Any], allowed: set[str], where: str) -> None:
    if any(type(key) is not str for key in mapping):
        raise BundleError(f"invalid {where} field")
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise BundleError(f"unknown {where} fields: {', '.join(unknown)}")


def _require_string(bundle: dict[str, Any], key: str) -> str:
    value = bundle.get(key)
    if not isinstance(value, str) or not value:
        raise BundleError(f"{key} must be a non-empty string")
    return value


def _validate_path(path: str) -> None:
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise BundleError(f"path contains control characters: {path!r}")
    if "\\" in path:
        raise BundleError(f"path uses backslashes: {path}")
    if path.startswith("/") or path.endswith("/") or "//" in path:
        raise BundleError(f"unsafe repository path: {path}")
    raw_parts = path.split("/")
    if any(part in ("", ".", "..") or part.casefold() == ".git" for part in raw_parts):
        raise BundleError(f"unsafe repository path: {path}")
    if PurePosixPath(path).is_absolute():
        raise BundleError(f"absolute path is forbidden: {path}")


def _validate_branch(value: str) -> None:
    if not _SAFE_BRANCH.fullmatch(value):
        raise BundleError("target_branch violates the canonical identifier contract")
    parts = value.split("/")
    if (
        value.endswith((".", "/"))
        or ".." in value
        or "//" in value
        or "@{" in value
        or any(part.startswith(".") or part.endswith(".lock") for part in parts)
    ):
        raise BundleError("target_branch violates the canonical identifier contract")


def _validate_scope(value: str) -> None:
    if not _SAFE_SCOPE.fullmatch(value):
        raise BundleError("scope violates the canonical identifier contract")


def _reject_ancestor_paths(paths: set[str]) -> None:
    for path in paths:
        parts = path.split("/")
        for end in range(1, len(parts)):
            ancestor = "/".join(parts[:end])
            if ancestor in paths:
                raise BundleError(
                    f"manifest path may not be an ancestor of another entry: {ancestor} -> {path}"
                )


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _git_header_name(name: str, *, quote_high: bool) -> str:
    """Encode a known safe UTF-8 path using Git's C-style header quoting."""
    escaped = []
    needs_quote = False
    for char in name:
        if char in ('"', "\\"):
            escaped.append("\\" + char)
            needs_quote = True
        elif quote_high and ord(char) >= 128:
            escaped.extend(f"\\{byte:03o}" for byte in char.encode("utf-8"))
            needs_quote = True
        else:
            escaped.append(char)
    content = "".join(escaped)
    return '"' + content + '"' if needs_quote else content


def _patch_paths(patch: str, expected_paths: set[str]) -> set[str]:
    # We already have the exact manifest. Match complete canonical Git
    # headers, rather than splitting on ambiguous embedded spaces or trying
    # to interpret Git's octal escapes as shell syntax. Allow either
    # core.quotePath setting. A rename cannot match a same-path header.
    headers: dict[str, str] = {}
    for path in expected_paths:
        for quote_high in (False, True):
            old = _git_header_name("a/" + path, quote_high=quote_high)
            new = _git_header_name("b/" + path, quote_high=quote_high)
            header = f"diff --git {old} {new}"
            if header in headers and headers[header] != path:
                raise BundleError("ambiguous Git patch header")
            headers[header] = path

    paths: set[str] = set()
    for raw_line in patch.split("\n"):
        line = raw_line.removesuffix("\r")
        if line == "GIT binary patch" or (line.startswith("Binary files ") and line.endswith(" differ")):
            raise BundleError("binary patches are forbidden")
        if not line.startswith("diff --git "):
            continue
        path = headers.get(line)
        if path is None or path in paths:
            raise BundleError("patch/manifest path mismatch: unexpected or duplicate Git header")
        paths.add(path)
    if not paths:
        raise BundleError("unified_patch contains no diff --git file headers")
    return paths


def _git_tree_entry(repo_root: str, parent_sha: str, path: str) -> tuple[str, str] | None:
    proc = git_read(repo_root, "ls-tree", "-z", "--full-tree", parent_sha,
                    "--", f":(literal){path}")
    if proc.returncode != 0:
        error = proc.stderr.decode("utf-8", errors="replace").strip()
        raise BundleError(f"cannot inspect parent tree for {path}: {error}")
    entries = [entry for entry in proc.stdout.split(b"\0") if entry]
    if not entries:
        return None
    if len(entries) != 1:
        raise BundleError(f"ambiguous parent-tree entry: {path}")
    try:
        left, returned_path_raw = entries[0].split(b"\t", 1)
        mode_raw, object_type_raw, _sha = left.split(b" ", 2)
        returned_path = returned_path_raw.decode("utf-8")
        mode = mode_raw.decode("ascii")
        object_type = object_type_raw.decode("ascii")
    except (ValueError, UnicodeDecodeError) as exc:
        raise BundleError(f"malformed parent-tree response: {path}") from exc
    if returned_path != path:
        raise BundleError(f"parent-tree path mismatch: expected {path}, got {returned_path}")
    return mode, object_type


def validate_parent_tree(bundle: dict[str, Any], *, repo_root: str, parent_sha: str | None = None) -> None:
    validate_bundle(bundle)
    root = Path(repo_root)
    if not root.exists():
        raise BundleError("parent repo root does not exist")
    parent = _require_string(bundle, "parent_sha")
    if parent_sha is not None and parent_sha != parent:
        raise BundleError("parent argument differs from bundle")
    if not _SHA40.fullmatch(parent):
        raise BundleError("parent_sha must be a lowercase 40-character SHA")
    commit = git_read(root, "cat-file", "-t", parent)
    if commit.returncode != 0 or commit.stdout.strip() != b"commit":
        raise BundleError("exact parent commit is unavailable in parent repo root")

    for item in bundle["files"]:
        path = item["path"]
        action = item["action"]
        entry = _git_tree_entry(str(root), parent, path)
        if entry is not None:
            mode, object_type = entry
            if object_type == "tree" or mode == "040000":
                raise BundleError(f"manifest path resolves to a directory in parent tree: {path}")
            if mode not in _REGULAR_MODES or object_type != "blob":
                raise BundleError(f"manifest path is not a regular file in parent tree: {path}")
        if action == "add" and entry is not None:
            raise BundleError(f"add path already exists in parent tree: {path}")
        if action in {"update", "delete"} and entry is None:
            raise BundleError(f"{action} path is missing from parent tree: {path}")

        parts = path.split("/")
        for end in range(1, len(parts)):
            ancestor = "/".join(parts[:end])
            ancestor_entry = _git_tree_entry(str(root), parent, ancestor)
            if ancestor_entry is None:
                continue
            mode, object_type = ancestor_entry
            if object_type != "tree" or mode != "040000":
                raise BundleError(f"parent path component is not a directory: {ancestor}")


def validate_bundle(
    bundle: dict[str, Any], *, repository: str | None = None,
    expected_parent: str | None = None, target_branch: str | None = None,
    expected_scope: str | None = None, parent_repo_root: str | None = None,
) -> dict[str, Any]:
    if type(bundle) is not dict or any(type(key) is not str for key in bundle):
        raise BundleError("bundle root must be an object")
    try:
        encoded = json.dumps(bundle, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (UnicodeError, ValueError, RecursionError, TypeError) as exc:
        raise BundleError("bundle must contain valid UTF-8 JSON values") from exc
    if len(encoded) > MAX_BUNDLE_BYTES:
        # Compact serialization can be smaller than the default whitespace.
        encoded = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_BUNDLE_BYTES:
            raise BundleError("bundle size is outside the supported range")
    _reject_unknown(bundle, _TOP_KEYS, "top-level")
    if bundle.get("schema") != "jolight-delivery-v1":
        raise BundleError("schema must be jolight-delivery-v1")

    repo = _require_string(bundle, "repository")
    if not _REPO.fullmatch(repo):
        raise BundleError("repository must be owner/name")
    if repository is not None and repo != repository:
        raise BundleError(f"repository mismatch: expected {repository}, got {repo}")

    parent = _require_string(bundle, "parent_sha")
    if not _SHA40.fullmatch(parent):
        raise BundleError("parent_sha must be a lowercase 40-character SHA")
    if expected_parent is not None and parent != expected_parent:
        raise BundleError(f"stale parent: expected {expected_parent}, got {parent}")

    branch = _require_string(bundle, "target_branch")
    _validate_branch(branch)
    if target_branch is not None and branch != target_branch:
        raise BundleError(f"target branch mismatch: expected {target_branch}, got {branch}")

    scope = _require_string(bundle, "scope")
    _validate_scope(scope)
    if expected_scope is not None and scope != expected_scope:
        raise BundleError(f"scope mismatch: expected {expected_scope}, got {scope}")

    message = _require_string(bundle, "commit_message")
    if len(message) > 200:
        raise BundleError("commit_message must be at most 200 characters")
    if bundle.get("hardware_action") != "NONE":
        raise BundleError("hardware_action must be NONE")
    if "notes" in bundle and not isinstance(bundle["notes"], str):
        raise BundleError("notes must be a string")

    files = bundle.get("files")
    if not isinstance(files, list) or not files:
        raise BundleError("files must be a non-empty list")

    seen: set[str] = set()
    manifest: list[dict[str, str]] = []
    for index, item in enumerate(files):
        if not isinstance(item, dict):
            raise BundleError(f"files[{index}] must be an object")
        _reject_unknown(item, _FILE_KEYS, f"files[{index}]")
        path = item.get("path")
        action = item.get("action")
        mode = item.get("mode")
        digest = item.get("sha256")
        if not isinstance(path, str) or not path:
            raise BundleError(f"files[{index}].path must be non-empty")
        _validate_path(path)
        if path in seen:
            raise BundleError(f"duplicate path: {path}")
        seen.add(path)
        if type(action) is not str or action not in {"add", "update", "delete"}:
            raise BundleError(f"invalid action for {path}: {action}")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise BundleError(f"invalid sha256 for {path}")

        if action == "delete":
            if "mode" in item:
                raise BundleError(f"delete entry must not contain mode: {path}")
            if "content_utf8" in item:
                raise BundleError(f"delete entry must not contain content_utf8: {path}")
            if digest != hashlib.sha256(b"").hexdigest():
                raise BundleError(f"delete sha256 must be the empty-content digest: {path}")
        else:
            if type(mode) is not str or mode not in _REGULAR_MODES:
                raise BundleError(f"mode must be 100644 or 100755 for {action}: {path}")
            content = item.get("content_utf8")
            if not isinstance(content, str):
                raise BundleError(f"content_utf8 is required for {action}: {path}")
            if _hash_text(content) != digest:
                raise BundleError(f"sha256 mismatch: {path}")
        manifest_item = {"path": path, "action": str(action), "sha256": digest}
        if action != "delete":
            manifest_item["mode"] = mode
        manifest.append(manifest_item)

    _reject_ancestor_paths(seen)

    patch = bundle.get("unified_patch")
    has_patch = isinstance(patch, str) and bool(patch.strip())
    if patch is not None and not isinstance(patch, str):
        raise BundleError("unified_patch must be a string")
    if has_patch:
        patch_paths = _patch_paths(patch, seen)
        if patch_paths != seen:
            missing = sorted(seen - patch_paths)
            extra = sorted(patch_paths - seen)
            raise BundleError(f"patch/manifest path mismatch: missing={missing}, extra={extra}")

    tests = bundle.get("tests")
    if not isinstance(tests, list) or not tests:
        raise BundleError("tests must be a non-empty list")
    for index, test in enumerate(tests):
        if not isinstance(test, dict):
            raise BundleError(f"tests[{index}] must be an object")
        _reject_unknown(test, _TEST_KEYS, f"tests[{index}]")
        name = test.get("name")
        status = test.get("status")
        if not isinstance(name, str) or not name:
            raise BundleError(f"tests[{index}].name must be non-empty")
        if type(status) is not str or status not in {"PASS", "FAIL", "SKIP", "WARN"}:
            raise BundleError(f"invalid test status for {name}: {status}")
        for optional in ("command", "details"):
            if optional in test and not isinstance(test[optional], str):
                raise BundleError(f"tests[{index}].{optional} must be a string")

    if parent_repo_root is not None:
        validate_parent_tree(bundle, repo_root=parent_repo_root, parent_sha=parent)

    return {
        "ok": True,
        "schema": "jolight-delivery-v1",
        "repository": repo,
        "parent_sha": parent,
        "target_branch": branch,
        "scope": scope,
        "file_count": len(files),
        "has_unified_patch": has_patch,
        "has_complete_file_contents": True,
        "parent_tree_checked": parent_repo_root is not None,
        "manifest": manifest,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle")
    parser.add_argument("--repository")
    parser.add_argument("--expected-parent")
    parser.add_argument("--target-branch")
    parser.add_argument("--expected-scope")
    parser.add_argument("--parent-repo-root")
    args = parser.parse_args(argv)

    try:
        with open(args.bundle, "rb") as handle:
            bundle = loads_bundle(handle.read(MAX_BUNDLE_BYTES + 1))
        result = validate_bundle(
            bundle,
            repository=args.repository,
            expected_parent=args.expected_parent,
            target_branch=args.target_branch,
            expected_scope=args.expected_scope,
            parent_repo_root=args.parent_repo_root,
        )
    except (OSError, json.JSONDecodeError, BundleError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2

    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
