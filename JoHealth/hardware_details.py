# SPDX-License-Identifier: EUPL-1.2
"""Original hardware-detail projection from the one selected historical snapshot.

Only named numeric fields and bounded display labels; no collector, raw
payloads, serials, addresses, device calls, or recomputation of stored rates.
"""
from __future__ import annotations

import re
from .snapshot_diagnostics import _number

SAFE_INTEGER=2**53-1
MAX_GROUP=256
MAX_CORES=1024
FILESYSTEMS={"ext2","ext3","ext4","xfs","btrfs","vfat","exfat","ntfs","ntfs3","fuseblk","f2fs","zfs"}


def _group(value,limit=MAX_GROUP):
    if not isinstance(value,dict):return {}
    if len(value)>limit:raise ValueError("hardware detail limit")
    if any(not isinstance(k,str) or not k or len(k)>256 for k in value):return {}
    return value


def _flag(value):
    return value if type(value) is bool else None


def _count(value):
    return value if type(value) is int and 0<=value<=SAFE_INTEGER else None


def _positive(value,high=1e15):
    return _number(value,0,high)


def _device_label(key,index,kind):
    # Only conventional interface/disk names; custom paths or address-derived
    # interface identifiers are never exported in these new detail fields.
    pattern=(r"(?:eth|wlan|eno|ens|enp|wlp)[0-9][0-9a-z]{0,20}" if kind=="Schnittstelle"
             else r"(?:sd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)")
    return key if re.fullmatch(pattern,key) else f"{kind} {index+1}"


def project(snapshot, *, snapshot_ts):
    if (not isinstance(snapshot,dict) or type(snapshot_ts) is not int or snapshot_ts<0
            or type(snapshot.get("ts")) is not int or snapshot["ts"]!=snapshot_ts):
        return None
    extra=_group(snapshot.get("extra"))
    raw_cpu=_group(extra.get("cpu"));raw_gpu=_group(snapshot.get("gpu"))
    raw_sensors=_group(snapshot.get("sensors"))
    links=_group(extra.get("network_links"))
    network=_group(snapshot.get("network"))
    rates=_group(snapshot.get("rates"))
    net_rates=_group(rates.get("network"));disks=_group(rates.get("disk"))
    mounts=_group(extra.get("mounts"))
    if not any((raw_cpu,raw_gpu,raw_sensors,links,disks,mounts,
                "fan_rpm_available" in extra,"ac_power_meter" in extra)):
        return None
    per_core=raw_cpu.get("per_core_pct")
    if isinstance(per_core,list) and len(per_core)>MAX_CORES:raise ValueError("hardware detail limit")
    cpu={"frequency_mhz":_positive(raw_cpu.get("frequency_mhz"),1e7),
         "logical_cpus":_count(raw_cpu.get("logical_cpus")),
         "physical_cores":_count(raw_cpu.get("physical_cores")),
         "per_core_pct":[_number(v,0,100) for v in per_core] if isinstance(per_core,list) else None,
         "process_count":_count(raw_cpu.get("process_count")),
         "context_switches":_count(raw_cpu.get("context_switches"))}
    available=_flag(raw_gpu.get("available"))
    g=raw_gpu if available is True else {}
    name=g.get("name");state=g.get("performance_state")
    gpu={"available":available,"name":name if isinstance(name,str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ().+_-]{0,79}",name) else None,
         "performance_state":state if isinstance(state,str) and re.fullmatch(r"P[0-9]{1,2}",state) else None,
         "power_w":_positive(g.get("power_w"),1e6),"fan_pct":_number(g.get("fan_pct"),0,100),
         "vram_used_mib":_positive(g.get("vram_used_mib"),1e9),"vram_total_mib":_positive(g.get("vram_total_mib"),1e9),
         "graphics_clock_mhz":_positive(g.get("graphics_clock_mhz"),1e7),
         "memory_clock_mhz":_positive(g.get("memory_clock_mhz"),1e7)}
    if (gpu["vram_used_mib"] is not None and gpu["vram_total_mib"] is not None
            and gpu["vram_used_mib"]>gpu["vram_total_mib"]):
        gpu["vram_used_mib"]=gpu["vram_total_mib"]=None
    sensors=[]
    for i,(key,value) in enumerate(sorted(raw_sensors.items())):
        match=re.fullmatch(r"(temp|fan|in)[0-9]+_input",key.rsplit("/",1)[-1])
        if not match:continue
        kind=match.group(1)
        unit,lo,hi={"temp":("°C",-100,250),"fan":("U/min",0,200000),"in":("V",0,1000)}[kind]
        part=key.split("/")[-2] if "/" in key else ""
        label=f"Sensor {i+1} · "+part if re.fullmatch(r"(?:CPU|GPU|Fan|Voltage|Core [0-9]+|Package id [0-9]+|temp[0-9]+|fan[0-9]+|in[0-9]+)",part) else f"Sensor {i+1}"
        sensors.append({"label":label,"unit":unit,"value":_number(value,lo,hi)})
    interfaces=[]
    for i,(key,value) in enumerate(sorted(links.items())):
        info=_group(value);c=_group(network.get(key));r=_group(net_rates.get(key))
        interfaces.append({"label":_device_label(key,i,"Schnittstelle"),"up":_flag(info.get("up")),
            "speed_mbps":_number(info.get("speed_mbps"),1,1e9),
            "rx_bps":_positive(r.get("rx_bps")),"tx_bps":_positive(r.get("tx_bps")),
            "errin":_count(c.get("errin")),"errout":_count(c.get("errout"))})
    disk_rows=[]
    for i,(key,value) in enumerate(sorted(disks.items())):
        r=_group(value)
        disk_rows.append({"label":_device_label(key,i,"Datenträger"),
                          "read_bps":_positive(r.get("read_bps")),"write_bps":_positive(r.get("write_bps"))})
    volumes=[]
    for i,(key,value) in enumerate(sorted(mounts.items())):
        r=_group(value);fs=r.get("filesystem")
        volumes.append({"label":"Systemdateisystem /" if key=="/" else f"Volume {i+1}",
            "used_percent":_number(r.get("used_percent"),0,100),"free_bytes":_count(r.get("free_bytes")),
            "filesystem":fs if isinstance(fs,str) and fs in FILESYSTEMS else None})
    return {"observed_ts":snapshot_ts,"cpu":cpu,"gpu":gpu,"sensors":sensors,"network":interfaces,
            "disks":disk_rows,"volumes":volumes,"fan_rpm_available":_flag(extra.get("fan_rpm_available")),
            "ac_power_meter_available":_flag(_group(extra.get("ac_power_meter")).get("available"))}
