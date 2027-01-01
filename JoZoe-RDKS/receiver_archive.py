#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""Original JoZoe receiver snapshot and all-protocol analysis, explicitly local.
Observations of short receiver rings are not verified unique RF transmissions.
No firmware, configuration, receiver data or vehicle state is changed.
"""
import argparse
import csv
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import stat
import sys
import time
import urllib.request

from sync_flightlog import NoRedirect, origin_url, retrieve

MAX_RESPONSE=256*1024
MAX_LINE=1024*1024
MAX_ARCHIVE=2*1024**3  # original collector's disk quota, never remove data
CATALOG={
    "Abarth-124":"Abarth","AVE":"AVE / Zubehör","BMW":"BMW","BMW-G3":"BMW",
    "Citroen":"Citroën / PSA-Protokoll","Elantra":"Hyundai Elantra","Ford":"Ford",
    "Hyundai-VDO":"Hyundai, VDO/Continental-Protokoll","Jansite":"Jansite / Zubehör",
    "Jansite-Solar":"Jansite / Zubehör","Kia":"Kia","Nissan":"Nissan",
    "PMV-107J":"Toyota / Pacific","Porsche":"Porsche","Renault":"Renault",
    "Renault-0435R":"Renault; 407000435R/VDO-Protokollfamilie",
    "Toyota":"Toyota","Truck":"LKW-RDKS",
}
STATUS_FIELDS=("uptime_seconds","rx_decoded_total","rx_renault_total","rx_tpms_total",
               "rx_queue_drops","pattern_trains_total","flightlog_write_errors",
               "flightlog_sensor_invalid","flightlog_bytes","decoder_protocols")
RX_FIELDS=("decoded_messages_total","tpms_messages_total","renault_messages_total",
           "decoder_protocols","queue_drops","raw_signal_count_window",
           "unparsed_signal_count_window","ignored_signal_count_window")
CSV_FIELDS=("protocol","protocol_family","sensor_id","first_observed","last_observed",
            "ring_appearances","snapshots_seen","pressure_kPa","temperature_C",
            "integrity_label","plausibility")


def _pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("duplicate JSON field")
        result[key]=value
    return result


def _constant(_):
    raise ValueError("nonfinite JSON value")


def _json(raw):
    obj=json.loads(raw,object_pairs_hook=_pairs,parse_constant=_constant)
    # Reject overflowing JSON exponents as well as explicit NaN/Infinity.
    json.dumps(obj,allow_nan=False)
    if type(obj) is not dict:raise ValueError("expected JSON record")
    return obj


def _uint(v):
    if type(v) is not int or v<0 or v>2**64-1:raise ValueError("invalid receiver count")
    return v


def _text(v,limit=160):
    if not isinstance(v,str) or not v.strip() or len(v)>limit or not v.isprintable():
        return None
    return v


def _sensor_id(row):
    for key in ("id","sensor_id"):
        value=row.get(key)
        if type(value) is int and 0<=value<=2**64-1:
            return str(value)
        label=_text(value)
        if label:return label
    return None


def _ring(v,limit):
    if type(v) is not list or len(v)>limit or any(type(x) is not dict for x in v):
        raise ValueError("invalid receiver ring")
    return v


def _moment(value):
    dt=datetime.fromisoformat(value)
    if dt.utcoffset() is None:raise ValueError("timestamp needs timezone")
    return dt.astimezone(timezone.utc)


def _entry(kind,data,when):
    return {"observed_at":when,"kind":kind,"data":data}


def classify(messages):
    """Original count of appearances in the latest observed ring."""
    groups={}
    for m in messages:
        model=_text(m.get("model")) or "unknown"
        item=groups.setdefault(model,{"count_in_ring":0,"ids_in_ring":[]})
        item["count_in_ring"]+=1
        sensor=_sensor_id(m)
        if sensor and sensor not in item["ids_in_ring"]:item["ids_in_ring"].append(sensor)
    return groups


class Collector:
    """Changed-only receiver snapshots; failed round invalidates counter continuity."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.last_rx=None;self.last_rx_diagnostics=None;self.last_signals=None;self.last_status=None
        self.last_uptime=None;self.last_release=None

    def poll(self,fetch,observed_at):
        when=_moment(observed_at).isoformat()
        try:
            status=fetch("/status")
            if type(status) is not dict or status.get("name")!="JoZoe-RDKS":
                raise ValueError("unexpected receiver identity")
            uptime=_uint(status.get("uptime_seconds"))
            _uint(status.get("rx_decoded_total"))
            release=_text(status.get("ota_test_id"))
            rx=fetch("/rx")
            count=_uint(rx.get("decoded_messages_total"))
            ring=_ring(rx.get("tpms_messages"),5)
            signals=fetch("/signals")
            if signals.get("kind")!="passive_rf_pattern_diagnostics":
                raise ValueError("invalid RF diagnostic snapshot")
            accepted=_uint(signals.get("accepted_trains_total"))
            recent=_ring(signals.get("recent"),12)
            groups=_ring(signals.get("groups"),256)
        except (OSError,ValueError,TypeError,AttributeError,RuntimeError,HTTPException):
            self.reset()
            raise
        if (self.last_uptime is not None and (uptime<self.last_uptime or release!=self.last_release)
                or self.last_status is not None and status["rx_decoded_total"]<self.last_status[2]
                or self.last_rx is not None and count<self.last_rx[0]
                or self.last_signals is not None and accepted<self.last_signals):
            self.reset()
        out=[]
        status_data={"name":"JoZoe-RDKS"}|{k:status[k] for k in STATUS_FIELDS if type(status.get(k)) is int and status[k]>=0}
        # Keep the minute heartbeat, but capture changed fault counters even
        # while no sensor message has decoded. Ignore seconds within a minute.
        stkey=(release,uptime//60,status["rx_decoded_total"],
               tuple((k,v) for k,v in status_data.items() if k!="uptime_seconds"))
        if stkey!=self.last_status:
            out.append(_entry("status_snapshot",status_data,when))
        rxkey=(count,deepcopy(ring))
        rx_diagnostics={k:rx[k] for k in RX_FIELDS if type(rx.get(k)) is int and rx[k]>=0}
        if rxkey!=self.last_rx:
            delta=None if self.last_rx is None else count-self.last_rx[0]
            data=rx_diagnostics.copy()
            data["tpms_messages"]=deepcopy(ring)
            out.append(_entry("rx_snapshot",{"receiver":data,
                "decoder_groups_in_ring":classify(ring),"new_decodes_since_last_poll":delta,
                "ring_may_have_rolled_over":None if delta is None else delta>5},when))
        elif rx_diagnostics!=self.last_rx_diagnostics:
            # Raw signal windows can change without a new decoded frame. Do
            # not duplicate the old sensor ring in the analytical archive.
            out.append(_entry("rx_diagnostic_snapshot",rx_diagnostics,when))
        if accepted!=self.last_signals:
            out.append(_entry("signal_snapshot",{"kind":"passive_rf_pattern_diagnostics",
                "accepted_trains_total":accepted,"recent":deepcopy(recent),"groups":deepcopy(groups)},when))
        self.last_status=stkey;self.last_rx=rxkey;self.last_signals=accepted
        self.last_rx_diagnostics=rx_diagnostics
        self.last_uptime=uptime;self.last_release=release
        return out


def _new_file(path):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    return os.fdopen(fd,"wb")


def capture(url,output,*,polls=1,interval=2.0):
    """Explicit, finite read-only collection to a newly created local JSONL."""
    base=origin_url(url)
    if type(polls) is not int or not 1<=polls<=100000:
        raise ValueError("invalid poll count")
    if type(interval) not in (int,float) or not math.isfinite(interval) or not 2<=interval<=3600:
        raise ValueError("poll interval must be 2–3600 seconds")
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    def fetch(path):
        return _json(retrieve(opener,base+path,MAX_RESPONSE))
    collector=Collector()
    successful=warnings=0
    with _new_file(output) as out:
        def emit(rows):
            raw=b"".join((json.dumps(x,ensure_ascii=False,allow_nan=False,separators=(",",":"))+"\n").encode() for x in rows)
            if any(len(line)>MAX_LINE for line in raw.splitlines()) or out.tell()+len(raw)>MAX_ARCHIVE:
                raise ValueError("archive limit reached; no files removed")
            if out.write(raw)!=len(raw):raise OSError("incomplete archive write")
            out.flush();os.fsync(out.fileno())
        emit([_entry("recorder_start",{"sampling_seconds":interval,"polls_requested":polls,
            "note":"Short receiver rings only, not a lossless RF stream"},
            datetime.now(timezone.utc).isoformat())])
        for i in range(polls):
            tick=time.monotonic();now=datetime.now(timezone.utc).isoformat()
            try:
                rows=collector.poll(fetch,now)
            except (OSError,ValueError,TypeError,AttributeError,RuntimeError,HTTPException) as exc:
                warnings+=1
                # Fixed local type, never echo a private origin or arbitrary device error.
                emit([_entry("collector_warning",{"error":type(exc).__name__},now)])
            else:
                emit(rows);successful+=1
            if i+1<polls:time.sleep(max(0.0,interval-(time.monotonic()-tick)))
        emit([_entry("recorder_end",{"successful_polls":successful,"warnings":warnings},
            datetime.now(timezone.utc).isoformat())])
    return {"successful_polls":successful,"warnings":warnings}


def get_family(model):
    if model in CATALOG:return CATALOG[model]
    for key in sorted(CATALOG,key=len,reverse=True):
        if model.casefold().startswith(key.casefold()):return CATALOG[key]
    return "Unbekannt: Decoder-Bezeichnung beibehalten"


def _number(value):
    if value is None:return None
    if isinstance(value,bool) or not isinstance(value,(int,float,str)):raise ValueError("invalid measurement")
    n=float(value)
    if not math.isfinite(n):raise ValueError("invalid measurement")
    return n


def plausible(m):
    """Original broad contextual plausibility, never an identity/safety proof."""
    try:
        p=_number(m.get("pressure_kPa"));t=_number(m.get("temperature_C"))
        if (p is not None and not 0<=p<=1600) or (t is not None and not -40<=t<=125):
            return "unplausibel"
        if p is None and t is None:return "nicht prüfbar"
        model=m.get("model")
        if model=="Truck" and ((p is not None and p<100) or (t is not None and t>100)):
            return "auffällig (Lkw-Sensorwerte)"
        if model in ("Renault","Renault-0435R","Citroen") and ((p is not None and not 140<=p<=450) or (t is not None and not -20<=t<=90)):
            return "auffällig (Pkw-Sensorwerte)"
        return "im typischen Bereich (kein Echtheitsnachweis)"
    except (TypeError,ValueError,OverflowError):
        return "nicht prüfbar"


def _value(m,key):
    try:return _number(m.get(key))
    except (ValueError,TypeError,OverflowError):return None


def _identity(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def analyze(paths):
    """Read explicit copied archives; aggregate all model/ID observations locally."""
    groups={};seen=set();snapshots=frames=invalid=total=0
    for path in paths:
        path=Path(path);before=path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size>MAX_ARCHIVE:
            raise ValueError("regular bounded archive required")
        total+=before.st_size
        if total>MAX_ARCHIVE:raise ValueError("archive input limit exceeded")
        with path.open("rb") as stream:
            if _identity(os.fstat(stream.fileno()))!=_identity(before):raise ValueError("archive changed")
            digest=hashlib.sha256()
            remaining=before.st_size
            while remaining:
                chunk=stream.read(min(remaining,1024*1024))
                if not chunk:raise ValueError("archive shrank")
                digest.update(chunk);remaining-=len(chunk)
            if stream.read(1) or _identity(os.fstat(stream.fileno()))!=_identity(before):
                raise ValueError("archive changed")
            sha=digest.digest()
            if sha in seen:continue
            seen.add(sha);stream.seek(0)
            remaining=before.st_size
            while remaining:
                line=stream.readline(min(MAX_LINE+1,remaining))
                if not line:raise ValueError("archive shrank")
                remaining-=len(line)
                if len(line)>MAX_LINE:raise ValueError("archive record exceeds limit")
                if not line.strip():continue
                entry=_json(line)
                if entry.get("kind")!="rx_snapshot":continue
                when=_moment(entry.get("observed_at"))
                ring=_ring(entry["data"]["receiver"]["tpms_messages"],5)
                snapshots+=1;in_snapshot=set()
                for m in ring:
                    frames+=1;model=_text(m.get("model"));sid=_sensor_id(m)
                    if not model or not sid:invalid+=1;continue
                    key=(model,sid)
                    if key not in groups:
                        if len(groups)>=100000:raise ValueError("too many observed sensor groups")
                        groups[key]={"protocol":model,"protocol_family":get_family(model),"sensor_id":sid,
                            "_first":when,"_last":when,"ring_appearances":0,"snapshots_seen":0}
                    item=groups[key];item["ring_appearances"]+=1
                    if key not in in_snapshot:item["snapshots_seen"]+=1;in_snapshot.add(key)
                    item["_first"]=min(item["_first"],when)
                    if when>=item["_last"]:
                        item["_last"]=when;item["pressure_kPa"]=_value(m,"pressure_kPa")
                        item["temperature_C"]=_value(m,"temperature_C")
                        item["integrity_label"]=_text(m.get("mic")) or ""
                        item["plausibility"]=plausible(m)
            if stream.read(1) or _identity(os.fstat(stream.fileno()))!=_identity(before):raise ValueError("archive changed")
    rows=[]
    for _,item in sorted(groups.items()):
        item["first_observed"]=item.pop("_first").isoformat()
        item["last_observed"]=item.pop("_last").isoformat();rows.append(item)
    return {"snapshots":snapshots,"ring_appearances":frames,"invalid_sensor_records":invalid,
            "archives":len(seen),"sensors":rows,"unique_rf_transmissions_verified":False,
            "wheel_assignment_verified":False}


def _spreadsheet_safe(value):
    if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")):return "'"+value
    return value


def write_csv(report,path):
    with _new_file(path) as raw:
        import io
        with io.TextIOWrapper(raw,encoding="utf-8-sig",newline="") as out:
            writer=csv.DictWriter(out,fieldnames=CSV_FIELDS,delimiter=";")
            writer.writeheader()
            for row in report["sensors"]:
                writer.writerow({k:_spreadsheet_safe(row[k]) for k in CSV_FIELDS})
            out.flush();os.fsync(raw.fileno())


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    c=sub.add_parser("capture");c.add_argument("--url",required=True);c.add_argument("--output",required=True)
    c.add_argument("--polls",type=int,default=1);c.add_argument("--interval",type=float,default=2)
    a=sub.add_parser("analyze");a.add_argument("archives",nargs="+");a.add_argument("--csv",required=True)
    args=parser.parse_args(argv)
    try:
        if args.action=="capture":
            report=capture(args.url,args.output,polls=args.polls,interval=args.interval)
            print(json.dumps(report));return 0 if report["successful_polls"]==args.polls else 2
        report=analyze(args.archives);write_csv(report,args.csv)
        print(json.dumps({k:v for k,v in report.items() if k!="sensors"}|{"sensor_groups":len(report["sensors"])}))
        return 0
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,HTTPException,RecursionError) as exc:
        print(f"Receiver archive operation incomplete: {type(exc).__name__}",file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())
