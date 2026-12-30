# SPDX-License-Identifier: EUPL-1.2
"""Read-only local host telemetry from the existing JoHealth sampler.

No daemon, database, retention, SMART refresh, device changes or network calls.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import time
from JoHealth import extra_telemetry

SENSOR_QUERY=("sensors","-j")
GPU_QUERY=("nvidia-smi","--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,fan.speed,pstate,clocks.gr,clocks.mem,utilization.memory,pcie.link.gen.current,pcie.link.width.current","--format=csv,noheader,nounits")


def cmd(args,timeout=5):
    """Only the fixed original read-only sensor commands."""
    if tuple(args) not in (SENSOR_QUERY,GPU_QUERY):
        return None
    try:
        p=subprocess.run(args,capture_output=True,text=True,timeout=min(timeout,5))
        return p.stdout.strip() if p.returncode==0 and len(p.stdout)<=1024*1024 else None
    except (OSError,subprocess.TimeoutExpired,UnicodeError):
        return None


def sensors(command=cmd):
    try:
        raw=command(list(SENSOR_QUERY),5)
        js=json.loads(raw or "{}")
    except (ValueError,TypeError,RecursionError):
        return {}
    if not isinstance(js,dict):
        return {}
    d={}
    for chip,items in js.items():
        if not isinstance(items,dict):
            continue
        for label,group in items.items():
            if isinstance(group,dict):
                for k,v in group.items():
                    value=extra_telemetry.finite(v,2)
                    if k.endswith("_input") and value is not None:
                        d[chip+"/"+label+"/"+k]=value
    return d


def gpu(command=cmd):
    raw=command(list(GPU_QUERY),5)
    if not raw:
        return {"available":False}
    try:
        rows=list(csv.reader(raw.splitlines(),strict=True))
    except (csv.Error,AttributeError):
        return {"available":False}
    if len(rows)!=1 or len(rows[0])!=13:
        return {"available":False}
    fields=[x.strip() for x in rows[0]]
    if not fields[0]:
        return {"available":False}
    d={"name":fields[0],"available":True}
    for name,value in zip(["temp_c","usage_pct","vram_used_mib","vram_total_mib","power_w","fan_pct",
                           "performance_state","graphics_clock_mhz","memory_clock_mhz","vram_util_pct",
                           "pcie_gen","pcie_width"], fields[1:]):
        if name=="performance_state":
            d[name]=value if re.fullmatch(r"P[0-9]+",value) else None
        else:
            try:
                d[name]=extra_telemetry.finite(float(value),3)
            except ValueError:
                d[name]=None
    return d


def disk_io(psutil):
 o=extra_telemetry.query(psutil,"disk_io_counters",perdisk=True) or {}
 return {k:{"read_bytes":v.read_bytes,"write_bytes":v.write_bytes,"read_count":v.read_count,"write_count":v.write_count}
         for k,v in o.items() if re.fullmatch(r"sd[a-z]+|nvme[0-9]+n[0-9]+",k)}

def sample(psutil, *, mountpoints=("/",), command=cmd, now=None):
    """One local sample, no writes. Choose the trusted psutil provider explicitly."""
    m=extra_telemetry.query(psutil,"virtual_memory")
    n=extra_telemetry.query(psutil,"net_io_counters",pernic=True) or {}
    swap=extra_telemetry.query(psutil,"swap_memory")
    boot=extra_telemetry.query(psutil,"boot_time")
    try:
        load=list(os.getloadavg())
    except (AttributeError,OSError):
        load=None
    t=time.time() if now is None else now
    extra=extra_telemetry.collect(psutil,mountpoints=mountpoints)
    storage={k:{"total":v["total_bytes"],"free":v["free_bytes"],"used_pct":v["used_percent"]}
             for k,v in extra["mounts"].items()}
    return {"ts":int(t),"cpu_pct":extra_telemetry.finite(extra_telemetry.query(psutil,"cpu_percent",interval=0.1)),
            "load":load,"uptime_sec":round(t-boot) if boot is not None and boot<=t else None,
            "mem_pct":getattr(m,"percent",None),"mem_used_bytes":getattr(m,"used",None),
            "swap_pct":getattr(swap,"percent",None),
            "extra":extra,"storage":storage,
            "sensors":sensors(command),"gpu":gpu(command),"disk_io":disk_io(psutil),
            "network":{k:{"sent":v.bytes_sent,"recv":v.bytes_recv,"errin":v.errin,"errout":v.errout,
                         "dropin":v.dropin,"dropout":v.dropout,"packets_sent":v.packets_sent,
                         "packets_recv":v.packets_recv} for k,v in n.items() if isinstance(k,str) and k not in ("lo",".","..") and re.fullmatch(r"[A-Za-z0-9_.:-]+",k)},
            "services":{}}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local",action="store_true",required=True,
                        help="read one local snapshot; output remains private")
    parser.add_argument("--mount",action="append",default=None,
                        help="explicit local filesystem mountpoint (default /)")
    args=parser.parse_args(argv)
    try:
        import psutil
        result=sample(psutil,mountpoints=tuple(args.mount or ["/"]))
        print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    except (ImportError,OSError,ValueError):
        parser.exit(2,"Local telemetry unavailable (psutil or host source).\n")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
