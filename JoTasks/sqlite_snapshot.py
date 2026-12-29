"""Shared standalone-copy check for the existing read-only JoTasks readers."""
from pathlib import Path


def check_standalone_snapshot(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("not a standalone backup")
    path=path.resolve(strict=True)
    for suffix in ("-wal","-shm","-journal"):
        sidecar=Path(str(path)+suffix)
        if sidecar.exists() or sidecar.is_symlink():
            raise ValueError("not a standalone backup")
    # SQLite immutable mode ignores omitted WAL transactions; a main-file
    # copy in WAL mode is not evidence that all committed jobs are present.
    with path.open("rb") as stream:
        header=stream.read(100)
    if len(header)!=100 or header[:16]!=b"SQLite format 3\x00" or header[18:20]!=b"\x01\x01":
        raise ValueError("not a rollback-journal backup")
    return path
