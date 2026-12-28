"""Private electrical repeatability candidate sidecar from original JoPower.

Preserve prior per-fixture candidates rather than overwriting different
physical fixtures sharing one declared profile. Reuse the verified summary
reader and the existing cooperating-writer archive helper. No active
fixture knowledge, profile promotion, hardware I/O or network access.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import stat
import os

from JoLight.visual_candidate_store import _read_json, _update_archive

from .repeatability_report import (report_repeatability, _point, _label, _parse,
    POWER_REPEATABILITY_ALGORITHM, MAX_SUMMARY_BYTES, MAX_METADATA_BYTES, MAX_RUNS)
from .telemetry_record import PowerSourceDescriptor,PowerDomain,_sha256_json,_sha256_bytes,_stamp

ARCHIVE_NAME="electrical_candidates.json"
SCHEMA="jopower-electrical-candidates/v1"
MAX_CANDIDATES=512
_SHA=re.compile(r"sha256:[0-9a-f]{64}\Z")
_OBSERVED={"fixture_name","declared_profile_id","source_fingerprint","summary_sha256",
           "source_algorithm_fingerprint","curve_scope","points","run_count"}
_FLAGS={"physical_confirmation_verified","profile_identity_verified",
        "run_provenance_verified","true_inrush_measured"}
_BODY=_OBSERVED|_FLAGS|{"candidate_id","baseline_level_present","eligible_for_review_only",
                        "source","declared_measurement_topology","repeatability_rule"}


def _group(row):
    # Source and instance stay separate even if two fixtures declare the same
    # profile. A changed source produces a distinct series.
    return _sha256_json({k:row[k] for k in ("fixture_name","declared_profile_id","source_fingerprint")})


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _validate_fact(row, group):
    if (type(row) is not dict or set(row)!=_BODY|{"fact_id","recorded_at_utc"}
            or _group(row)!=group or any(row[k] is not False for k in _FLAGS)
            or row["eligible_for_review_only"] is not True
            or type(row["baseline_level_present"]) is not bool
            or row["curve_scope"]!="incremental_shared_meter"
            or row["repeatability_rule"]!="span <= max(0.35 W, 10% of mean)"
            or not _sha(row["summary_sha256"])):
        raise ValueError("invalid review-only electrical candidate")
    _label(row["fixture_name"]);_label(row["declared_profile_id"])
    topology=row["declared_measurement_topology"]
    if type(topology) is not str or not topology.strip() or len(topology)>512:
        raise ValueError("invalid declared topology")
    source=row["source"]
    if type(source) is not dict or set(source)!={"source_id","domain","backend","device_id","channel_id","read_only"}:
        raise ValueError("invalid review source")
    desc=PowerSourceDescriptor(**source)
    if (desc.read_only is not True or desc.domain!=PowerDomain.JOLAB_POWER
            or desc.fingerprint!=row["source_fingerprint"]
            or row["source_algorithm_fingerprint"]!=_sha256_bytes(POWER_REPEATABILITY_ALGORITHM.encode())):
        raise ValueError("invalid review source identity")
    count=row["run_count"]
    points=row["points"]
    if type(count) is not int or not 3<=count<=MAX_RUNS or type(points) is not list or not 1<=len(points)<=100:
        raise ValueError("invalid candidate points")
    levels=[]
    for p in points:
        if type(p) is not dict:
            raise ValueError("invalid candidate point")
        actual=_point({**p,"confirmed_repeatability":True},count)
        if _sha256_json(actual)!=_sha256_json(p) or actual["level_pct"]<=0:
            raise ValueError("stored candidate point differs from recomputed data")
        levels.append(actual["level_pct"])
    if levels!=sorted(set(levels)):
        raise ValueError("duplicate or misordered levels")
    if row["candidate_id"]!=_sha256_json({k:row[k] for k in _OBSERVED}):
        raise ValueError("candidate identity mismatch")
    if row["fact_id"]!=_sha256_json({k:row[k] for k in _BODY}):
        raise ValueError("candidate body mismatch")
    _stamp(row["recorded_at_utc"])
    return row["fact_id"]


def _validate(data):
    if (type(data) is not dict or set(data)!={"schema","current","history"}
            or data["schema"]!=SCHEMA or type(data["current"]) is not dict
            or type(data["history"]) is not dict or not set(data["history"])<=set(data["current"])):
        raise ValueError("invalid electrical candidate archive")
    seen=set()
    for group,row in data["current"].items():
        if not _sha(group):
            raise ValueError("invalid candidate series key")
        bucket=data["history"].get(group,[])
        if type(bucket) is not list:
            raise ValueError("invalid candidate history")
        for item in [*bucket,row]:
            key=_validate_fact(item,group)
            if key in seen:
                raise ValueError("duplicate candidate identity")
            seen.add(key)
            if len(seen)>MAX_CANDIDATES:
                raise ValueError("electrical candidate archive full")
    return data


def _directory(root):
    root=Path(root)
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("existing trusted private directory required")
    return root


def read_archive(root):
    """Read the fixed review-only sidecar; no references or active files followed."""
    return _validate(_read_json(_directory(root)/ARCHIVE_NAME))


def _read_input(path,maximum):
    path=Path(path)
    def identity(info):
        return (info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    before=path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("regular input required")
    with path.open("rb") as stream:
        if identity(os.fstat(stream.fileno()))!=identity(before):
            raise ValueError("input changed before read")
        raw=stream.read(maximum+1)
        if identity(os.fstat(stream.fileno()))!=identity(before) or identity(path.lstat())!=identity(before):
            raise ValueError("input changed during read")
    return raw


def _facts(report):
    recorded=datetime.now(timezone.utc).isoformat()
    result=[]
    for candidate in report["fixtures"].values():
        body={**candidate,"source":report["source"],
              "declared_measurement_topology":report["declared_measurement_topology"],
              "repeatability_rule":report["repeatability_rule"],
              **{name:False for name in _FLAGS}}
        row={**body,"fact_id":_sha256_json(body),"recorded_at_utc":recorded}
        group=_group(row)
        _validate_fact(row,group)
        result.append((group,row))
    return result


def ingest_repeatability_summary(summary_path,metadata_path,root):
    """Revalidate copied summary and explicit source mapping before updating sidecar."""
    root=_directory(root)
    summary=_read_input(summary_path,MAX_SUMMARY_BYTES)
    metadata=_parse(_read_input(metadata_path,MAX_METADATA_BYTES),MAX_METADATA_BYTES)
    report=report_repeatability(summary,metadata)
    candidates=_facts(report)
    def change(data):
        new=already=0
        for group,row in candidates:
            previous=data["current"].get(group)
            prior=data["history"].get(group,[])
            if ((previous is not None and previous["fact_id"]==row["fact_id"])
                    or any(p["fact_id"]==row["fact_id"] for p in prior)):
                already+=1
                continue
            if previous is not None:
                data["history"].setdefault(group,[]).append(previous)
            data["current"][group]=row
            new+=1
        return dict(schema="jopower-electrical-candidate-receipt/v1",
                    new_candidates=new,already_recorded=already,
                    current_series=len(data["current"]),
                    historical_candidates=sum(map(len,data["history"].values())),
                    active_knowledge_changed=False,physical_confirmation_verified=False)
    return _update_archive(root/ARCHIVE_NAME,{"schema":SCHEMA,"current":{},"history":{}},
                          _validate,change)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path,help="Existing private review directory")
    parser.add_argument("summary",type=Path)
    parser.add_argument("metadata",type=Path)
    args=parser.parse_args(argv)
    try:
        result=ingest_repeatability_summary(args.summary,args.metadata,args.directory)
        print(json.dumps(result,allow_nan=False))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        parser.exit(2,"Electrical candidate not stored; check private inputs and archive.\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
