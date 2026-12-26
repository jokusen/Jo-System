"""Parse explicitly supplied saved SSCMA events and JPEG markers offline.

Adapted from JoCam's original observation-only protocol adapter. No serial
transport, camera command, network connection or camera identity assertion.
"""
from __future__ import annotations

import argparse
import base64
import binascii
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import stat
import sys
from typing import Any

MAX_JSON_BYTES = 2_900_000
MAX_BASE64_BYTES = 2_800_000
MAX_JPEG_BYTES = 2_000_000
MAX_JPEG_ZERO_PADDING = 256


class JoCamError(RuntimeError):
    pass


class JoCamProtocolError(JoCamError):
    pass


@dataclass(frozen=True)
class SSCMAEvent:
    type: int
    name: str
    code: int
    data: Any
    receive_monotonic_ns: int | None


def _unique_pairs(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _invalid_constant(_: str):
    raise ValueError("nonfinite JSON value")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite JSON value")
    return number


def _parse_event(raw: bytes | str, received_ns: int | None = None) -> SSCMAEvent:
    try:
        encoded = raw.encode("utf-8") if isinstance(raw,str) else raw
        if not isinstance(encoded,bytes) or len(encoded)>MAX_JSON_BYTES:
            raise ValueError("invalid event size")
        doc = json.loads(encoded.decode("utf-8"),object_pairs_hook=_unique_pairs,
                         parse_constant=_invalid_constant,parse_float=_finite_float)
    except (ValueError,RecursionError) as exc:
        raise JoCamProtocolError("Ungültiges SSCMA JSON") from exc
    if not isinstance(doc,dict) or not all(k in doc for k in ("type","name","code","data")):
        raise JoCamProtocolError("Unvollständiges SSCMA Event")
    event_type,code,name = doc["type"],doc["code"],doc["name"]
    if (type(event_type) is not int or not 0<=event_type<=255 or
            type(code) is not int or not -(2**31)<=code<2**31 or
            not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9_+@?=.-]{1,128}",name)):
        raise JoCamProtocolError("Ungültiger SSCMA Event-Typ/Code/Name")
    if received_ns is not None and (type(received_ns) is not int or not 0<=received_ns<2**63):
        raise JoCamProtocolError("Ungültige Empfangszeit")
    return SSCMAEvent(event_type,name,code,doc["data"],received_ns)


def _decode_jpeg(value: Any) -> bytes:
    """Check original marker/padding contract, not image decodability."""
    if not isinstance(value,str):
        raise JoCamProtocolError("SSCMA-Antwort enthält kein JPEG")
    if len(value)>MAX_BASE64_BYTES:
        raise JoCamProtocolError("Base64-Bild überschreitet Größenlimit")
    try:
        data=base64.b64decode(value.encode("ascii"),validate=True)
    except (ValueError,binascii.Error) as exc:
        raise JoCamProtocolError("Ungültige oder abgeschnittene Base64-Bilddaten") from exc
    if len(data)>MAX_JPEG_BYTES:
        raise JoCamProtocolError("JPEG überschreitet Größenlimit")
    if not data.startswith(b"\xff\xd8"):
        raise JoCamProtocolError("JPEG beginnt nicht mit SOI")
    eoi=data.rfind(b"\xff\xd9")
    if eoi<2:
        raise JoCamProtocolError("JPEG enthält kein EOI")
    trailing=data[eoi+2:]
    if len(trailing)>MAX_JPEG_ZERO_PADDING:
        raise JoCamProtocolError("JPEG-Nullpadding überschreitet Größenlimit")
    if trailing.strip(b"\x00"):
        raise JoCamProtocolError("Nicht-Null-Daten nach JPEG-EOI")
    return data[:eoi+2]


def inspect_event(event: SSCMAEvent) -> dict[str,Any]:
    """Report only structural evidence, never image bytes or arbitrary fields."""
    has_image=isinstance(event.data,dict) and "image" in event.data
    markers=None
    length=None
    if has_image:
        try:
            data=_decode_jpeg(event.data["image"])
        except JoCamProtocolError:
            markers=False
        else:
            markers=True
            length=len(data)
    return {"event_type":event.type,"reported_code":event.code,
            "reported_success":event.code==0,"image_present":has_image,
            "jpeg_markers_valid":markers,"jpeg_marker_bytes":length,
            "image_decoded":False,"device_identity_verified":False,
            "live_capture_verified":False}


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture",type=Path)
    args=parser.parse_args(argv)
    try:
        if not stat.S_ISREG(args.capture.lstat().st_mode):
            raise ValueError("not a regular file")
        with args.capture.open("rb") as stream:
            raw=stream.read(MAX_JSON_BYTES+1)
        report=inspect_event(_parse_event(raw))
        print(json.dumps(report,allow_nan=False))
        return 2 if report["jpeg_markers_valid"] is False or not report["reported_success"] else 0
    except (OSError,ValueError,JoCamProtocolError):
        print("Gespeichertes SSCMA-Ereignis ungültig.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
