"""Sony stock live-view packet parser for explicitly supplied saved bytes.

Adapted from JoLight's Sony PlayMemories/Camera Remote API stream reader.
No camera discovery, network, device commands or image decoding.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import stat
import struct
import sys
from typing import BinaryIO

LIVEVIEW_START_CODE = 0x24356879
MAX_PAYLOAD = 8 * 1024 * 1024
MAX_CAPTURE = 128 * 1024 * 1024
MAX_PACKETS = 4096


class SonyCameraError(RuntimeError):
    pass


@dataclass(frozen=True)
class LiveviewPacket:
    kind: int
    sequence: int
    timestamp: int
    jpeg: bytes | None
    frame_info_count: int | None
    encoded_bytes: int


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    """Original exact-read loop with allocation and short-read checks."""
    if type(size) is not int or not 0<=size<=MAX_PAYLOAD:
        raise SonyCameraError("Sony-Liveview: Größenlimit überschritten")
    chunks=bytearray()
    while len(chunks)<size:
        remaining=size-len(chunks)
        block=stream.read(min(remaining,65536))
        if not isinstance(block,bytes) or not block or len(block)>remaining:
            raise SonyCameraError("Sony-Liveview wurde unerwartet beendet")
        chunks.extend(block)
    return bytes(chunks)


def read_packet(stream: BinaryIO) -> LiveviewPacket | None:
    """Read one bounded packet; None means clean EOF at a packet boundary."""
    first=stream.read(1)
    if first==b"":
        return None
    if not isinstance(first,bytes) or len(first)!=1:
        raise SonyCameraError("Ungültiger Sony-Liveview-Header")
    common=first+_read_exact(stream,7)
    start,kind,sequence,timestamp=struct.unpack("!BBHI",common)
    if start!=0xff:
        raise SonyCameraError("Ungültiger Sony-Liveview-Header")
    header=_read_exact(stream,128)
    if struct.unpack_from("!I",header,0)[0]!=LIVEVIEW_START_CODE:
        raise SonyCameraError("Ungültiger Sony-Liveview-Payload-Header")
    payload_size=int.from_bytes(header[4:7],"big")
    padding_size=int(header[7])
    jpeg=None
    count=None
    if kind==0x01:
        payload=_read_exact(stream,payload_size)
        if len(payload)<4 or not payload.startswith(b"\xff\xd8") or not payload.endswith(b"\xff\xd9"):
            raise SonyCameraError("Sony-Liveview: JPEG-Marker fehlen")
        jpeg=payload
        actual_size=payload_size
    elif kind==0x02:
        # Original stock reader derives frame-info size from count * size.
        count,frame_size=struct.unpack_from("!HH",header,10)
        actual_size=count*frame_size
        if payload_size not in (0,actual_size) or (count and not frame_size):
            raise SonyCameraError("Widersprüchliche Sony-Frame-Info-Größe")
        _read_exact(stream,actual_size)
    else:
        raise SonyCameraError("Nicht unterstützter Sony-Liveview-Pakettyp")
    if padding_size:
        _read_exact(stream,padding_size)
    return LiveviewPacket(kind,sequence,timestamp,jpeg,count,136+actual_size+padding_size)


def _read_liveview_packet(stream: BinaryIO) -> bytes | None:
    """Original interface: JPEG or None for a frame-info packet.

    A clean EOF is explicitly raised, as in the original stream adapter.
    """
    packet=read_packet(stream)
    if packet is None:
        raise EOFError("Sony-Liveview wurde beendet")
    return packet.jpeg


def inspect_capture(stream: BinaryIO) -> dict:
    """Summarize bounded saved stream structure; never export image bytes."""
    packets=images=infos=jpeg_bytes=total=discontinuities=0
    previous=None
    while True:
        packet=read_packet(stream)
        if packet is None:
            break
        packets+=1
        total+=packet.encoded_bytes
        if packets>MAX_PACKETS or total>MAX_CAPTURE:
            raise SonyCameraError("Sony-Liveview: Aufzeichnung überschreitet Größenlimit")
        if previous is not None and packet.sequence!=(previous+1)%65536:
            discontinuities+=1
        previous=packet.sequence
        if packet.jpeg is not None:
            images+=1
            jpeg_bytes+=len(packet.jpeg)
        else:
            infos+=1
    return {"packets":packets,"jpeg_packets":images,"frame_info_packets":infos,
            "jpeg_marker_bytes":jpeg_bytes,"encoded_bytes":total,
            "sequence_discontinuities":discontinuities,"has_jpeg":images>0,
            "images_decoded":False,"live_capture_verified":False,
            "physical_sample_time_verified":False}


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture",type=Path)
    args=parser.parse_args(argv)
    try:
        info=args.capture.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_CAPTURE:
            raise SonyCameraError("Keine zulässige Aufzeichnungsdatei")
        with args.capture.open("rb") as stream:
            report=inspect_capture(stream)
        if report["encoded_bytes"]!=info.st_size:
            raise SonyCameraError("Aufzeichnungsgröße stimmt nicht überein")
        print(json.dumps(report,allow_nan=False))
        return 0 if report["has_jpeg"] else 2
    except (OSError,SonyCameraError):
        print("Gespeicherter Sony-Liveview-Stream ungültig.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
