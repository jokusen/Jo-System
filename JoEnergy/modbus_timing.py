# SPDX-License-Identifier: EUPL-1.2
"""Offline timing audit of receive-only JoEnergy Modbus captures.

TCP receive time, inferred MBAP framing and provisional request/reply
pairing are not physical RS485 timings or permission for another master.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import json
import math
import os
import re
import stat
import statistics
import struct

REQUEST_FC = frozenset((1, 2, 3, 4))
WRITE_FC = frozenset((5, 6, 15, 16, 22, 23))
MAX_FILES = 31
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 16 * 1024
MAX_FRAMES = 250000
MAX_PENDING = 4096
MAX_CHUNK = 4096
MAX_GAP = 45


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate capture field")
        result[key] = value
    return result


def _constant(_):
    raise ValueError("Invalid JSON number")


def _identity(s):
    return s.st_dev,s.st_ino,s.st_mode,s.st_size,s.st_mtime_ns,s.st_ctime_ns


def _capture_rows(source, *, preserve_boundary_time=False):
    source = Path(source).absolute()
    if not source.is_dir() or source.resolve(strict=True) != source:
        raise ValueError("Explicit local capture copy required")
    files = sorted(source.glob("rx_*.jsonl"))
    if len(files) > MAX_FILES:
        raise ValueError("Select at most 31 capture days")
    for path in files:
        if not re.fullmatch(r"rx_\d{4}-\d{2}-\d{2}\.jsonl",path.name):
            raise ValueError("Unexpected capture name")
        flags=os.O_RDONLY | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0)
        before=path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size>MAX_FILE_BYTES:
            raise ValueError("Capture not a bounded regular file")
        with os.fdopen(os.open(path,flags),"rb") as handle:
            if _identity(os.fstat(handle.fileno()))!=_identity(before):
                raise ValueError("Capture changed")
            total=0
            while line:=handle.readline(MAX_LINE_BYTES+1):
                total+=len(line)
                if len(line)>MAX_LINE_BYTES or total>MAX_FILE_BYTES:
                    raise ValueError("Capture line or file exceeds limit")
                when=None
                try:
                    row=json.loads(line.decode("utf-8"),object_pairs_hook=unique,parse_constant=_constant)
                    if type(row) is not dict:
                        raise ValueError("Invalid capture row")
                    candidate_time=datetime.fromisoformat(row["timestamp"])
                    if candidate_time.utcoffset() is None or candidate_time.astimezone(timezone.utc).strftime("rx_%Y-%m-%d.jsonl")!=path.name:
                        raise ValueError("Invalid capture timestamp")
                    when=candidate_time
                    raw=row["hex"]
                    if (type(raw) is not str or len(raw)>2*MAX_CHUNK or
                            not re.fullmatch(r"(?:[a-fA-F0-9]{2})+",raw)):
                        raise ValueError("Invalid chunk")
                    chunk=bytes.fromhex(raw)
                    if ("length" in row and (type(row["length"]) is not int or row["length"]!=len(chunk))
                            or row.get("direction","bus_to_jostage")!="bus_to_jostage"):
                        raise ValueError("Invalid length/direction")
                    conn=row.get("connection_id")
                    if conn is not None and (type(conn) is not str or not re.fullmatch(r"[a-f0-9]{32}",conn)):
                        raise ValueError("Invalid connection identity")
                    yield when,chunk,conn,path.name
                except (KeyError,ValueError,TypeError,OverflowError,RecursionError):
                    # An invalid record breaks continuity; never glue bytes
                    # from opposite sides of a lost/malformed chunk.
                    yield (when if preserve_boundary_time else None),None,None,path.name
            if _identity(os.fstat(handle.fileno()))!=_identity(before) or _identity(path.lstat())!=_identity(before):
                raise ValueError("Capture changed; analyze a stable copy")


def parse_messages(source, *, with_session=True, fragment_gap=MAX_GAP, with_boundaries=False, cutoff=None):
    """Decode bounded MBAP candidates, preserving receive timestamps.

    Older captures lack a connection identity. On a new day, malformed
    chunk or long/backward gap we conservatively break that continuity.
    The default triples preserve the session epoch for pairing; the legacy
    two-field view is suitable only for display. A stricter fragment gap
    may be selected by the register reconstruction. The opt-in boundary
    markers (timestamp or None, None, epoch) for damaged input and
    (timestamp, b"", epoch) for a clean stream boundary are for stateful
    analyses that must invalidate observations before the next complete
    frame becomes available. With an explicit historical cutoff, future
    chunks never enter the historical MBAP buffer; an unfinished frame
    at the reference time is marked exactly as at physical EOF. Future
    boundaries are ignored by historical reconstruction unless a past
    chunk subsequently follows one. The default audit is unchanged.
    """
    if (type(fragment_gap) not in (int,float) or not math.isfinite(fragment_gap)
            or not 0<fragment_gap<=MAX_GAP
            or type(with_boundaries) is not bool or (with_boundaries and not with_session)):
        raise ValueError("Invalid fragment gap/boundary options")
    if cutoff is not None and (not with_boundaries or not isinstance(cutoff,datetime)
                               or cutoff.utcoffset() is None):
        raise ValueError("Historical cutoff requires timestamped boundaries")
    pending=bytearray()
    last_time=last_conn=last_file=None
    last_known_time=None
    epoch=0
    count=0
    in_future=False
    for when,raw,conn,file in _capture_rows(source,preserve_boundary_time=with_boundaries):
        if when is not None:
            last_known_time=when
        if cutoff is not None and last_known_time is not None and last_known_time>cutoff:
            # Apply the cutoff BEFORE assembling bytes. A prefix received
            # within the historical window remains incomplete there even
            # if its suffix subsequently appears in the file.
            if pending:
                epoch+=1
                yield last_time,None,epoch
                pending.clear()
            last_time=last_conn=last_file=None
            # One marker per excluded future region is enough for the
            # retrospective continuity guard, without consuming its
            # historical event budget for a long later capture.
            if not in_future:
                epoch+=1
                yield last_known_time,b"",epoch
            in_future=True
            continue
        in_future=False
        if raw is None:
            pending.clear()
            epoch+=1
            if with_boundaries:
                yield last_known_time,None,epoch
            last_time=last_conn=last_file=None
            continue
        # For an explicitly stricter fragment deadline, a delayed chunk
        # on the same connection may still be the tail of an abandoned
        # message. Discard that entire chunk, even after a long idle gap.
        same_stream=(last_time is not None and conn==last_conn and
                     (conn is not None or file==last_file))
        if (fragment_gap<MAX_GAP and pending and same_stream and
                (when-last_time).total_seconds()>fragment_gap):
            pending.clear()
            epoch+=1
            if with_boundaries:
                yield when,None,epoch
            last_time,last_conn,last_file=when,conn,file
            continue
        if (not same_stream or not 0 <= (when-last_time).total_seconds() <= MAX_GAP):
            pending.clear()
            epoch+=1
            if with_boundaries and last_time is not None:
                yield when,b"",epoch
        last_time,last_conn,last_file=when,conn,file
        pending.extend(raw)
        while len(pending)>=8:
            proto,length=struct.unpack_from(">HH",pending,2)
            if proto!=0 or not 2<=length<=254:
                # A passive observer has no reliable byte-offset resync
                # marker in MBAP. Do not invent a frame from shifted bytes.
                rejected=bytes(pending[:8])
                pending.clear()
                epoch+=1
                count+=1
                if count>MAX_FRAMES:
                    raise ValueError("Choose a shorter capture interval")
                # Preserve framing rejection as an invalid event for both
                # auditors, while never trying to resync shifted bytes.
                yield (when,rejected,epoch) if with_session else (when,rejected)
                break
            length+=6
            if len(pending)<length:
                break
            msg=bytes(pending[:length])
            del pending[:length]
            count+=1
            if count>MAX_FRAMES:
                raise ValueError("Choose a shorter capture interval")
            yield (when,msg,epoch) if with_session else (when,msg)
    if pending and with_boundaries:
        yield last_time,None,epoch+1


def is_read_request(fc, payload):
    if fc not in REQUEST_FC or len(payload)!=4:
        return False
    address,qty=struct.unpack(">HH",payload)
    return 1<=qty<=(2000 if fc in (1,2) else 125) and address+qty<=65536


def is_read_response(fc,payload):
    if fc not in REQUEST_FC or len(payload)<2 or payload[0]!=len(payload)-1:
        return False
    return 1<=payload[0]<=250 and (fc in (1,2) or payload[0]%2==0)


def expected_bytes(fc,qty):
    return (qty+7)//8 if fc in (1,2) else 2*qty


@dataclass(frozen=True)
class Event:
    when: datetime
    frame: bytes
    kind: str
    query: tuple|None = None
    wait: float|None = None
    pending_count: int = 0


def classify(frames):
    """Single shared conservative matching rule for both offline auditors."""
    pending={}
    previous=None
    for count,item in enumerate(frames,1):
        if count>MAX_FRAMES:
            raise ValueError("Choose a shorter capture interval")
        if len(item)==2:
            when,msg=item
            session=None
        elif len(item)==3:
            when,msg,session=item
        else:
            raise ValueError("Invalid frame record")
        if not isinstance(when,datetime) or when.utcoffset() is None or type(msg) is not bytes:
            raise ValueError("Invalid frame record")
        stamp=when.timestamp()
        if previous is not None and (session!=previous[1] or not 0<=stamp-previous[0]<=MAX_GAP):
            pending.clear()
        previous=(stamp,session)
        for key in list(pending):
            q=pending[key]
            while q and stamp-q[0][2]>MAX_GAP:
                q.popleft()
            if not q:
                del pending[key]
        if len(msg)<8:
            pending.clear()
            yield Event(when,msg,"invalid")
            continue
        tx,proto,length=struct.unpack_from(">HHH",msg)
        if proto!=0 or not 2<=length<=254 or len(msg)!=6+length:
            pending.clear()
            yield Event(when,msg,"invalid")
            continue
        unit,fc=msg[6:8];payload=msg[8:]
        if fc in WRITE_FC:
            yield Event(when,msg,"write")
            continue
        if fc&0x80:
            pending.pop((tx,unit,fc&0x7f),None)
            yield Event(when,msg,"exception")
            continue
        if fc not in REQUEST_FC:
            yield Event(when,msg,"unknown")
            continue
        key=(tx,unit,fc)
        queue=pending.get(key,deque())
        request=is_read_request(fc,payload)
        response=is_read_response(fc,payload)
        matched=[entry for entry in queue if response and payload[0]==expected_bytes(fc,entry[1])]
        # With one undirected receive stream, a shape that could be both
        # a request and response is ambiguous. Reused IDs with multiple
        # matching requests are likewise not unique evidence.
        if response and (request or len(matched)>1):
            pending.pop(key,None)
            yield Event(when,msg,"ambiguous")
        elif len(matched)==1:
            a,q,requested=matched[0]
            queue.remove(matched[0])
            if not queue:
                pending.pop(key,None)
            yield Event(when,msg,"reply",(unit,fc,a,q),stamp-requested)
        elif response:
            pending.pop(key,None)
            yield Event(when,msg,"orphan")
        elif request:
            a,q=struct.unpack(">HH",payload)
            if sum(map(len,pending.values()))>=MAX_PENDING:
                raise ValueError("Too many pending requests; select a smaller interval")
            queue.append((a,q,stamp))
            pending[key]=queue
            yield Event(when,msg,"request",(unit,fc,a,q),pending_count=len(queue))
        else:
            yield Event(when,msg,"orphan")


def summarize(values):
    if not values:
        return {"n":0}
    s=sorted(values)
    def percent(p):
        return s[min(len(s)-1,max(0,math.ceil((len(s)*p)/100)-1))]
    return {"n":len(s),"min":round(s[0],3),"p05":round(percent(5),3),
            "median":round(statistics.median(s),3),"p95":round(percent(95),3),
            "p99":round(percent(99),3),"max":round(s[-1],3),"mean":round(statistics.mean(s),3)}


def analyze_frames(frames):
    counts=Counter();query_times=defaultdict(list);read_replies=Counter()
    rtt=defaultdict(list);times=[];by_hour=Counter();write_examples=[];unknown_examples=[]
    first=last=None;max_pending=0;orphans=ambiguous=invalid=exceptions=0
    for event in classify(frames):
        when,msg=event.when,event.frame
        if event.kind=="invalid":
            invalid+=1
            continue
        unit,fc=msg[6:8]
        stamp=when.timestamp()
        iso=when.astimezone(timezone.utc).isoformat(timespec="milliseconds")
        first=iso if first is None else min(first,iso);last=iso if last is None else max(last,iso)
        times.append((stamp,iso));counts[(unit,fc)]+=1
        by_hour[when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:00 UTC")]+=1
        if event.kind=="write" and len(write_examples)<50:
            write_examples.append({"when":iso,"unit":unit,"fc":fc})
        if event.kind=="unknown" and len(unknown_examples)<12:
            unknown_examples.append({"when":iso,"unit":unit,"fc":fc})
        if event.kind=="request":
            query_times[event.query].append((stamp,iso))
            max_pending=max(max_pending,event.pending_count)
        if event.kind=="reply":
            read_replies[event.query]+=1
            if event.wait is not None and 0<=event.wait<=MAX_GAP:
                rtt[event.query].append(event.wait)
        orphans+=event.kind=="orphan";ambiguous+=event.kind=="ambiguous";exceptions+=event.kind=="exception"
    queries=[]
    for (unit,fc,a,q),samples in sorted(query_times.items()):
        samples=sorted(samples)
        gaps=[samples[i][0]-samples[i-1][0] for i in range(1,len(samples))]
        queries.append({"unit":unit,"unit_name":f"Unit {unit}","function":fc,"address_zero_based":a,
                        "quantity":q,"count":len(samples),"responses_matched":read_replies[(unit,fc,a,q)],
                        "first":samples[0][1],"last":samples[-1][1],"interval_seconds":summarize(gaps),
                        "tcp_response_wait_seconds":summarize(rtt[(unit,fc,a,q)])})
    times.sort()
    all_gaps=[times[i][0]-times[i-1][0] for i in range(1,len(times))]
    reqs=sorted([item for arr in query_times.values() for item in arr])
    req_gaps=[(reqs[i][0]-reqs[i-1][0],reqs[i-1][1],reqs[i][1]) for i in range(1,len(reqs))]
    return {"generated_utc":datetime.now(timezone.utc).isoformat(),
            "mode":"OFFLINE PASSIVE CAPTURE ANALYSIS; NO DEVICE TRAFFIC SENT",
            "capture_timestamp_note":"TCP receive times, not electrical RS485 edge times.",
            "pairing_note":"Unique provisional pairing by transaction/unit/function and payload shape; ambiguous discarded.",
            "capture_first":first,"capture_last":last,"frames":sum(counts.values()),"invalid_frames":invalid,
            "counts_by_function":[{"unit":u,"fc":fc,"count":n} for (u,fc),n in sorted(counts.items())],
            "read_request_count":len(reqs),"read_reply_count":sum(read_replies.values()),
            "orphan_replies":orphans,"ambiguous_frames":ambiguous,"exception_frames":exceptions,
            "writes_count":sum(n for (u,fc),n in counts.items() if fc in WRITE_FC),
            "write_examples":write_examples,"unclassified_function_examples":unknown_examples,
            "tcp_frame_intervals_seconds":summarize(all_gaps),
            "request_intervals_seconds":summarize([row[0] for row in req_gaps]),
            "longest_request_gaps":[{"seconds":round(g,3),"from":f,"until":t}
                                    for g,f,t in sorted(req_gaps,reverse=True)[:20]],
            "peak_pending_per_transaction_unit_fc":max_pending,
            "hourly_frames":[{"hour":k,"frames":v} for k,v in sorted(by_hour.items())],
            "queries":queries,"allowed_live_reads":False}


def markdown(report):
    out=["# Passiver Modbus-Abfragerhythmus","",
         f"Abgedeckt: {report['capture_first']} bis {report['capture_last']} (UTC).",
         f"{report['frames']} MBAP-Kandidaten, {report['read_request_count']} Leseanfragen, "
         f"{report['read_reply_count']} vorläufig zugeordnete Antworten; "
         f"{report['ambiguous_frames']} mehrdeutig, {report['writes_count']} sichtbare Schreib-Funktionscodes.",
         "Nur Netzwerk-Empfangszeit, keine physikalischen RS485-Zeitfenster.",
         "**Kein zweiter aktiver Master; keine eigenen Lese- oder Schreibbefehle.**","",
         "| Unit | FC | Adresse 0-basiert | Anzahl | Anfragen | Antworten | Median | 95 % | Max |",
         "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for q in report["queries"]:
        a=q["interval_seconds"]
        out.append(f'| {q["unit"]} | {q["function"]} | {q["address_zero_based"]} | {q["quantity"]} | '
                   f'{q["count"]} | {q["responses_matched"]} | {a.get("median","—")} s | '
                   f'{a.get("p95","—")} s | {a.get("max","—")} s |')
    out+=["","## Größte beobachtete Lücken"]
    out += [f'- {x["seconds"]} Sekunden: {x["from"]} bis {x["until"]}'
            for x in report["longest_request_gaps"][:10]]
    return "\n".join(out)+"\n"


def write_new(path,body):
    if path is not None:
        with Path(path).open("x",encoding="utf-8") as handle:
            handle.write(body)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--json",type=Path)
    p.add_argument("--markdown",type=Path)
    args=p.parse_args(argv)
    result=analyze_frames(parse_messages(args.source,with_session=True))
    write_new(args.json,json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    write_new(args.markdown,markdown(result))
    print(f"Frames: {result['frames']}, reads: {result['read_request_count']}, "
          f"matched: {result['read_reply_count']}, ambiguous: {result['ambiguous_frames']}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
