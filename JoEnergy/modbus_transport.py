# SPDX-License-Identifier: EUPL-1.2
"""Offline forensic assessment of captured MBAP network framing.

Optional explicit local binary configuration copies are compared structurally;
no contents, paths or captured frame bytes are emitted. No device I/O.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import stat
import statistics
import struct

from .modbus_timing import classify, parse_messages, write_new

MAX_CONFIG_BYTES=1024*1024
BAUD=9600


def summarize_ms(samples):
    if not samples:
        return {"count":0}
    values=sorted(samples)
    return {"count":len(values),"median_ms":round(1000*statistics.median(values),3),
            "p05_ms":round(1000*values[int((len(values)-1)*0.05)],3),
            "p95_ms":round(1000*values[int((len(values)-1)*0.95)],3)}


def _bounded_binary(path):
    path=Path(path)
    before=path.lstat()
    def identity(info):
        return info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_mtime_ns,info.st_ctime_ns
    if not stat.S_ISREG(before.st_mode) or before.st_size>MAX_CONFIG_BYTES:
        raise ValueError("Invalid local configuration copy")
    flags=os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)|getattr(os,"O_BINARY",0)
    with os.fdopen(os.open(path,flags),"rb") as handle:
        if identity(os.fstat(handle.fileno()))!=identity(before):
            raise ValueError("Configuration changed")
        raw=handle.read(before.st_size+1)
        if len(raw)!=before.st_size or identity(os.fstat(handle.fileno()))!=identity(before):
            raise ValueError("Configuration changed")
    if identity(path.lstat())!=identity(before):
        raise ValueError("Configuration changed")
    return raw


def summarize_configs(paths=None):
    """Compare two explicit snapshots; metadata only, never raw values."""
    if paths is None:
        return {"comparison_available":False,"reason":"No configuration copies selected"}
    if type(paths) not in (tuple,list) or len(paths)!=2:
        raise ValueError("Select exactly two configuration copies")
    try:
        a,b=(_bounded_binary(path) for path in paths)
    except (OSError,ValueError):
        return {"comparison_available":False,"reason":"Configuration copies unavailable or unsafe"}
    deltas=[i for i in range(min(len(a),len(b))) if a[i]!=b[i]]
    return {"comparison_available":True,"sizes_bytes":[len(a),len(b)],
            "differing_byte_count":len(deltas)+abs(len(a)-len(b)),
            "differing_offsets":deltas[:12],"does_not_prove_current_converter_setting":True}


def audit(frames,*,config_paths=None,baud=BAUD):
    if type(baud) is not int or not 1<=baud<=1000000:
        raise ValueError("Invalid hypothetical serial baud")
    count=matches=bad_proto=invalid_mbap=ambiguous=orphans=0
    id_counts=Counter();p_counts=Counter();unit_counts=Counter();rtt=defaultdict(list)
    for event in classify(frames):
        count+=1
        msg=event.frame
        if len(msg)>=8:
            tx,proto,length=struct.unpack_from(">HHH",msg)
            id_counts[tx]+=1;p_counts[proto]+=1
            if proto!=0:
                bad_proto+=1
        if event.kind=="invalid":
            invalid_mbap+=1
            continue
        unit_counts[msg[6]]+=1
        ambiguous+=event.kind=="ambiguous";orphans+=event.kind=="orphan"
        if event.kind=="reply" and event.wait is not None and 0<=event.wait<=2:
            unit,fc,_,_=event.query
            rtt[(unit,fc,len(msg))].append(event.wait)
            matches+=1
    timing=[]
    for (unit,fc,length),values in sorted(rtt.items()):
        if len(values)<5:
            continue
        summary=summarize_ms(values)
        serial_ms=round(length*10/baud*1000,3)
        timing.append({"unit":unit,"fc":fc,"tcp_frame_bytes":length,**summary,
                       "hypothetical_tcp_byte_count_serial_ms":serial_ms,
                       "median_minus_hypothetical_ms":round(summary["median_ms"]-serial_ms,3)})
    return {"generated_utc":datetime.now(timezone.utc).isoformat(),
            "mode":"OFFLINE CAPTURE AUDIT ONLY – no network/device access",
            "total_frames":count,"invalid_mbap":invalid_mbap,
            "all_mbap_protocol_zero":bool(count) and bad_proto==0 and invalid_mbap==0,
            "all_transaction_ids_zero":bool(count) and invalid_mbap==0 and len(id_counts)==1 and 0 in id_counts,
            "transaction_id_top":id_counts.most_common(5),"protocol_top":p_counts.most_common(5),
            "units":dict(unit_counts),"paired_read_replies":matches,"ambiguous_frames":ambiguous,
            "orphan_frames":orphans,"response_length_timing_samples":timing,
            "hypothetical_serial_baud":baud,
            "historical_config_snapshots":summarize_configs(config_paths),
            "real_rs485_bytes_verified":False,
            "current_gateway_conversion_readback_verified":False,
            "modbus_tcp_to_rtu_conversion_occurred_while_capture":None,
            "reason":"TCP receive-only data proves candidate MBAP network framing, not which bytes were on RS485.",
            "allowed_live_reads":False}


def render_markdown(r):
    lines=["# Passiver Modbus-TCP-/RS485-Transportbeweis","",
           "Rein offline; kein Zugriff auf Gateway oder reale RS485-Geräte.",
           f'- Eingelesene Rahmeneinträge: {r["total_frames"]}; ungültig: {r["invalid_mbap"]}.',
           f'- Protokoll-ID stets 0: {r["all_mbap_protocol_zero"]}; Transaktions-ID stets 0: {r["all_transaction_ids_zero"]}.',
           f'- Eindeutig plausibel gepaarte Antworten (≤2 s): {r["paired_read_replies"]}; mehrdeutig: {r["ambiguous_frames"]}.',
           "- Netzwerkframing und Empfangszeiten sind kein RS485-Bytes- oder Master-Beweis.","",
           "## Hypothetischer serieller Vergleich",
           f"Reine Rechnung mit TCP-Bytezahl und {r['hypothetical_serial_baud']} Baud/8N1; "
           "nicht als tatsächliche serielle Rahmendauer interpretieren.",
           "| Unit | FC | Antwort im TCP [B] | n | Median | hypothetisch |",
           "|---:|---:|---:|---:|---:|---:|"]
    for t in r["response_length_timing_samples"]:
        lines.append(f'| {t["unit"]} | {t["fc"]} | {t["tcp_frame_bytes"]} | {t["count"]} | '
                     f'{t["median_ms"]} ms | {t["hypothetical_tcp_byte_count_serial_ms"]} ms |')
    h=r["historical_config_snapshots"]
    lines += ["","## Historische Konfigurationskopien (falls explizit gewählt)",
              f'- Unterschiedliche Bytes: {h.get("differing_byte_count","unbekannt")}; '
              f'Offsets: {h.get("differing_offsets","unbekannt")}.',
              "Historische Binärkopien beweisen keinen aktuellen Gateway-Modus.","",
              "**KEINE eigenen Modbus-Leseanfragen oder Schreibbefehle. Kein zweiter Master.**",""]
    return "\n".join(lines)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture",type=Path,required=True)
    p.add_argument("--config",type=Path,nargs=2)
    p.add_argument("--hypothetical-baud",type=int,default=BAUD)
    p.add_argument("--output-json",type=Path)
    p.add_argument("--output-md",type=Path)
    args=p.parse_args(argv)
    result=audit(parse_messages(args.capture,with_session=True),config_paths=args.config,baud=args.hypothetical_baud)
    write_new(args.output_json,json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    write_new(args.output_md,render_markdown(result))
    print("Frames",result["total_frames"],"paired",result["paired_read_replies"],
          "ambiguous",result["ambiguous_frames"])
    return 0


if __name__=="__main__":
    raise SystemExit(main())
