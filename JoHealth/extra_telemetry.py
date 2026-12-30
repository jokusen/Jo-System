# SPDX-License-Identifier: EUPL-1.2
"""Supplemental passive hardware telemetry for Linux hosts.

All readings are local and unprivileged. No SMART self-tests, fan controls,
network scans or device writes are performed.
"""
from __future__ import annotations
import math
import re
from pathlib import Path



def finite(value, digits=1):
    try:
        if type(value) in (int,float) and math.isfinite(value):
            return round(value,digits)
    except OverflowError:
        pass
    return None


def read_sys(path):
    # Only the kernel's network-interface carrier files are part of this adapter.
    if not isinstance(path,str) or not re.fullmatch(r"/sys/class/net/[A-Za-z0-9_.:-]+/carrier",path):
        return None
    if path.split("/")[-2] in (".",".."):
        return None
    try:
        with Path(path).open("r",encoding="utf-8") as file:
            value=file.read(8).strip()
        return value if value in ("0","1") else None
    except (OSError, UnicodeError):
        return None


def query(provider, method, *args, **kwargs):
    """Unavailable platform/counter source stays unavailable, not zero."""
    fn=getattr(provider,method,None)
    if fn is None:
        return None
    try:
        return fn(*args,**kwargs)
    except (OSError,NotImplementedError):
        return None
    except Exception as exc:
        error=getattr(provider,"Error",None)
        if isinstance(error,type) and isinstance(exc,error):
            return None
        raise


def cpu(psutil):
    frequency = query(psutil,"cpu_freq")
    stats = query(psutil,"cpu_stats")
    per_core = query(psutil,"cpu_percent",interval=0.1,percpu=True)
    pids=query(psutil,"pids")
    return {
        "per_core_pct": [finite(p) for p in (per_core or [])],
        "logical_cpus": query(psutil,"cpu_count",logical=True),
        "physical_cores": query(psutil,"cpu_count",logical=False),
        "frequency_mhz": finite(frequency.current) if frequency else None,
        "frequency_min_mhz": finite(frequency.min) if frequency else None,
        "frequency_max_mhz": finite(frequency.max) if frequency else None,
        "context_switches": getattr(stats,"ctx_switches",None),
        "interrupts": getattr(stats,"interrupts",None),
        "soft_interrupts": getattr(stats,"soft_interrupts",None),
        "process_count": len(pids) if pids is not None else None,
    }


def links(psutil, reader=None):
    if reader is None:
        reader=read_sys
    result = {}
    for name, item in (query(psutil,"net_if_stats") or {}).items():
        if (not isinstance(name,str) or name in ("lo",".","..")
                or not re.fullmatch(r"[A-Za-z0-9_.:-]+",name)):
            continue
        carrier=reader("/sys/class/net/" + name + "/carrier")
        result[name] = {
            "up": item.isup,
            "speed_mbps": item.speed if item.speed > 0 else None,
            "mtu": item.mtu,
            "duplex": "full" if item.duplex == psutil.NIC_DUPLEX_FULL else (
                "half" if item.duplex == psutil.NIC_DUPLEX_HALF else "unknown"),
            "carrier": carrier if carrier in ("0","1") else None,
        }
    return result


def swap_io(psutil):
    swap = query(psutil,"swap_memory")
    return {"used_bytes": getattr(swap,"used",None), "total_bytes": getattr(swap,"total",None),
            "sin_bytes": getattr(swap,"sin",None), "sout_bytes": getattr(swap,"sout",None)}


def volumes(psutil, mountpoints=("/",)):
    """Only explicitly selected mounted local filesystem types."""
    local_types={"ext2","ext3","ext4","xfs","btrfs","vfat","exfat","ntfs","ntfs3","fuseblk","f2fs","zfs"}
    selected=set(mountpoints)
    result = {}
    for item in (query(psutil,"disk_partitions",all=False) or []):
        mount = item.mountpoint
        if mount not in selected or item.fstype.lower() not in local_types:
            continue
        v=query(psutil,"disk_usage",mount)
        if v is None:
            continue
        result[mount] = {
            "total_bytes": v.total, "used_bytes": v.used,
            "free_bytes": v.free, "used_percent": finite(v.percent),
            "filesystem": item.fstype,
        }
    return result


def collect(psutil, *, mountpoints=("/",), reader=None):
    fans=query(psutil,"sensors_fans")
    return {
        "cpu": cpu(psutil),
        "network_links": links(psutil,reader),
        "swap_io": swap_io(psutil),
        "mounts": volumes(psutil,mountpoints),
        "fan_rpm_available": bool(fans) if fans is not None else None,
        "ac_power_meter": {"available": False, "reason": "external_meter_not_sampled"},
    }
