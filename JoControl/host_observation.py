"""Read-only resource observations from supplied measurements, never an authorization."""
import argparse
import json
import math
from pathlib import Path
import re

SCHEMA = "jocontrol-host-observation-v1"
MAX_BYTES = 65536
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
    if free > total or total > 2**53-1:
        raise ValueError("SWAP")
    return (total-free)*100.0/total if total else None


def observation(*, ram, free, memory, io, swap, archive):
    for value in (ram, free):
        if value is not None and (type(value) is not int or not 0 <= value <= 2**53-1):
            raise ValueError("OBSERVATION_INT")
    for value in (memory, io, swap):
        if value is not None and (type(value) not in (int,float) or not 0 <= value <= 100
                                  or not math.isfinite(value)):
            raise ValueError("OBSERVATION_NUMBER")
    if type(archive) is not str or archive not in (
        "unknown", "archive_running", "archive_jobs_done", "archive_work_pending"
    ):
        raise ValueError("OBSERVATION_ARCHIVE")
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


def validate(value):
    """Allowlist, reject malformed or contradictory observation at UI boundary."""
    keys = {"schema","mode","ram_mib","free_mib","memory_psi","io_psi",
            "swap_used_pct","archive","advice","reasons"}
    if type(value) is not dict or set(value)!=keys or value["schema"]!=SCHEMA or value["mode"]!="observation_only":
        raise ValueError("OBSERVATION_SCHEMA")
    expected=observation(ram=value["ram_mib"],free=value["free_mib"],
                         memory=value["memory_psi"],io=value["io_psi"],
                         swap=value["swap_used_pct"],archive=value["archive"])
    if value!=expected:
        raise ValueError("OBSERVATION_CONFLICT")
    return expected


def main(argv=None):
    parser=argparse.ArgumentParser(description="Evaluate supplied resource observations")
    parser.add_argument("snapshot",type=Path,help="trusted local JSON measurements")
    args=parser.parse_args(argv)
    rc=0
    try:
        if not args.snapshot.is_file():
            raise ValueError("OBSERVATION_INPUT")
        with args.snapshot.open("rb") as stream:
            raw=stream.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:
            raise ValueError("OBSERVATION_INPUT")
        value=json.loads(raw)
        if type(value) is not dict or set(value)!={"ram","free","memory","io","swap","archive"}:
            raise ValueError("OBSERVATION_INPUT")
        out=observation(**value)
    except (OSError,ValueError,UnicodeError,RecursionError):
        out=observation(ram=None,free=None,memory=None,io=None,swap=None,archive="unknown")
        rc=2
    print(json.dumps(out,sort_keys=True))
    return rc


if __name__=="__main__":
    raise SystemExit(main())
