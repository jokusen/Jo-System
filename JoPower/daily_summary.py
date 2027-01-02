"""Existing JoPower UTC daily source-separated summary.

Read the original domain/source/date tree, or a single explicit private
capture directory. No network, acquisition, device changes or source writes.
Hashes and matched receipts are not proof of device authenticity or full
daily measurement coverage. Reports stay local/private. The legacy PV_GENERATION
journal uses a distinct sampled-AC schema without JoPower fingerprints. Its
structural validity does not establish source identity, fingerprints or coverage.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import stat

from .telemetry_record import PowerDomain, PowerSourceDescriptor
from .telemetry_summary import (_read_telemetry_file, _summarize_rows,
                               _unique_pairs, _invalid_constant, _capture_power_number)
from .thermondo_local import validate_source
from JoEnergy.pv_journal import _stamp as _pv_stamp, JournalDenied
from JoEnergy.pv_tick import PERIOD_SECONDS

_SHA=re.compile(r"sha256:[0-9a-f]{64}\Z")
_SOFTWARE=re.compile(r"(?:sha256:[0-9a-f]{64}|git:(?:[0-9a-f]{40}|[0-9a-f]{64}))\Z")
_FIELDS={"source_id","domain","backend","device_id","channel_id","read_only"}


def _day(wanted):
    if type(wanted) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",wanted):
        raise ValueError("date must be UTC YYYY-MM-DD")
    return date.fromisoformat(wanted)


def _root(path):
    path=Path(path)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise ValueError("regular private directory required")
    return path


def _fingerprint_ok(value,pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _provenance(rows):
    missing=sum(not (_fingerprint_ok(r["software_fingerprint"],_SOFTWARE)
                     and _fingerprint_ok(r["config_fingerprint"],_SHA)) for r in rows)
    # Counts and distinct pairs, not a reconstruction of omitted provenance.
    pairs={(r["software_fingerprint"],r["config_fingerprint"]) for r in rows
           if _fingerprint_ok(r["software_fingerprint"],_SOFTWARE)
           and _fingerprint_ok(r["config_fingerprint"],_SHA)}
    return dict(missing_or_invalid_rows=missing,distinct_fingerprint_pairs=len(pairs),
                all_fingerprints_present=bool(rows) and missing==0)


def _result(day,layout,sources):
    relevant=[x for x in sources if x["status"]!="disabled"]
    valid=bool(relevant) and all(x["status"] in ("summarized","no_samples_for_date","pv_sampled")
                                 for x in relevant)
    selected=[x for x in relevant if x["status"]=="summarized"]
    pv=[x for x in relevant if x["status"]=="pv_sampled"]
    fingerprints_ok=all(x["provenance"]["all_fingerprints_present"] for x in selected)
    return dict(schema="jolight.power-daily-summary/v1",date_utc=day.isoformat(),
                layout=layout,sources=sources,all_discovered_files_valid=valid,
                day_has_samples=bool(selected or pv),
                all_selected_fingerprints_present=bool(selected) and not pv and fingerprints_ok,
                all_telemetry_fingerprints_present=bool(selected) and fingerprints_ok,
                telemetry_fingerprint_requirements_met=fingerprints_ok,
                daily_coverage_verified=False,control_enabled=False)


def _summary_entry(source,rows,day):
    selected=[r for r in rows if r["stamp"].date()==day]
    return dict(domain=source["domain"],source_id=source["source_id"],
                status="summarized" if selected else "no_samples_for_date",
                file_samples=len(rows),provenance=_provenance(selected),
                summary=_summarize_rows(source,selected) if selected else None)


def _bounded_directories(path):
    result=[]
    with os.scandir(path) as entries:
        for i,item in enumerate(entries,1):
            if i>4096:
                raise ValueError("too many directory entries")
            if item.is_dir(follow_symlinks=False) or item.is_symlink():
                result.append(Path(item.path))
    return sorted(result)


def _pv_journal_entry(path, day, folder):
    """Read the exact existing inverter journal, not a JoPower meter record."""
    def identity(info):
        return (info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    before=path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("regular PV input required")
    first=previous=previous_power=None
    max_record_gap=max_power_gap=None
    hour_records=[0]*24
    hour_power=[0]*24
    zero_samples=0
    count=0
    values=[]
    total=0
    with path.open("rb") as stream:
        if identity(os.fstat(stream.fileno()))!=identity(before):
            raise ValueError("PV input changed before read")
        for line_no in range(1,100001):
            raw=stream.readline(1025)
            if not raw:
                break
            total+=len(raw)
            if total>16*1024*1024 or len(raw)>1024:
                raise ValueError("PV input limit exceeded")
            if not raw.strip():
                continue
            row=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
            stamp=_pv_stamp(row)
            if stamp.date()!=day or (previous is not None and stamp<=previous):
                raise ValueError("PV date or ordering mismatch")
            first=first or stamp
            if previous is not None:
                gap=(stamp-previous).total_seconds()
                max_record_gap=gap if max_record_gap is None else max(max_record_gap,gap)
            previous=stamp
            count+=1
            hour_records[stamp.hour]+=1
            if row["online"] is True:
                values.append(row["ac_power_w"])
                hour_power[stamp.hour]+=1
                zero_samples+=row["ac_power_w"]==0
                if previous_power is not None:
                    gap=(stamp-previous_power).total_seconds()
                    max_power_gap=gap if max_power_gap is None else max(max_power_gap,gap)
                previous_power=stamp
        else:
            if stream.read(1):
                raise ValueError("PV row limit exceeded")
        if (identity(os.fstat(stream.fileno()))!=identity(before)
                or identity(path.lstat())!=identity(before)):
            raise ValueError("PV input changed during read")
    if not count:
        raise ValueError("PV file contains no samples")
    day_start=datetime.combine(day,datetime.min.time(),tzinfo=timezone.utc)
    continuity=dict(sample_period_seconds=PERIOD_SECONDS,
                    max_record_gap_seconds=max_record_gap,
                    max_power_sample_gap_seconds=max_power_gap,
                    utc_hour_record_counts=hour_records,
                    utc_hour_power_counts=hour_power,
                    zero_power_samples=zero_samples,
                    before_first_record_seconds=(first-day_start).total_seconds(),
                    after_last_record_seconds=(day_start+timedelta(days=1)-previous).total_seconds())
    return dict(domain="PV_GENERATION",source_id=folder,status="pv_sampled",
                file_samples=count,source_identity_verified=False,
                summary=dict(schema="joenergy.pv-sampled-summary/v1",
                    samples=count,power_samples=len(values),missing_samples=count-len(values),
                    first_observed_at_utc=first.isoformat(),last_observed_at_utc=previous.isoformat(),
                    ac_power_w=dict(min=min(values),mean=math.fsum(values)/len(values),
                                    max=max(values)) if values else None,
                    observed_continuity=continuity,
                    provenance_verified=False,daily_coverage_verified=False,control_enabled=False))


def summarize_telemetry_tree(root,date):
    """The existing domain/source/YYYY-MM-DD.jsonl layout, grouped by source."""
    wanted=_day(date)
    root=_root(root)
    sources=[]
    seen=set()
    for domain in sorted({d.value for d in PowerDomain}|{"PV_GENERATION"}):
        dom=root/domain
        try:
            if not stat.S_ISDIR(dom.lstat().st_mode):
                raise ValueError("nonregular domain")
        except FileNotFoundError:
            continue
        except (ValueError,OSError):
            sources.append(dict(domain=domain,source_id=None,status="invalid",summary=None))
            continue
        for directory in _bounded_directories(dom):
            default=dict(domain=domain,source_id=directory.name,summary=None)
            found=False
            try:
                if not stat.S_ISDIR(directory.lstat().st_mode):
                    raise ValueError("nonregular source directory")
                path=directory/(date+".jsonl")
                info=path.lstat()
                found=True
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("nonregular telemetry")
                identity=(info.st_dev,info.st_ino)
                if info.st_ino and identity in seen:
                    raise ValueError("duplicate telemetry file")
                seen.add(identity)
                if domain=="PV_GENERATION":
                    sources.append(_pv_journal_entry(path,wanted,directory.name))
                else:
                    source,rows=_read_telemetry_file(path)
                    if (source["domain"]!=domain or source["source_id"]!=directory.name
                            or any(r["stamp"].date()!=wanted for r in rows)):
                        raise ValueError("record does not match daily source layout")
                    sources.append(_summary_entry(source,rows,wanted))
            except FileNotFoundError:
                # The original tree has one file per observed day; absence is
                # not proof of zero power or of an expected scheduled source.
                if found:
                    sources.append(dict(default,status="invalid"))
                continue
            except (OSError,ValueError,TypeError,OverflowError,RecursionError,JournalDenied):
                sources.append(dict(default,status="invalid"))
            if len(sources)>4096:
                raise ValueError("too many daily sources")
    return _result(wanted,"legacy",sources)


def _read_document(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("regular metadata file required")
    with path.open("rb") as f:
        raw=f.read(1024*1024+1)
    if len(raw)>1024*1024:
        raise ValueError("metadata too large")
    doc=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
    if type(doc) is not dict:
        raise ValueError("metadata object required")
    return doc


def _capture_manifest(root):
    m=_read_document(root/"source-manifest.json")
    count=m.get("planned_samples_per_source")
    sources=m.get("sources")
    if (m.get("schema")!="jolight.power-source-manifest/v1"
            or type(count) is not int or not 1<=count<=1000
            or type(sources) is not list or not 1<=len(sources)<=64
            or not _fingerprint_ok(m.get("config_fingerprint"),_SHA)
            or not _fingerprint_ok(m.get("software_fingerprint"),_SHA)):
        raise ValueError("invalid capture manifest")
    ids=set(); components=set()
    for i,item in enumerate(sources,1):
        if type(item) is not dict or set(item)!=_FIELDS|{"enabled","record_file"}:
            raise ValueError("invalid capture source")
        source={k:item[k] for k in _FIELDS}
        desc=PowerSourceDescriptor(**source)
        enabled=item["enabled"]
        if (desc.read_only is not True or type(enabled) is not bool
                or item["record_file"]!=(f"source-{i:04d}.jsonl" if enabled else None)
                or desc.source_id.casefold() in ids):
            raise ValueError("invalid capture source binding")
        prefix={"shelly_switch":"switch","shelly_em":"em"}.get(desc.backend)
        match=re.fullmatch(r"(switch|em):(0|[1-9][0-9]{0,2})",desc.channel_id)
        if desc.backend=="thermondo_local":
            validate_source(desc)
        elif prefix is None or match is None or match[1]!=prefix or int(match[2])>255:
            raise ValueError("invalid capture component")
        ids.add(desc.source_id.casefold())
        physical=(desc.device_id.casefold(),desc.channel_id)
        if enabled and physical in components:
            raise ValueError("duplicate capture component")
        if enabled:components.add(physical)
    if not components:
        raise ValueError("capture has no enabled sources")
    return m


def summarize_capture(root,date):
    """Read one capture and reconcile its recorded completion metadata."""
    day=_day(date)
    root=_root(root)
    m=_capture_manifest(root)
    sources=[]
    written=online=power=enabled=0
    qualities=Counter()
    complete=True
    identities=set()
    for i,item in enumerate(m["sources"],1):
        source={k:item[k] for k in _FIELDS}
        default=dict(domain=source["domain"],source_id=source["source_id"],summary=None)
        path=root/f"source-{i:04d}.jsonl"
        if not item["enabled"]:
            sources.append(dict(default,status="disabled"))
            if path.exists() or path.is_symlink():
                complete=False
            continue
        enabled+=1
        try:
            info=path.lstat()
            key=(info.st_dev,info.st_ino)
            if info.st_ino and key in identities:
                raise ValueError("duplicate capture file")
            identities.add(key)
            actual,rows=_read_telemetry_file(path)
            if actual!=source or any(r["software_fingerprint"]!=m["software_fingerprint"]
                    or r["config_fingerprint"]!=m["config_fingerprint"] for r in rows):
                raise ValueError("capture provenance mismatch")
            if len(rows)!=m["planned_samples_per_source"]:
                complete=False
            written+=len(rows)
            online+=sum(r["online"] is True for r in rows)
            power+=sum(_capture_power_number(source["backend"],r) is not None for r in rows)
            qualities.update(r["quality"] for r in rows)
            sources.append(_summary_entry(source,rows,day))
        except FileNotFoundError:
            complete=False
            sources.append(dict(default,status="missing"))
        except (OSError,ValueError,TypeError,OverflowError,RecursionError):
            complete=False
            sources.append(dict(default,status="invalid"))
    try:
        receipt=_read_document(root/"capture-result.json")
        expected=dict(samples_written=written,online_samples=online,unavailable_samples=written-online,
                      power_samples=power,enabled_sources=enabled)
        complete=(complete and receipt.get("schema")=="jolight.power-capture-result/v1"
                  and receipt.get("capture_complete") is True
                  and receipt.get("all_power_samples_valid") is (power==written)
                  and all(type(receipt.get(k)) is int and receipt[k]==v for k,v in expected.items())
                  and type(receipt.get("quality_counts")) is dict
                  and all(type(v) is int for v in receipt["quality_counts"].values())
                  and receipt["quality_counts"]==dict(qualities)
                  and all(receipt.get(k)==m[k] for k in ("config_fingerprint","software_fingerprint")))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        complete=False
    result=_result(day,"capture",sources)
    result["capture_receipt_consistent"]=bool(complete)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",required=True,type=Path)
    parser.add_argument("--date",default=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat())
    parser.add_argument("--layout",choices=("legacy","capture"),default="legacy")
    args=parser.parse_args()
    try:
        report=(summarize_capture if args.layout=="capture" else summarize_telemetry_tree)(args.root,args.date)
        print(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        parser.exit(2,"Daily summary failed: invalid or unavailable private input.\n")
    return 0 if (report["all_discovered_files_valid"] and report["day_has_samples"]
                 and report["telemetry_fingerprint_requirements_met"]
                 and report.get("capture_receipt_consistent",True)) else 1


if __name__=="__main__":
    raise SystemExit(main())
