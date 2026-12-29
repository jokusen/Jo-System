"""Read-only preview of queued JoTasks work and existing CPU test history.

This module NEVER queues or executes jobs. The public CLI accepts an explicit standalone SQLite copy, not a live queue,
command, stability override or external provider. Default is fail-closed.
"""
import argparse
import json
from pathlib import Path
import sqlite3
import time
import sys

from JoTasks.resource_policy import JobSpec, read_linux_snapshot
from JoTasks.planning_batch import plan_batch
from JoTasks.telemetry import event


# Conservative estimates for already-authorized JoTasks kinds; not benchmarks.
ESTIMATES = {
    "system": JobSpec("diagnostic", ram_mib=128, expected_local_seconds=10),
    "services": JobSpec("diagnostic", ram_mib=128, expected_local_seconds=15),
    "gpu": JobSpec("diagnostic", ram_mib=128, expected_local_seconds=15),
    "disks": JobSpec("diagnostic", ram_mib=128, io_heavy=True,
                     expected_local_seconds=20),
    "recovery": JobSpec("diagnostic", ram_mib=128, io_heavy=True,
                        expected_local_seconds=20),
    "git": JobSpec("diagnostic", ram_mib=256, io_heavy=True,
                   expected_local_seconds=30),
    "jolight_cpu_smoke": JobSpec("test", cpu_threads=2, ram_mib=2048,
                                io_heavy=True, expected_local_seconds=120),
}

MAX_ROWS = 20


def preview_jobs(connection, host, *, now_seconds=None, limit=MAX_ROWS):
    """Bounded read-only selection; recommend at most one local slot per batch."""
    if type(limit) is not int or not 1 <= limit <= MAX_ROWS:
        raise ValueError("invalid preview limit")
    if now_seconds is None:
        now_seconds = time.time()
    rows = connection.execute(
        """SELECT id,kind,priority,status,due FROM jobs
           WHERE status IN ('running','queued','paused')
           ORDER BY CASE status WHEN 'running' THEN 0
                      WHEN 'queued' THEN 1 ELSE 2 END,
                    priority DESC, id ASC LIMIT ?""", (limit,)).fetchall()
    return plan_batch(rows, host, ESTIMATES, now_seconds=now_seconds)


def preview_history(connection, *, limit=MAX_ROWS):
    """Expose allowlisted numeric measurements only. Never return result_excerpt."""
    if type(limit) is not int or not 1 <= limit <= MAX_ROWS:
        raise ValueError("invalid history limit")
    rows = connection.execute(
        """SELECT job_id,status,passed,failed,errors,duration_ms,
                  git_revision,suite_signature,provenance
           FROM job_runs WHERE kind='jolight_cpu_smoke'
           ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
    history = []
    for job_id, status, passed, failed, errors, duration, revision, signature, source in rows:
        if type(job_id) is not int or not 1 <= job_id <= 2**53-1 or status not in ("done", "failed"):
            continue
        metrics = {}
        for key, value in (("passed", passed), ("failed", failed),
                           ("errors", errors), ("duration_ms", duration)):
            if value is not None:
                metrics[key] = value
        try:
            safe = event("job_" + str(job_id), "local", status, metrics,
                         git_revision=revision or "")
        except (TypeError, ValueError):
            # Corrupt/unknown rows are skipped rather than printed or guessed.
            continue
        safe["provenance"] = source if source in ("measured", "legacy_last") else "unknown"
        safe["suite_signature"] = (
            signature if isinstance(signature, str) and len(signature) == 64
            and all(ch in "0123456789abcdef" for ch in signature) else "")
        safe["provenance_complete"] = bool(
            safe["provenance"] == "measured" and safe["git_revision"]
            and safe["suite_signature"])
        # Complete provenance is not a regression verdict. Compare identical
        # suite signatures, source versions and run contexts separately.
        history.append(safe)
    return history


def preview_connection(connection, host, *, now_seconds=None):
    return {
        "schema": "jocontrol-preview-v1",
        "mode": "read_only_dry_run",
        "host_verified_stable": host.stable,
        "rescue_state": host.rescue_state,
        "jobs": preview_jobs(connection, host, now_seconds=now_seconds),
        "history": preview_history(connection),
    }


def main(argv=None):
    """Read an explicitly supplied, standalone SQLite backup; never write it."""
    parser = argparse.ArgumentParser(description="Preview a standalone JoTasks SQLite backup (read only)")
    parser.add_argument("snapshot", type=Path, help="complete closed SQLite backup in rollback-journal mode")
    args = parser.parse_args(argv)
    path = args.snapshot
    try:
        # A detached WAL file is not a complete snapshot. Refuse all SQLite
        # sidecars and WAL-mode headers rather than silently dropping changes.
        if path.is_symlink() or not path.is_file() or any(
                Path(str(path) + suffix).exists() or Path(str(path) + suffix).is_symlink()
                for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("not a standalone backup")
        with path.open("rb") as stream:
            header = stream.read(100)
        if len(header) != 100 or header[:16] != b"SQLite format 3\x00" or header[18:20] != b"\x01\x01":
            raise ValueError("not a rollback-journal backup")
        host = read_linux_snapshot()
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1",
                                     uri=True, timeout=2)
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            report = preview_connection(connection, host)
        finally:
            connection.close()
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
        print("JoTasks-Sicherung nicht auswertbar; keine Aenderung", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
