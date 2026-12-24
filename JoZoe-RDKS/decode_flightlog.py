#!/usr/bin/env python3
"""Offline verifier/decoder for JoRDKS RX11 four-slot flash flight logs.

Format is based on the experimental JoRDKS RX11 v1 segment format.
Does not guess a vehicle maker from a TPMS protocol name.
"""
import argparse
import json
from pathlib import Path
import struct
import sys
import zlib

SEG = struct.Struct("<III")          # b"JSG1", generation, crc32(header[:8])
REC = struct.Struct("<IBBHIII")      # b"JRL1", ver, kind, len, bootId, ms, crc32
SEG_MAGIC = int.from_bytes(b"JSG1", "little")
REC_MAGIC = int.from_bytes(b"JRL1", "little")
MAX_PAYLOAD = 12288
MAX_SEGMENT_BYTES = 64 * 1024
SLOT_NAMES = {f"jrx11_{i}.bin" for i in range(4)}
KINDS = {1: "decoded", 2: "pulse_train", 3: "observation"}
PULSE_HDR = struct.Struct("<4sHHIIhHI") # tag,n,encoding,sampleRate,duration,rssi,unused,shape


def parse_raw_pulses(data):
    """Decode the lossless RX11 PR01 pulse/gap sample counts (not RF IQ)."""
    if len(data) < PULSE_HDR.size or data[:4] != b"PR01":
        raise ValueError("Pulse packet missing PR01 header")
    tag, count, encoding, rate, duration, rssi, flags, shape = PULSE_HDR.unpack_from(data)
    if not 17 <= count <= 1200 or encoding != 1:
        raise ValueError("Pulse packet header invalid")
    i = PULSE_HDR.size
    def varuint():
        nonlocal i
        value = 0
        for offset in range(0, 35, 7):
            if i >= len(data):
                raise ValueError("Incomplete pulse varuint")
            b = data[i]
            i += 1
            if offset == 28 and b & 0xf0:
                raise ValueError("Pulse varuint overflow")
            value |= (b & 0x7f) << offset
            if not b & 0x80:
                return value
        raise ValueError("Pulse varuint too long")
    pulse, gap = [], []
    for _ in range(count):
        pulse.append(varuint())
        gap.append(varuint())
    if i != len(data):
        raise ValueError("Unexpected trailing pulse bytes")
    return {"pulse_count": count, "sample_rate": rate, "duration_us": duration,
            "rssi_dbm": rssi, "shape_key": f"{shape:08x}",
            "pulse_samples": pulse, "gap_samples": gap}


def read_slot(file):
    if file.is_symlink() or not file.is_file():
        raise ValueError(f"{file}: expected regular slot file")
    with file.open("rb") as source:
        data = source.read(MAX_SEGMENT_BYTES + 1)
    if len(data) > MAX_SEGMENT_BYTES:
        raise ValueError(f"{file}: segment exceeds 64 KiB")
    if len(data) < SEG.size:
        raise ValueError(f"{file}: truncated segment header")
    magic, generation, crc = SEG.unpack_from(data)
    if magic != SEG_MAGIC or zlib.crc32(data[:8]) != crc:
        raise ValueError(f"{file}: invalid segment header or CRC")
    result = []
    i = SEG.size
    while i < len(data):
        offset = i
        if i + REC.size > len(data):
            raise ValueError(f"{file}: incomplete frame header at {i}")
        magic, version, typ, size, boot, ms, payload_crc = REC.unpack_from(data, i)
        i += REC.size
        if magic != REC_MAGIC or version != 1 or not (1 <= size <= MAX_PAYLOAD):
            raise ValueError(f"{file}: invalid frame header at {offset}")
        if i + size > len(data):
            raise ValueError(f"{file}: incomplete frame payload at {offset}")
        raw = data[i:i + size]
        i += size
        if zlib.crc32(raw) != payload_crc:
            raise ValueError(f"{file}: frame CRC mismatch at {offset}")
        item = {
            "segment_generation": generation, "segment_file": file.name,
            "offset": offset, "type": KINDS.get(typ, f"unknown-{typ}"),
            "boot_id": f"{boot:08x}", "uptime_ms": ms,
            "payload_length": size, "payload_hex": raw.hex(),
        }
        if typ in (1, 3):
            try:
                item["decoded_json"] = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass
        elif typ == 2:
            item["decoded_pulses"] = parse_raw_pulses(raw)
        result.append(item)
    return generation, result


def decode(folder):
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError(f"{folder}: expected archive directory")
    slots = []
    for path in sorted(folder.glob("jrx11_*.bin")):
        if path.name not in SLOT_NAMES:
            raise ValueError(f"{path}: unexpected slot name")
        generation, data = read_slot(path)
        slots.append((generation, path.name, data))
    slots.sort()
    all_records = []
    for gen, name, data in slots:
        all_records.extend(data)
    return slots, all_records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path, help="Folder with 0..4 jrx11_*.bin")
    parser.add_argument("--output", type=Path, default=None, help="New JSONL export path; existing files are never overwritten")
    args = parser.parse_args()
    slots, records = decode(args.folder)
    print("Segments:", [(name, gen, len(rows)) for gen, name, rows in slots])
    print("Valid records:", len(records))
    by_type = {}
    for r in records:
        by_type[r["type"]] = by_type.get(r["type"], 0) + 1
    print("Record kinds:", by_type)
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            for record in records:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
        print("Wrote:", args.output)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        print("INVALID FLIGHT LOG:", str(exc), file=sys.stderr)
        sys.exit(1)
