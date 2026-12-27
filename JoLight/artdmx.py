"""Art-Net ArtDmx packet codec, extracted from JoLight's packet builder.

No socket, device discovery, output transport or live fixture state.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
import stat
import struct
import sys

from .outputs import frame_bytes

ARTNET_PORT = 6454
ARTNET_ID = b"Art-Net\x00"
OP_DMX = 0x5000
PROTOCOL_VERSION = 14
HEADER_LENGTH = 18
MAX_PACKET = HEADER_LENGTH + 512


def _integer(value: int, maximum: int, name: str) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be an integer in 0..{maximum}")
    return value


def build_packet(dmx: bytes | bytearray, universe: int = 0, sequence: int = 1) -> bytes:
    """Encode one packet; zero-pad short/odd payloads as the original builder did.

    The universe is the zero-based Art-Net port-address, not a one-based patch
    universe. Sequence 0 is valid and disables sequencing.
    """
    universe = _integer(universe, 0x7FFF, "universe")
    sequence = _integer(sequence, 255, "sequence")
    data = frame_bytes(dmx)
    if len(data) < 2:
        data = data.ljust(2, b"\x00")
    if len(data) % 2:
        data += b"\x00"
    length = len(data)
    header = (
        ARTNET_ID
        + struct.pack("<H", OP_DMX)
        + struct.pack(">H", PROTOCOL_VERSION)
        + bytes((sequence, 0))
        + struct.pack("<H", universe)
        + struct.pack(">H", length)
    )
    return header + data


@dataclass(frozen=True)
class ArtDmxPacket:
    universe: int
    sequence: int
    physical: int
    data: bytes

    def summary(self) -> dict:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "port_address": self.universe,
            "sequence": self.sequence,
            "physical": self.physical,
            "channels": len(self.data),
            "hardware_output": False,
        }


def decode_packet(packet: bytes | bytearray) -> ArtDmxPacket:
    """Validate a single complete version-14 ArtDmx datagram, not a capture file."""
    if type(packet) not in (bytes, bytearray):
        raise TypeError("packet must be bytes or bytearray")
    if not HEADER_LENGTH + 2 <= len(packet) <= MAX_PACKET:
        raise ValueError("invalid packet size")
    raw = bytes(packet)
    if raw[:8] != ARTNET_ID or struct.unpack_from("<H", raw, 8)[0] != OP_DMX:
        raise ValueError("not an ArtDmx packet")
    if struct.unpack_from(">H", raw, 10)[0] != PROTOCOL_VERSION:
        raise ValueError("unsupported revision")
    universe = struct.unpack_from("<H", raw, 14)[0]
    length = struct.unpack_from(">H", raw, 16)[0]
    if universe > 0x7FFF or not 2 <= length <= 512 or length % 2:
        raise ValueError("invalid port-address or payload length")
    if len(raw) != HEADER_LENGTH + length:
        raise ValueError("declared payload length differs from datagram")
    return ArtDmxPacket(universe, raw[12], raw[13], raw[HEADER_LENGTH:])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect one saved raw ArtDmx datagram; no network")
    parser.add_argument("packet")
    args = parser.parse_args(argv)
    try:
        # This is an explicitly selected file, not a live stream or device.
        fd = os.open(args.packet, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("expected a regular file")
            packet = decode_packet(stream.read(MAX_PACKET + 1))
        print(json.dumps(packet.summary(), sort_keys=True))
    except (OSError, ValueError, TypeError):
        print("Invalid or unavailable ArtDmx datagram", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
