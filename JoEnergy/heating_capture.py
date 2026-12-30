# SPDX-License-Identifier: EUPL-1.2
"""Historical passive heating capture -> correlated LG/Eastron register report.

Preserves the original dashboard's strict one-request-per-key and 2 s
deadline; reuses the public receive-only MBAP parser and register/COP
evaluator. Neither a Modbus master nor an actuator controller.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import struct
import sys

from . import heating_snapshot as hs
from . import modbus_timing as mt

RESPONSE_TIMEOUT=2.0
REUSE_GUARD=2.0
MAX_REGISTERS=8192
MAX_QUERIES=8192
FIELDS=("frames","matched_responses","unmatched_responses","timeouts",
        "exceptions","ambiguous_requests","ambiguous_shapes","quarantined_frames",
        "malformed_records","blocked_registers","alignment_errors","future_frames",
        "continuity_breaks","incomplete_requests","invalid_bit_padding",
        "out_of_order_replies","observed_writes")


def _unit_pair(heating_unit,meter_unit):
    if (type(heating_unit) is not int or type(meter_unit) is not int or
            not 1<=heating_unit<=247 or not 1<=meter_unit<=247 or heating_unit==meter_unit):
        raise ValueError("explicit distinct Modbus unit numbers required")
    return {heating_unit,meter_unit}


def _time(value):
    if isinstance(value,datetime):
        if value.utcoffset() is None:raise ValueError("timestamp needs timezone")
        return value.astimezone(timezone.utc)
    return hs.timestamp(value)


def reconstruct(frames,as_of,*,heating_unit,meter_unit):
    """Correlate a bounded, timestamped undirected capture.

    A sample is current only after an unambiguous in-deadline read reply.
    Overlapping keys, timeouts, missing/invalid replies and observed writes
    invalidate related previous observations. No data are inferred from
    an unmatched response. All register meanings remain unconfirmed.
    """
    units=_unit_pair(heating_unit,meter_unit)
    now=_time(as_of)
    latest={};pending={};quarantine={};queries={}
    quality=Counter(dict.fromkeys(FIELDS,0))
    epoch=None;segment=0;sample=0;later_than_reference=False;previous=None
    sample_segments={}

    def stale(unit,fc,addr,qty,when,reason):
        for i in range(qty):
            item=latest.get((unit,fc,addr+i))
            if item is not None and hs.timestamp(item["observed_at"])<=when:
                item["quality"]=reason

    def invalidate(key,req,reason,when=None):
        _,unit,fc=key
        addr,qty,since=req
        stale(unit,fc,addr,qty,when or since,reason)

    def expire(stamp):
        for key,(addr,qty,when) in list(pending.items()):
            if (stamp-when).total_seconds()>RESPONSE_TIMEOUT:
                invalidate(key,(addr,qty,when),"response_timeout")
                del pending[key]
                quality["timeouts"]+=1
                quarantine[key]=when+timedelta(seconds=RESPONSE_TIMEOUT+REUSE_GUARD)
        for key,until in list(quarantine.items()):
            if stamp>until:del quarantine[key]

    def break_continuity(next_epoch,when=None,*,malformed=False):
        nonlocal epoch,segment
        segment+=1
        if epoch is not None:
            quality["continuity_breaks"]+=1
            for key,req in pending.items():invalidate(key,req,"capture_discontinuity")
            # A different stream/unknown boundary cannot be joined into a
            # contemporaneous COP estimate with earlier register samples.
            for item in latest.values():
                if item["quality"]=="current":
                    item["quality"]="capture_discontinuity"
        pending.clear();quarantine.clear();epoch=next_epoch
        if malformed:quality["malformed_records"]+=1

    def guard(key,when):
        quarantine[key]=when+timedelta(seconds=REUSE_GUARD)
        if len(quarantine)>mt.MAX_PENDING:raise ValueError("too many ambiguous request keys")

    for index,item in enumerate(frames,1):
        if index>mt.MAX_FRAMES:raise ValueError("choose a smaller capture selection")
        if not isinstance(item,(tuple,list)) or len(item)!=3:
            raise ValueError("capture must preserve stream epochs")
        when,msg,stream=item
        if when is not None:
            when=_time(when)
            if when>now:
                if msg not in (None,b""):quality["future_frames"]+=1
                # Future records are not evidence about the historical
                # reference. Pending requests expire at that reference.
                later_than_reference=True
                continue
        clock_break=(later_than_reference or (when is not None and previous is not None and when<previous))
        later_than_reference=False
        if when is not None:previous=when
        if msg is None or msg==b"":
            break_continuity(stream,when,malformed=msg is None)
            continue
        if clock_break:
            # If a past record follows a future one (clock disorder), never
            # correlate a reply across that discontinuity.
            break_continuity(stream,when)
        if when is None or type(msg) is not bytes:
            raise ValueError("invalid timed frame")
        quality["frames"]+=1
        expire(when)
        if epoch!=stream:break_continuity(stream,when)
        if len(msg)<8:
            quality["alignment_errors"]+=1
            break_continuity(stream,when);continue
        tx,proto,length=struct.unpack_from(">HHH",msg)
        if proto!=0 or not 2<=length<=254 or len(msg)!=6+length:
            quality["alignment_errors"]+=1
            break_continuity(stream,when);continue
        unit,fc=msg[6:8];body=msg[8:]
        if unit not in units:continue
        if fc in mt.WRITE_FC:
            quality["observed_writes"]+=1
            # Passive evidence of a write makes previous unit state uncertain;
            # only a later observed read can renew its freshness.
            for k,old in latest.items():
                if k[0]==unit and hs.timestamp(old["observed_at"])<=when:
                    old["quality"]="observed_write_since_read"
            for key,req in list(pending.items()):
                if key[1]==unit:
                    invalidate(key,req,"observed_write_during_read",when)
                    del pending[key];guard(key,when)
            continue
        key=(tx,unit,fc&0x7f)
        if fc&0x80:
            req=pending.pop(key,None)
            if req is not None:
                quality["exceptions"]+=1
                invalidate(key,req,"modbus_exception" if len(body)==1 else "invalid_exception")
                guard(key,when)
            else:quality["unmatched_responses"]+=1
            continue
        if fc not in mt.REQUEST_FC:continue
        req=pending.get(key)
        is_req=mt.is_read_request(fc,body)
        is_reply=mt.is_read_response(fc,body)
        if key in quarantine:
            quality["quarantined_frames"]+=1
            if is_req and not is_reply:
                addr,qty=struct.unpack(">HH",body)
                stale(unit,fc,addr,qty,when,"ambiguous_request")
                guard(key,when)
            continue
        # The undirected mirror alone cannot prove whether a legal request
        # shape that also looks like a response is a read reply.
        if is_req and is_reply:
            quality["ambiguous_shapes"]+=1
            if req is not None:
                invalidate(key,pending.pop(key),"ambiguous_response")
            addr,qty=struct.unpack(">HH",body)
            stale(unit,fc,addr,qty,when,"ambiguous_request")
            guard(key,when);continue
        if is_reply:
            if req is None:
                quality["unmatched_responses"]+=1
                continue
            del pending[key]
            addr,qty,requested=req
            if not 0<=(when-requested).total_seconds()<=RESPONSE_TIMEOUT or body[0]!=mt.expected_bytes(fc,qty):
                quality["unmatched_responses"]+=1
                invalidate(key,req,"response_length_or_time_mismatch")
                guard(key,when);continue
            if fc in (1,2) and qty%8 and body[-1]>>(qty%8):
                quality["invalid_bit_padding"]+=1
                invalidate(key,req,"invalid_bit_padding")
                guard(key,when);continue
            quality["matched_responses"]+=1
            sample+=1
            for i in range(qty):
                address=addr+i
                if unit==heating_unit and fc==4 and address in hs.BLOCKED_INPUTS:
                    quality["blocked_registers"]+=1;continue
                k=(unit,fc,address)
                old=latest.get(k)
                if old is not None and sample_segments[k]==segment and hs.timestamp(old["observed_at"])>when:
                    quality["out_of_order_replies"]+=1;continue
                if old is None and len(latest)>=MAX_REGISTERS:
                    raise ValueError("register selection exceeds bounded evaluator")
                value=((body[1+i//8]>>(i%8))&1 if fc in (1,2)
                    else int.from_bytes(body[1+2*i:3+2*i],"big"))
                latest[k]=dict(unit=unit,fc=fc,address0=address,raw=value,
                    sample_id=sample,observed_at=when.isoformat(),quality="current")
                sample_segments[k]=segment
            continue
        if is_req:
            addr,qty=struct.unpack(">HH",body)
            qkey=(unit,fc,addr,qty)
            if qkey not in queries and len(queries)>=MAX_QUERIES:
                raise ValueError("choose a smaller query selection")
            q=queries.setdefault(qkey,{"count":0,"last":when})
            q["count"]+=1;q["last"]=max(q["last"],when)
            if req is not None:
                quality["ambiguous_requests"]+=1
                invalidate(key,pending.pop(key),"ambiguous_request")
                stale(unit,fc,addr,qty,when,"ambiguous_request")
                guard(key,when);continue
            if len(pending)>=mt.MAX_PENDING:
                raise ValueError("too many pending requests")
            pending[key]=(addr,qty,when)
            continue
        quality["unmatched_responses"]+=1
        if req is not None:
            invalidate(key,pending.pop(key),"invalid_response")
            guard(key,when)
    expire(now)
    for key,req in pending.items():
        quality["incomplete_requests"]+=1
        invalidate(key,req,"request_incomplete_at_reference")
    report=hs.evaluate([latest[k] for k in sorted(latest)],now.isoformat(),heating_unit=heating_unit,meter_unit=meter_unit)
    for row in report["registers"]:
        key=(row["unit"],row["fc"],row["address0"])
        row["capture_state"]=latest[key]["quality"]
    report["capture_status"]=("no_capture_frames" if not quality["frames"] else
                              "no_matched_reads" if not quality["matched_responses"] else
                              "provisional_read_pairs")
    report["capture_quality"]=dict(quality)
    report["queries"]=[dict(unit=unit,fc=fc,address0=addr,quantity=qty,count=v["count"],last_observed=v["last"].isoformat())
            for (unit,fc,addr,qty),v in sorted(queries.items())]
    report["source"]="historical_receive_only_capture"
    report["note"]="Conservative inferred MBAP pairs and receive times only; no physical identity, live data or control authority."
    return report


def analyze(source,as_of,*,heating_unit,meter_unit):
    cutoff=_time(as_of)
    frames=mt.parse_messages(source,with_session=True,fragment_gap=RESPONSE_TIMEOUT,
                             with_boundaries=True,cutoff=cutoff)
    return reconstruct(frames,cutoff,heating_unit=heating_unit,meter_unit=meter_unit)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True,help="Explicit stable local capture directory")
    parser.add_argument("--as-of",required=True,help="Historical reference timestamp with timezone")
    parser.add_argument("--heating-unit",type=int,required=True)
    parser.add_argument("--meter-unit",type=int,required=True)
    parser.add_argument("--output",type=Path,help="Exclusive new private JSON report; otherwise stdout")
    parser.add_argument("--view-copy",action="store_true",help="bind selected roles for the historical register view")
    args=parser.parse_args(argv)
    try:
        report=analyze(args.source,args.as_of,heating_unit=args.heating_unit,meter_unit=args.meter_unit)
        if args.view_copy:
            from .snapshots.heating_view_copy import wrap_evaluated
            report=wrap_evaluated(report,heating_unit=args.heating_unit,meter_unit=args.meter_unit,source_kind="passive_capture_copy")
        raw=json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2)+"\n"
        if args.output is None:
            print(raw,end="")
        else:
            with os.fdopen(os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w",encoding="utf-8") as out:
                out.write(raw);out.flush();os.fsync(out.fileno())
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
        print("Passive heating report incomplete: "+type(exc).__name__,file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())
