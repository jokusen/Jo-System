"""Inspect a saved JoCam SSCMATransaction offline, without opening a camera.

The command/name matching, result shape and transaction timing are adapted
from the original stock SSCMA adapter. Input must be an explicitly supplied
private JSON copy of the transaction dataclass; no device discovery or I/O.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import stat
import sys
from typing import Any

from .jocam_protocol import (SSCMAEvent, JoCamProtocolError, _parse_event,
                             _decode_jpeg, _unique_pairs, _finite_float,
                             _invalid_constant)

MAX_TRANSACTION_BYTES = 16_000_000
MAX_EVENTS = 16
MAX_DIAGNOSTIC_LINES = 32
MAX_AI_METADATA_BYTES = 256_000
SIMPLE = {"AT+ID?":"ID?", "AT+VER?":"VER?",
          "AT+SENSORS?":"SENSORS?", "AT+SENSOR?":"SENSOR?"}
RESULTS = {"AT+SAMPLE=1":"SAMPLE", "AT+INVOKE=1,0,0":"INVOKE"}


@dataclass(frozen=True)
class SSCMATransaction:
    command: str
    started_monotonic_ns: int
    first_response_monotonic_ns: int | None
    completed_monotonic_ns: int
    events: tuple[SSCMAEvent, ...]
    diagnostic_lines: tuple[str, ...]
    timed_out: bool = False
    error: str | None = None

    def successful(self, name: str, event_type: int | None = None) -> SSCMAEvent | None:
        if self.timed_out or self.error is not None:
            return None
        matched = [e for e in self.events if e.name==name and
                   (event_type is None or e.type==event_type)]
        if any(e.code!=0 for e in matched):
            return None
        if len(matched)>1:
            raise JoCamProtocolError("Ambiguous SSCMA response")
        return matched[0] if matched else None


def _stamp(value: Any) -> int:
    if type(value) is not int or not 0<=value<2**63:
        raise JoCamProtocolError("Invalid transaction time")
    return value


def _parse_transaction(doc: Any) -> SSCMATransaction:
    fields={"command","started_monotonic_ns","first_response_monotonic_ns",
            "completed_monotonic_ns","events","diagnostic_lines","timed_out","error"}
    if not isinstance(doc,dict) or set(doc)!=fields:
        raise JoCamProtocolError("Invalid transaction schema")
    command=doc["command"]
    if not isinstance(command,str) or command not in SIMPLE.keys() | RESULTS.keys():
        raise JoCamProtocolError("Unsupported recorded command")
    start,end=(_stamp(doc[k]) for k in ("started_monotonic_ns","completed_monotonic_ns"))
    first=None if doc["first_response_monotonic_ns"] is None else _stamp(doc["first_response_monotonic_ns"])
    raw_events=doc["events"];diagnostics=doc["diagnostic_lines"]
    if (end<start or (first is not None and not start<=first<=end) or
            not isinstance(raw_events,list) or len(raw_events)>MAX_EVENTS or
            not isinstance(diagnostics,list) or len(diagnostics)>MAX_DIAGNOSTIC_LINES or
            any(not isinstance(x,str) or len(x)>512 for x in diagnostics) or
            type(doc["timed_out"]) is not bool or
            (doc["error"] is not None and (not isinstance(doc["error"],str) or
             not 1<=len(doc["error"])<=1024))):
        raise JoCamProtocolError("Invalid transaction metadata")
    last=first
    events=[]
    for raw in raw_events:
        if not isinstance(raw,dict) or set(raw)!={"type","name","code","data","receive_monotonic_ns"}:
            raise JoCamProtocolError("Invalid transaction event")
        recv=_stamp(raw["receive_monotonic_ns"])
        if last is None or not last<=recv<=end:
            raise JoCamProtocolError("Event outside transaction chronology")
        try:
            event=_parse_event(json.dumps({k:v for k,v in raw.items()
                                           if k!="receive_monotonic_ns"},
                                          ensure_ascii=False,allow_nan=False),recv)
        except (ValueError,TypeError,RecursionError) as exc:
            raise JoCamProtocolError("Invalid event data") from exc
        events.append(event);last=recv
    return SSCMATransaction(command,start,first,end,tuple(events),tuple(diagnostics),
                           doc["timed_out"],doc["error"])


def inspect_transaction(doc: Any) -> dict[str,Any]:
    tx=_parse_transaction(doc)
    name=(SIMPLE | RESULTS)[tx.command]
    # Original _complete accepts simple reply names, but image/result replies
    # require the stock result event type (1). Preserve that distinction.
    # An error from the same command is contradictory even if its type differs.
    event=None if any(e.name==name and e.code!=0 for e in tx.events) else tx.successful(
        name,1 if tx.command in RESULTS else None)
    report={"command":tx.command,"complete":False,"event_count":len(tx.events),
            "timed_out":tx.timed_out,"reported_error":tx.error is not None,
            "elapsed_ns":tx.completed_monotonic_ns-tx.started_monotonic_ns,
            "response_latency_ns":None,"resolution":None,"inference_count":None,
            "jpeg_marker_bytes":None,"image_decoded":False,"device_identity_verified":False,
            "live_capture_verified":False}
    if event is None:
        return report
    data=event.data
    if tx.command in SIMPLE:
        if tx.command=="AT+ID?":
            valid=isinstance(data,str) and bool(data.strip())
        elif tx.command=="AT+SENSORS?":
            valid=isinstance(data,list)
        else:
            valid=isinstance(data,dict)
        if not valid:
            raise JoCamProtocolError("Invalid simple response")
    else:
        if not isinstance(data,dict):
            raise JoCamProtocolError("Invalid result data")
        resolution=data.get("resolution")
        if (not isinstance(resolution,list) or len(resolution)!=2 or
                any(type(x) is not int or not 1<=x<=8192 for x in resolution)):
            raise JoCamProtocolError("Invalid resolution")
        boxes=data.get("boxes") if tx.command=="AT+INVOKE=1,0,0" else []
        if not isinstance(boxes,list) or len(json.dumps(boxes,allow_nan=False).encode())>MAX_AI_METADATA_BYTES:
            raise JoCamProtocolError("Invalid inference metadata")
        jpeg=_decode_jpeg(data.get("image"))
        report.update(resolution=resolution,inference_count=len(boxes),
                      jpeg_marker_bytes=len(jpeg))
    report.update(complete=True,response_latency_ns=event.receive_monotonic_ns-tx.started_monotonic_ns)
    return report


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transaction",type=Path)
    args=parser.parse_args(argv)
    try:
        if not stat.S_ISREG(args.transaction.lstat().st_mode):
            raise ValueError("not a regular file")
        with args.transaction.open("rb") as stream:
            raw=stream.read(MAX_TRANSACTION_BYTES+1)
        if len(raw)>MAX_TRANSACTION_BYTES:
            raise ValueError("transaction size limit")
        doc=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_pairs,
                       parse_constant=_invalid_constant,parse_float=_finite_float)
        report=inspect_transaction(doc)
        print(json.dumps(report,allow_nan=False))
        return 0 if report["complete"] else 2
    except (OSError,ValueError,TypeError,RecursionError,JoCamProtocolError):
        print("Gespeicherte SSCMA-Transaktion ungültig.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
