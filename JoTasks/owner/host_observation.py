"""Read-only resource observations. Never grant, dispatch, or attest stability."""
from contextlib import closing
import math
from pathlib import Path
import re
import shutil
import sqlite3
import time

SCHEMA = "jocontrol-host-observation-v1"
JODATA_DB = Path.home() / "JoData/berichte/aufgaben.sqlite3"
RESERVE = "nvme-reserve"
ARCHIVE = "sha256/RESCUE_ARCHIVE_EXAMPLE"
COPIES = "rescue-working-copies-example"
MAX_AGE = {RESERVE: 900, ARCHIVE: 172800, COPIES: 7200}
STATES = frozenset({"RUNNING", "DONE", "CONTINUE", "WAIT_RESOURCES",
                    "WAIT_PROOF", "WAIT_APPROVAL", "WAIT_MEDIA"})
MIN_FREE_MIB = 32 * 1024
MIN_RAM_MIB = 4096
MAX_MEMORY_PSI = 1.0
MAX_IO_PSI = 5.0
REASONS = frozenset({"LOW_DISK", "LOW_RAM", "MEMORY_PRESSURE", "IO_PRESSURE",
                     "ARCHIVE_RUNNING", "JODATA_UNKNOWN", "MEASUREMENTS_UNKNOWN"})


def psi_full(raw):
    matches = re.findall(r"(?m)^full avg10=([0-9]+(?:\.[0-9]+)?) ", raw)
    if len(matches) != 1:
        raise ValueError("PSI")
    value = float(matches[0])
    if not math.isfinite(value) or not 0 <= value <= 100:
        raise ValueError("PSI")
    return value


def swap_usage(raw):
    values = {}
    for key in ("SwapTotal", "SwapFree"):
        found = re.findall(r"(?m)^" + key + r":\s+(\d+)\s+kB\s*$", raw)
        if len(found) != 1:
            raise ValueError("SWAP")
        values[key] = int(found[0])
    total, free = values["SwapTotal"], values["SwapFree"]
    if free > total:
        raise ValueError("SWAP")
    return (total-free)*100.0/total if total else None


def archive_observation(rows, now):
    # These are JoData archive jobs, not an attestation of raw rescue state.
    if not math.isfinite(now) or now <= 0 or len(rows) != len(MAX_AGE):
        return "unknown"
    found = {}
    for name, state, started, finished in rows:
        if name not in MAX_AGE or name in found or state not in STATES:
            return "unknown"
        stamp = started if state == "RUNNING" else finished
        if type(stamp) not in (int, float) or not math.isfinite(stamp):
            return "unknown"
        if not 0 <= now-stamp <= MAX_AGE[name]:
            return "unknown"
        found[name] = state
    if found.keys() != MAX_AGE.keys():
        return "unknown"
    if any(found[n] == "RUNNING" for n in (ARCHIVE, COPIES)):
        return "archive_running"
    if found[ARCHIVE] == found[COPIES] == "DONE":
        return "archive_jobs_done"
    return "archive_work_pending"


def read_archive():
    # Fixed local queue only; no payloads, disk scans, device probes or writes.
    try:
        if not JODATA_DB.is_file() or JODATA_DB.is_symlink():
            return "unknown"
        with closing(sqlite3.connect(JODATA_DB.as_uri()+"?mode=ro", uri=True, timeout=.2)) as c:
            c.execute("PRAGMA query_only=ON")
            rows = c.execute("SELECT name,state,last_started,last_finished FROM jobs "
                             "WHERE name IN (?,?,?) LIMIT 4", tuple(MAX_AGE)).fetchall()
        return archive_observation(rows, time.time())
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return "unknown"


def observation(*, ram, free, memory, io, swap, archive):
    # A quiet observation is not permission. Swap use is informational.
    reasons = []
    if ram is None or free is None or memory is None or io is None:
        reasons.append("MEASUREMENTS_UNKNOWN")
    if free is not None and free < MIN_FREE_MIB:
        reasons.append("LOW_DISK")
    if ram is not None and ram < MIN_RAM_MIB:
        reasons.append("LOW_RAM")
    if memory is not None and memory > MAX_MEMORY_PSI:
        reasons.append("MEMORY_PRESSURE")
    if io is not None and io > MAX_IO_PSI:
        reasons.append("IO_PRESSURE")
    if archive == "archive_running":
        reasons.append("ARCHIVE_RUNNING")
    elif archive == "unknown":
        reasons.append("JODATA_UNKNOWN")
    return {"schema":SCHEMA, "mode":"observation_only", "ram_mib":ram,
            "free_mib":free, "memory_psi":memory, "io_psi":io,
            "swap_used_pct":swap, "archive":archive,
            "advice":"defer" if reasons else "no_observed_threshold_breach",
            "reasons":reasons}


def read_observation(host):
    def optional(call):
        try:
            return call()
        except (OSError, ValueError, OverflowError):
            return None
    return observation(ram=host.available_ram_mib,
        free=optional(lambda: shutil.disk_usage(Path.home()).free//1048576),
        memory=optional(lambda: psi_full(Path("/proc/pressure/memory").read_text())),
        io=optional(lambda: psi_full(Path("/proc/pressure/io").read_text())),
        swap=optional(lambda: swap_usage(Path("/proc/meminfo").read_text())),
        archive=read_archive())


def validate(value):
    """Allowlist, reject malformed or contradictory observation at UI boundary."""
    keys = {"schema","mode","ram_mib","free_mib","memory_psi","io_psi",
            "swap_used_pct","archive","advice","reasons"}
    if type(value) is not dict or set(value)!=keys or value["schema"]!=SCHEMA or value["mode"]!="observation_only":
        raise ValueError("OBSERVATION_SCHEMA")
    for k in ("ram_mib","free_mib"):
        v=value[k]
        if v is not None and (type(v) is not int or not 0<=v<=2**53-1):
            raise ValueError("OBSERVATION_INT")
    for k in ("memory_psi","io_psi","swap_used_pct"):
        v=value[k]
        if v is not None and (type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=100):
            raise ValueError("OBSERVATION_NUMBER")
    if value["archive"] not in ("unknown","archive_running","archive_jobs_done","archive_work_pending"):
        raise ValueError("OBSERVATION_ARCHIVE")
    expected=observation(ram=value["ram_mib"],free=value["free_mib"],
                         memory=value["memory_psi"],io=value["io_psi"],
                         swap=value["swap_used_pct"],archive=value["archive"])
    if value!=expected:
        raise ValueError("OBSERVATION_CONFLICT")
    return expected
