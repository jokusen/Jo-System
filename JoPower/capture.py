"""Existing JoPower recording workflow for an explicit local Shelly and HEMS capture.

Uses the read-only local meter reader and the existing telemetry recorder.
One new private directory per bounded capture; no device discovery,
switching, cloud requests, services, automatic retries or active log changes.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import time

from .shelly_local import read_meter, _address
from .telemetry_record import PowerSourceDescriptor, PowerTelemetryRecord, PowerTelemetryRecorder
from .telemetry_summary import _unique_pairs, _invalid_constant, _capture_power_number
from .thermondo_local import ThermondoSmartLocalSource, validate_source, _validate_key, _KEY_ENV


def _fingerprint(value):
    encoded=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
    return "sha256:"+hashlib.sha256(encoded.encode()).hexdigest()


def _software_fingerprint():
    # Fingerprint actual local source bytes, not an assumed clean Git revision.
    # This is reproducible provenance metadata, not runtime attestation.
    directory=Path(__file__).parent
    names=("capture.py","shelly_local.py","shelly_snapshot.py",
           "telemetry_record.py","telemetry_summary.py","thermondo_local.py","thermondo_snapshot.py")
    return _fingerprint({name:hashlib.sha256((directory/name).read_bytes()).hexdigest()
                         for name in names})


def _now():
    return datetime.now(timezone.utc).isoformat()


def _read_config(path):
    path=Path(path)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("regular private config required")
    with path.open("rb") as stream:
        raw=stream.read(1024*1024+1)
    if len(raw)>1024*1024:
        raise ValueError("config too large")
    config=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
    if (type(config) is not dict or set(config)-{"format_version","sources","interval_s"}
            or type(config.get("format_version")) is not int or config["format_version"]!=1):
        raise ValueError("invalid version-1 capture config")
    sources=config.get("sources")
    interval=config.get("interval_s",5)
    if (type(sources) is not list or not 1<=len(sources)<=64
            or type(interval) not in (int,float) or not math.isfinite(interval)
            or not 1<=interval<=3600):
        raise ValueError("invalid sources or interval")
    parsed=[]
    ids=set()
    components=set()
    endpoints=set()
    for item in sources:
        if type(item) is not dict or set(item)-{
            "source_id","domain","backend","device_id","channel_id","base_url",
            "enabled","reason","timeout_s","switch_id","em_id","read_only"
        }:
            raise ValueError("invalid source fields")
        required=("source_id","domain","backend","device_id","channel_id")
        if any(type(item.get(k)) is not str or not item[k].strip()
               or len(item[k])>256 or any(ord(c)<32 or ord(c)==127 for c in item[k])
               for k in required):
            raise ValueError("invalid source descriptor")
        if item.get("read_only",True) is not True or type(item.get("enabled",True)) is not bool:
            raise ValueError("explicit read-only source and boolean enabled required")
        if "reason" in item and (type(item["reason"]) is not str or len(item["reason"])>1024):
            raise ValueError("invalid disabled reason")
        desc=PowerSourceDescriptor(*(item[k] for k in required),True)
        prefix={"shelly_switch":"switch","shelly_em":"em"}.get(desc.backend)
        match=re.fullmatch(r"(switch|em):(0|[1-9][0-9]{0,2})",desc.channel_id)
        if desc.backend=="thermondo_local":
            validate_source(desc)
            if "switch_id" in item or "em_id" in item:
                raise ValueError("unexpected Shelly component for HEMS")
        else:
            if prefix is None or match is None or match[1]!=prefix or int(match[2])>255:
                raise ValueError("unsupported Shelly component")
            component=int(match[2])
            for key in ("switch_id","em_id"):
                if key in item and (key!=prefix+"_id" or type(item[key]) is not int or item[key]!=component):
                    raise ValueError("inconsistent component ID")
        url=item.get("base_url")
        if type(url) is not str or not re.fullmatch(r"http://[0-9.]+(?::[0-9]{1,5})?/?",url):
            raise ValueError("explicit local HTTP origin required")
        host,port=_address(url.removeprefix("http://").rstrip("/"))
        timeout=item.get("timeout_s",2)
        if type(timeout) not in (int,float) or not 0<timeout<=10:
            raise ValueError("invalid socket timeout")
        if desc.source_id.casefold() in ids:
            raise ValueError("duplicate source ID")
        ids.add(desc.source_id.casefold())
        enabled=item.get("enabled",True)
        physical=(desc.device_id.casefold(),desc.channel_id)
        endpoint=(host,port,desc.channel_id)
        if enabled and (physical in components or endpoint in endpoints):
            raise ValueError("duplicate active meter component")
        if enabled:
            components.add(physical)
            endpoints.add(endpoint)
        parsed.append((desc,f"{host}:{port}",timeout,enabled))
    if not any(x[3] for x in parsed):
        raise ValueError("no enabled sources")
    return config,parsed,interval


def _write_new(path,value):
    raw=(json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,indent=2)+"\n").encode()
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_BINARY",0),0o600)
    with os.fdopen(fd,"wb") as stream:
        if stream.write(raw)!=len(raw):
            raise OSError("incomplete metadata write")
        stream.flush()
        os.fsync(stream.fileno())


def _error_record(desc,exc):
    return PowerTelemetryRecord(source=desc,observed_at_utc=_now(),monotonic_s=time.monotonic(),
        metrics={},online=False,quality="unavailable",extra={"error_type":type(exc).__name__})


def capture(config_path,destination,*,samples=1,thermondo_key_source=None,thermondo_api_key=None):
    if type(samples) is not int or not 1<=samples<=1000:
        raise ValueError("invalid finite sample count")
    config,sources,interval=_read_config(config_path)
    # Explicit, single-source capability; do not read ambient credentials or
    # serialize the key, even into provenance metadata.
    if (thermondo_key_source is None)!=(thermondo_api_key is None):
        raise ValueError("HEMS key and matching source ID required together")
    if thermondo_key_source is not None:
        _validate_key(thermondo_api_key)
        if not any(d.source_id==thermondo_key_source and d.backend=="thermondo_local" and enabled
                   for d,_,_,enabled in sources):
            raise ValueError("HEMS API key source must be enabled and match exactly")
    config_fp,software_fp=_fingerprint(config),_software_fingerprint()
    # Construct every enabled HEMS source before any output or network I/O.
    hems={d.source_id:ThermondoSmartLocalSource("http://"+address,source=d,
          timeout_s=timeout,api_key=thermondo_api_key if d.source_id==thermondo_key_source else None)
          for d,address,timeout,enabled in sources if enabled and d.backend=="thermondo_local"}
    # Caller chooses a trusted parent; never follow a stored output path or use
    # a device ID as a filename. Exclusive directory creation precedes network I/O.
    destination=Path(destination)
    destination.mkdir(mode=0o700,parents=False,exist_ok=False)
    manifest_sources=[]
    for i,(desc,address,timeout,enabled) in enumerate(sources,1):
        manifest_sources.append({**desc.to_dict(),"enabled":enabled,
            "record_file":f"source-{i:04d}.jsonl" if enabled else None})
    manifest=dict(schema="jolight.power-source-manifest/v1",updated_at=_now(),
        config_fingerprint=config_fp,software_fingerprint=software_fp,
        planned_samples_per_source=samples,interval_s=interval,sources=manifest_sources)
    _write_new(destination/"source-manifest.json",manifest)
    written=online=unavailable=power_samples=0
    quality_counts={}
    with ExitStack() as stack:
        recorders=[stack.enter_context(PowerTelemetryRecorder(destination/item["record_file"]))
                   if item["enabled"] else None for item in manifest_sources]
        for cycle in range(samples):
            if cycle:
                time.sleep(interval)
            for (desc,address,timeout,enabled),recorder in zip(sources,recorders):
                if not enabled:
                    continue
                try:
                    record=(hems[desc.source_id].read() if desc.backend=="thermondo_local"
                            else read_meter(address,desc,timeout_s=timeout))
                except (OSError,ValueError,TypeError,OverflowError,RecursionError) as exc:
                    record=_error_record(desc,exc)
                # A recorder failure is not a meter failure. Stop without
                # writing a second record, retrying or claiming completion.
                record=replace(record,software_fingerprint=software_fp,config_fingerprint=config_fp)
                recorder.append(record)
                written+=1
                online+=int(record.online)
                unavailable+=int(not record.online)
                if _capture_power_number(desc.backend,record.to_dict()) is not None:
                    power_samples+=1
                quality_counts[record.quality]=quality_counts.get(record.quality,0)+1
    result=dict(schema="jolight.power-capture-result/v1",capture_complete=True,
        samples_written=written,online_samples=online,unavailable_samples=unavailable,
        power_samples=power_samples,all_power_samples_valid=power_samples==written,
        quality_counts=quality_counts,config_fingerprint=config_fp,software_fingerprint=software_fp,
        enabled_sources=sum(x[3] for x in sources),control_enabled=False,
        physical_sample_time_verified=False,device_authenticated=False)
    _write_new(destination/"capture-result.json",result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",required=True,type=Path)
    parser.add_argument("--destination",required=True,type=Path,help="New private capture directory")
    parser.add_argument("--samples",type=int,default=1,help="Explicit finite number of reading cycles")
    parser.add_argument("--thermondo-key-source",help=f"Exact enabled HEMS source ID for explicit {_KEY_ENV}")
    args=parser.parse_args()
    try:
        key=os.environ.get(_KEY_ENV) if args.thermondo_key_source is not None else None
        result=capture(args.config,args.destination,samples=args.samples,
                       thermondo_key_source=args.thermondo_key_source,thermondo_api_key=key)
        print(json.dumps(result,allow_nan=False))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        parser.exit(2,"Capture failed or incomplete; check private config and destination. No retry.\n")
    return 0 if result["all_power_samples_valid"] else 1


if __name__=="__main__":
    raise SystemExit(main())
