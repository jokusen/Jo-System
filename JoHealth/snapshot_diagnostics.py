"""Read-only comparison of copied JoHealth host snapshots.

The threshold and rate rules originate in JoHealth's existing save() routine.
No collector, subprocess, system service, database or hardware access.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from JoTasks.smart_record import MAX_SMART_AGE_SECONDS

MAX_SNAPSHOT_AGE = 180
MAX_COMPARISON_SECONDS = 600


def _number(value, low, high):
    return value if type(value) in (int,float) and low <= value <= high else None


def _counter(value):
    return value if type(value) is int and 0 <= value <= 2**64-1 else None


def _mapping(value):
    if not isinstance(value, dict) or len(value)>1024:
        return None
    if any(not isinstance(key,str) or not key or len(key)>256 for key in value):
        return None
    return value


def smart_cache_state(smart, *, snapshot_ts, as_of):
    """Distinguish cached measurements from the enclosing snapshot time."""
    reported = smart.get("SmartUpdated")
    if type(reported) is int and reported > snapshot_ts:
        return None, "invalid_time"
    if type(reported) is not int or not 0 < reported <= snapshot_ts <= as_of:
        return None, "unknown"
    if as_of-reported > MAX_SMART_AGE_SECONDS:
        return reported, "stale"
    return reported, "reported_cache"


def _pair_rates(current, previous, elapsed, fields, labels):
    rates = {}
    if current is None or previous is None or elapsed is None:
        return rates
    for key, value in current.items():
        old = previous.get(key)
        if not isinstance(value, dict) or not isinstance(old, dict):
            continue
        now_values = [_counter(value.get(field)) for field in fields]
        old_values = [_counter(old.get(field)) for field in fields]
        if any(x is None for x in now_values+old_values):
            continue
        # Both directions must remain monotone. One reset invalidates the pair.
        if any(a<b for a,b in zip(now_values,old_values)):
            continue
        rates[key] = {label:round((a-b)/elapsed)
                      for label,a,b in zip(labels,now_values,old_values)}
    return rates


def diagnose(current, previous=None, *, as_of, same_counter_sources=False):
    """Diagnose supplied reports; timestamps and device identity are caller evidence."""
    if not isinstance(current,dict) or (previous is not None and not isinstance(previous,dict)):
        raise ValueError("invalid snapshot")
    ts = _number(current.get("ts"),0,1e12)
    at = _number(as_of,0,1e12)
    if ts is None or at is None or ts>at or type(same_counter_sources) is not bool:
        raise ValueError("invalid report time or provenance flag")
    previous = previous if previous is not None else {}
    old_ts = _number(previous.get("ts"),0,1e12)
    chronological = old_ts is not None and old_ts<ts
    elapsed = ts-old_ts if chronological else None
    if (not same_counter_sources or elapsed is None
            or not 1<=elapsed<=MAX_COMPARISON_SECONDS):
        elapsed = None

    unavailable = set()
    findings = []
    def section(key):
        value = _mapping(current.get(key))
        if not value:
            unavailable.add(key)
            return {}
        return value

    def finding(level, code, source=None, value=None):
        findings.append(dict(level=level,code=code,source=source,value=value))

    disk, net = section("disk_io"), section("network")
    for key, items, fields in (("disk_io",disk,("read_bytes","write_bytes")),
                               ("network",net,("recv","sent"))):
        if any(not isinstance(item,dict) or
               any(_counter(item.get(field)) is None for field in fields)
               for item in items.values()):
            unavailable.add(key)
    rates = {
        "disk":_pair_rates(disk,_mapping(previous.get("disk_io")),elapsed,
                           ("read_bytes","write_bytes"),("read_bps","write_bps")),
        "network":_pair_rates(net,_mapping(previous.get("network")),elapsed,
                              ("recv","sent"),("rx_bps","tx_bps")),
    }
    for key, raw in section("sensors").items():
        if "temp" not in key or not key.endswith("_input"):
            continue
        value = _number(raw,-100,250)
        if value is None:
            unavailable.add("sensors")
        elif value>=80:
            finding("CRITICAL","temperature_critical",key,value)
        elif value>=70:
            finding("WARNING","temperature_warning",key,value)

    gpu = section("gpu")
    temp = _number(gpu.get("temp_c"),-100,250)
    if gpu.get("available") is not True or temp is None:
        unavailable.add("gpu")
    elif temp>=83:
        finding("CRITICAL","gpu_temp",value=temp)
    memory = _number(current.get("mem_pct"),0,100)
    if memory is None:
        unavailable.add("memory")
    elif memory>=94:
        finding("WARNING","memory",value=memory)

    kernel = section("kernel")
    for key in ("disk_io_error","sata_reset","pcie_aer"):
        count = _counter(kernel.get(key,0))
        if count is None:
            unavailable.add("kernel")
        elif count:
            finding("WARNING" if key=="pcie_aer" else "CRITICAL","kernel_"+key,value=count)

    old_smart = _mapping(previous.get("smart")) or {}
    for dev,d in section("smart").items():
        if not isinstance(d,dict) or not isinstance(d.get("smart"),dict):
            unavailable.add("smart")
            continue
        sm = d["smart"]
        stamp, quality = smart_cache_state(sm,snapshot_ts=ts,as_of=at)
        bad = _counter(sm.get("SmartNumBadSectors"))
        if quality != "reported_cache" or bad is None or type(sm.get("SmartFailing")) is not bool:
            unavailable.add("smart")
        # A future cache cannot be part of this snapshot. Older positive
        # reports may still warn, but cannot establish a fresh increase.
        if quality == "invalid_time":
            continue
        if bad:
            finding("WARNING","smart_bad",dev,bad)
        prior = old_smart.get(dev)
        serial = d.get("serial")
        # A device name can be reassigned. Compare only records explicitly
        # identifying the same disk and distinct, ordered cache observations.
        if (chronological and quality == "reported_cache"
                and isinstance(serial,str) and serial.strip()
                and isinstance(prior,dict) and prior.get("serial")==serial
                and isinstance(prior.get("smart"),dict)):
            previous_stamp, previous_quality = smart_cache_state(
                prior["smart"],snapshot_ts=old_ts,as_of=old_ts)
            prev = _counter(prior["smart"].get("SmartNumBadSectors"))
            if (previous_quality == "reported_cache" and previous_stamp < stamp
                    and bad is not None and prev is not None and bad>prev):
                finding("CRITICAL","smart_increase",dev,bad-prev)
        if sm.get("SmartFailing") is True:
            finding("CRITICAL","smart_failing",dev)

    for mount,data in section("storage").items():
        used = _number(data.get("used_pct"),0,100) if isinstance(data,dict) else None
        if used is None:
            unavailable.add("storage")
        elif used>=90:
            finding("WARNING","disk_full",mount,used)

    for name,status in section("services").items():
        if status=="active":
            continue
        if status in ("inactive","failed","activating","deactivating","reloading","maintenance"):
            finding("WARNING","service_nonactive",name)
        else:
            unavailable.add("services")
            finding("UNKNOWN","service_unavailable",name)

    return {"schema":"johealth.snapshot-diagnostics/v1","as_of":at,"snapshot_ts":ts,
            "snapshot_recent":at-ts<=MAX_SNAPSHOT_AGE,
            "system_health_verified":False,"control_enabled":False,
            "counter_comparison_seconds":elapsed,"rates":rates,
            "findings":findings,"unavailable_sections":sorted(unavailable)}


def _unique_pairs(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key]=value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    args=parser.parse_args()
    try:
        if not args.snapshot.is_file():
            raise ValueError("regular input required")
        with args.snapshot.open("rb") as stream:
            raw=stream.read(4*1024*1024+1)
        if len(raw)>4*1024*1024:
            raise ValueError("input too large")
        data=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if not isinstance(data,dict):
            raise ValueError("invalid input")
        report=diagnose(data.get("current"),data.get("previous"),as_of=data.get("as_of"),
                        same_counter_sources=data.get("same_counter_sources",False))
        print(json.dumps(report,ensure_ascii=False,allow_nan=False))
    except (OSError,ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
        print("Invalid or unavailable JoHealth snapshot.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
