# SPDX-License-Identifier: EUPL-1.2
"""Read-only local resource observations, using the existing JoControl contract.

Archive roles are generic caller-supplied observations. No private database,
device identifier, rescue source, or queue path is assumed or opened.
"""
import math
from pathlib import Path
import shutil
import time

from JoControl.host_observation import (
    observation, validate, psi_full, swap_usage, MIN_FREE_MIB, MIN_RAM_MIB,
    MAX_MEMORY_PSI, MAX_IO_PSI,
)

MAX_AGE = {"reserve": 900, "archive": 172800, "copies": 7200}
STATES = frozenset({"RUNNING", "DONE", "CONTINUE", "WAIT_RESOURCES",
                    "WAIT_PROOF", "WAIT_APPROVAL", "WAIT_MEDIA"})

def archive_observation(rows, now):
    """Assess explicit generic role snapshots; never infer rescue clearance."""
    if type(now) not in (int,float) or not 0 < now <= 2**53-1 or not math.isfinite(now):
        return "unknown"
    if type(rows) not in (tuple,list) or len(rows) != len(MAX_AGE):
        return "unknown"
    found = {}
    for row in rows:
        if type(row) not in (list,tuple) or len(row)!=4:
            return "unknown"
        name,state,started,finished=row
        if type(name) is not str or name not in MAX_AGE or name in found or type(state) is not str or state not in STATES:
            return "unknown"
        stamp = started if state == "RUNNING" else finished
        if type(stamp) not in (int,float) or not 0 < stamp <= 2**53-1 or not math.isfinite(stamp):
            return "unknown"
        if not 0 <= now-stamp <= MAX_AGE[name]:
            return "unknown"
        found[name] = state
    if found.keys() != MAX_AGE.keys():
        return "unknown"
    if any(found[n] == "RUNNING" for n in ("archive","copies")):
        return "archive_running"
    if found["archive"] == found["copies"] == "DONE":
        return "archive_jobs_done"
    return "archive_work_pending"

def read_observation(host, *, archive_rows=None, now=None):
    """Read RAM/free disk/PSI/swap; missing archive information stays unknown."""
    def optional(call):
        try:
            return call()
        except (OSError,ValueError,TypeError,OverflowError):
            return None
    return observation(ram=host.available_ram_mib,
        free=optional(lambda: shutil.disk_usage(Path.home()).free//1048576),
        memory=optional(lambda: psi_full(Path("/proc/pressure/memory").read_text())),
        io=optional(lambda: psi_full(Path("/proc/pressure/io").read_text())),
        swap=optional(lambda: swap_usage(Path("/proc/meminfo").read_text())),
        archive=archive_observation(archive_rows,time.time() if now is None else now))
