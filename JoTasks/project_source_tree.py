# SPDX-License-Identifier: EUPL-1.2
"""Bounded read-only source tree digest from the existing JoTasks regression.

Retains the original sorted relative-path/SHA-256 digest format. Descriptor-
relative traversal rejects directory swaps, symlinks, and changed entries.
This is source evidence only, not a launch, installation or authority check.
"""
import hashlib
import json
import os
from pathlib import Path
import stat

from .project_host_evidence import (DIR_FLAGS, FILE_FLAGS, directory_ok,
                                    identity, require_custody)

MAX_DIRECTORIES = 512
MAX_FILES = 4096
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024


def _open_root(root):
    # Anchor every path segment: a replaced ancestor must not redirect
    # a read into an unrelated directory.
    fd = os.open("/", DIR_FLAGS)
    try:
        for part in root.parts[1:]:
            next_fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def tree_digest(root, file_count, max_bytes):
    """Bounded, exact file inventory; reject links and unsafe metadata."""
    require_custody()
    root = Path(root)
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("SOURCE_PATH")
    if (type(file_count) is not int or not 1 <= file_count <= MAX_FILES
            or type(max_bytes) is not int or not 1 <= max_bytes <= MAX_TOTAL_BYTES):
        raise ValueError("SOURCE_LIMITS")
    uid = os.geteuid()
    files, total, directories = {}, 0, 0
    stamps = {}

    def names(fd):
        result = []
        with os.scandir(fd) as entries:
            for entry in entries:
                result.append(entry.name)
                if len(result) > file_count + MAX_DIRECTORIES:
                    raise ValueError("SOURCE_COUNT")
        return sorted(result)

    def visit(fd, prefix):
        nonlocal total, directories
        directories += 1
        before_dir = os.fstat(fd)
        if directories > MAX_DIRECTORIES or not directory_ok(before_dir, uid):
            raise ValueError("SOURCE_DIRECTORY")
        stamps[prefix] = identity(before_dir)
        entries = names(fd)
        for name in entries:
            p = f"{prefix}/{name}" if prefix else name
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(before.st_mode):
                child = os.open(name, DIR_FLAGS, dir_fd=fd)
                try:
                    if identity(os.fstat(child)) != identity(before):
                        raise ValueError("SOURCE_CHANGED")
                    visit(child, p)
                    if identity(os.fstat(child)) != identity(os.stat(name, dir_fd=fd, follow_symlinks=False)):
                        raise ValueError("SOURCE_CHANGED")
                finally:
                    os.close(child)
                continue
            if len(files) >= file_count:
                raise ValueError("SOURCE_COUNT")
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != uid
                    or before.st_nlink != 1 or before.st_mode & 0o022
                    or not 0 <= before.st_size <= min(max_bytes-total, MAX_FILE_BYTES)):
                raise ValueError("SOURCE_FILE")
            child = os.open(name, FILE_FLAGS, dir_fd=fd)
            with os.fdopen(child, "rb") as stream:
                if identity(os.fstat(stream.fileno())) != identity(before):
                    raise ValueError("SOURCE_CHANGED")
                raw = stream.read(before.st_size + 1)
                after = os.fstat(stream.fileno())
                if (len(raw) != before.st_size or identity(before) != identity(after)
                        or identity(after) != identity(os.stat(name, dir_fd=fd, follow_symlinks=False))):
                    raise ValueError("SOURCE_CHANGED")
            total += len(raw)
            files[p] = hashlib.sha256(raw).hexdigest()
            stamps[p] = identity(before)
        if names(fd) != entries or identity(os.fstat(fd)) != identity(before_dir):
            raise ValueError("SOURCE_CHANGED")

    def recheck(fd, prefix, seen):
        # Catch files that changed after they were individually hashed.
        # This is still a review-time observation, not an atomic FS snapshot.
        before = os.fstat(fd)
        if stamps.get(prefix) != identity(before):
            raise ValueError("SOURCE_CHANGED")
        seen.add(prefix)
        for name in names(fd):
            p = f"{prefix}/{name}" if prefix else name
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stamps.get(p) != identity(info):
                raise ValueError("SOURCE_CHANGED")
            if stat.S_ISDIR(info.st_mode):
                child = os.open(name, DIR_FLAGS, dir_fd=fd)
                try:
                    recheck(child, p, seen)
                    if stamps[p] != identity(os.stat(name, dir_fd=fd, follow_symlinks=False)):
                        raise ValueError("SOURCE_CHANGED")
                finally:
                    os.close(child)
            else:
                seen.add(p)
        if identity(os.fstat(fd)) != identity(before):
            raise ValueError("SOURCE_CHANGED")

    fd = _open_root(root)
    try:
        before = os.fstat(fd)
        visit(fd, "")
        seen = set()
        recheck(fd, "", seen)
        if seen != set(stamps):
            raise ValueError("SOURCE_CHANGED")
        if (root.resolve(strict=True) != root
                or identity(root.lstat()) != identity(before)):
            raise ValueError("SOURCE_CHANGED")
        if len(files) != file_count:
            raise ValueError("SOURCE_COUNT")
    finally:
        os.close(fd)
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
