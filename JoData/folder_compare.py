"""Compare file contents in two local, stable directory trees."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

from .manifest_compare import compare


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _fingerprint(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _digest(path: Path, before: os.stat_result) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        if _fingerprint(os.fstat(stream.fileno())) != _fingerprint(before):
            raise OSError(f"Datei beim Öffnen verändert: {path}")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if _fingerprint(os.fstat(stream.fileno())) != _fingerprint(before):
            raise OSError(f"Datei beim Lesen verändert: {path}")
    if _fingerprint(path.lstat()) != _fingerprint(before):
        raise OSError(f"Datei nach dem Lesen verändert: {path}")
    return digest.hexdigest()


def _manifest(root: Path) -> dict[str, str]:
    manifest: dict[str, str] = {}
    pending = [root]
    while pending:
        folder = pending.pop()
        before = folder.lstat()
        if _is_link(before) or not stat.S_ISDIR(before.st_mode):
            raise OSError(f"Kein regulärer Ordner oder Link: {folder}")
        with os.scandir(folder) as entries:
            for entry in entries:
                path = Path(entry.path)
                info = entry.stat(follow_symlinks=False)
                if _is_link(info):
                    raise OSError(f"Link oder Verknüpfung wird nicht verfolgt: {path}")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode):
                    manifest[path.relative_to(root).as_posix()] = _digest(path, info)
                else:
                    raise OSError(f"Keine reguläre Datei: {path}")
        if _fingerprint(folder.lstat()) != _fingerprint(before):
            raise OSError(f"Ordner beim Lesen verändert: {folder}")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Zwei Ordner nur lesend nach Dateiinhalt vergleichen.")
    parser.add_argument("quelle", type=Path)
    parser.add_argument("kopie", type=Path)
    args = parser.parse_args()
    try:
        result = compare(_manifest(args.quelle), _manifest(args.kopie))
    except OSError as exc:
        print(f"Vergleich abgebrochen: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return int(any(result[key] for key in ("mismatched", "missing", "extra")))


if __name__ == "__main__":
    raise SystemExit(main())
