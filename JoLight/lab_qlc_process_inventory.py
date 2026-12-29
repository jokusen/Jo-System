"""Passive Linux /proc USB-DMX writer inventory. No hardware device opens.

Observing no /proc owner does not prove no direct libusb/Art-Net writers,
nor that a real independent BLACKOUT exists. Never authorizes live output.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys


class ProcessInventoryDenied(ValueError):
    """Stable sanitized failure reason; no device serials or host paths."""


@dataclass(frozen=True)
class ProcessObservation:
    pid: int
    name: str
    fd_targets: tuple[str, ...]
    fds_complete: bool
    character_devices: tuple[int, ...] = ()


def summarize_process_candidates(
    records: tuple[ProcessObservation, ...], *,
    target_tty_path: str,
    target_tty_rdev: int,
    enumeration_complete: bool,
) -> dict[str, object]:
    """Only aggregate evidence from a frozen process snapshot."""
    if (not isinstance(target_tty_path, str)
            or not target_tty_path.startswith("/dev/")
            or type(target_tty_rdev) is not int or target_tty_rdev <= 0):
        raise ProcessInventoryDenied("SERIAL_TARGET_UNVERIFIED")
    if (type(enumeration_complete) is not bool
            or type(records) is not tuple
            or any(type(p) is not ProcessObservation for p in records)):
        raise ProcessInventoryDenied("PROCESS_INVENTORY_INVALID")
    if any(type(p.pid) is not int or p.pid <= 0 or type(p.name) is not str
           or type(p.fds_complete) is not bool
           or type(p.fd_targets) is not tuple
           or any(type(x) is not str for x in p.fd_targets)
           or type(p.character_devices) is not tuple
           or any(type(x) is not int or x <= 0 for x in p.character_devices)
           for p in records) or len({p.pid for p in records}) != len(records):
        raise ProcessInventoryDenied("PROCESS_INVENTORY_INVALID")
    qlc = [p for p in records if p.name.casefold() == "qlcplus"]
    # A character device may be opened through aliases or bind mounts.
    # st_rdev comparison avoids the false negative from fd symlink text.
    users = [p for p in records if target_tty_rdev in p.character_devices]
    other = [p for p in users if p.name.casefold() != "qlcplus"]
    complete = enumeration_complete and all(p.fds_complete for p in records)
    return {
        "state": "passive_inventory_only" if complete else "inventory_incomplete",
        "read_only": True,
        "qlc_process_count": len(qlc),
        "tty_process_count": len(users),
        "non_qlc_tty_process_count": len(other),
        "duplicate_qlc_processes": len(qlc) > 1,
        "tty_writer_conflict_observed": bool(other),
        "process_observations_complete": complete,
        "procfs_global_visibility_verified": False,
        "usb_bus_writers_absence_proven": False,
        "artnet_writer_exclusivity_proven": False,
        "independent_blackout_verified": False,
        "real_hardware_ready": False,
    }


def _validate_by_id(device_by_id: str) -> tuple[str, int]:
    if not isinstance(device_by_id, str) or not device_by_id:
        raise ProcessInventoryDenied("EXPECTED_BY_ID_PATH_REQUIRED")
    candidate = PurePosixPath(device_by_id)
    # Require an exact child of /dev/serial/by-id: no traversal, double
    # slash, trailing slash, dot components, or unlinked device aliases.
    canonical_parent = "/dev/serial/by-id/"
    if (not device_by_id.startswith(canonical_parent)
            or device_by_id != str(candidate)
            or candidate.parent != PurePosixPath("/dev/serial/by-id")
            or candidate.name in ("", ".", "..")
            or not os.path.islink(device_by_id)):
        raise ProcessInventoryDenied("EXPECTED_BY_ID_PATH_REQUIRED")
    try:
        resolved = os.path.realpath(device_by_id)
        metadata = os.stat(resolved)  # metadata only; does NOT open device
        if not resolved.startswith("/dev/") or not stat.S_ISCHR(metadata.st_mode):
            raise ProcessInventoryDenied("SERIAL_TARGET_UNVERIFIED")
        return resolved, metadata.st_rdev
    except ProcessInventoryDenied:
        raise
    except (OSError, ValueError):
        raise ProcessInventoryDenied("SERIAL_TARGET_UNVERIFIED") from None


def inspect_linux_proc(
    proc_root: Path = Path("/proc"), *,
    device_by_id: str,
) -> dict[str, object]:
    """Read trusted procfs metadata without opening QLC, tty, USB or LAN."""
    if sys.platform != "linux":
        raise ProcessInventoryDenied("LINUX_PROC_REQUIRED")
    target, target_rdev = _validate_by_id(device_by_id)
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        raise ProcessInventoryDenied("PROCESS_INVENTORY_UNAVAILABLE") from None
    records: list[ProcessObservation] = []
    # Even a fully readable /proc sample cannot certify host-wide
    # visibility: hidepid=2 or PID namespaces can silently omit processes
    # without any permission error. This diagnostic has no external proof
    # of host-global scope, so absence must ALWAYS remain unverified.
    complete = False
    for entry in entries:
        if not entry.name.isdecimal():
            continue
        try:
            pid = int(entry.name)
            name = (entry / "comm").read_text(
                encoding="utf-8", errors="replace").strip()
            try:
                fds = list((entry / "fd").iterdir())
                fds_complete = True
            except FileNotFoundError:
                complete = False
                continue
            except OSError:
                fds, fds_complete = [], False
            targets: list[str] = []
            rdevs: list[int] = []
            for fd in fds:
                try:
                    targets.append(os.readlink(fd))
                    info = os.stat(fd)  # /proc/PID/fd/N metadata; no open()
                    if stat.S_ISCHR(info.st_mode):
                        rdevs.append(info.st_rdev)
                except OSError:
                    fds_complete = False
            records.append(ProcessObservation(
                pid, name, tuple(targets), fds_complete, tuple(rdevs)))
        except (OSError, ValueError):
            complete = False
    return summarize_process_candidates(
        tuple(records), target_tty_path=target,
        target_tty_rdev=target_rdev, enumeration_complete=complete,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only Linux /proc inventory; never a DMX authorization")
    parser.add_argument("--device-by-id", required=True)
    args = parser.parse_args(argv)
    try:
        summary = inspect_linux_proc(device_by_id=args.device_by_id)
    except ProcessInventoryDenied as exc:
        print(json.dumps({
            "state": "blocked", "reason": str(exc),
            "read_only": True, "real_hardware_ready": False,
            "usb_bus_writers_absence_proven": False,
            "artnet_writer_exclusivity_proven": False,
            "independent_blackout_verified": False,
            "process_observations_complete": False,
            "procfs_global_visibility_verified": False,
        }, sort_keys=True))
        return 3
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["process_observations_complete"] and not (
        summary["duplicate_qlc_processes"] or
        summary["tty_writer_conflict_observed"]
    ) else 3


if __name__ == "__main__":
    raise SystemExit(main())
