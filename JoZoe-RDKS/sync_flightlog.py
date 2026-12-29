#!/usr/bin/env python3
"""One-shot read-only RX11/RX12/RX13 flight-log export to a new local snapshot directory.

Adapted from the experimental RX11 host sync. Uses only GET /flightlog/manifest
and GET /flightlog/slot with the generation and size from that manifest.
No receiver deletion, firmware update, or background polling.
"""
import argparse
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from decode_flightlog import MAX_SEGMENT_BYTES, MAX_DIAG_BYTES, SEG, read_slot, stream_ok

MAX_MANIFEST = 16 * 1024
TIMEOUT = 8


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def origin_url(value):
    if not value or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("An explicit HTTP(S) receiver origin is required")
    parts = urllib.parse.urlsplit(value)
    if (parts.scheme not in ("http", "https") or not parts.hostname
            or parts.username is not None or parts.password is not None
            or parts.path not in ("", "/") or parts.query or parts.fragment
            or "?" in value or "#" in value or "\\" in value):
        raise ValueError("Use only an HTTP(S) receiver origin, without credentials or path")
    # Accessing port also rejects malformed or out-of-range values.
    _ = parts.port
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def retrieve(opener, url, limit):
    request = urllib.request.Request(url, method="GET", headers={"Cache-Control": "no-store"})
    with opener.open(request, timeout=TIMEOUT) as reply:
        if reply.status != 200:
            raise RuntimeError(f"Unexpected HTTP status {reply.status}")
        data = reply.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Response exceeds the allowed size")
    return data


def manifest_snapshot(opener, base):
    raw = retrieve(opener, base + "/flightlog/manifest", MAX_MANIFEST)
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or manifest.get("format") not in ("jrx11-v1", "jrx12-v1"):
        raise ValueError("Unexpected flightlog manifest format")
    fmt = manifest["format"]
    max_slots = 5 if fmt == "jrx12-v1" else 4
    slots = manifest.get("slots")
    if not isinstance(slots, list) or len(slots) > max_slots:
        raise ValueError("Invalid manifest slot list")
    boot_id = manifest.get("boot_id")
    if "boot_id" in manifest and (not isinstance(boot_id, str)
                                  or not 1 <= len(boot_id) <= 8
                                  or any(c not in "0123456789abcdefABCDEF" for c in boot_id)):
        raise ValueError("Invalid manifest boot ID")
    entries = {}
    for entry in slots:
        if not isinstance(entry, dict):
            raise ValueError("Invalid manifest slot entry")
        slot, generation, size = (entry.get(k) for k in ("slot", "generation", "size"))
        if type(slot) is not int or not 0 <= slot < max_slots or slot in entries:
            raise ValueError("Invalid or duplicate slot index")
        if type(generation) is not int or not 1 <= generation <= 0xFFFFFFFF:
            raise ValueError("Invalid segment generation")
        cap = MAX_DIAG_BYTES if fmt == 'jrx12-v1' and slot >= 3 else MAX_SEGMENT_BYTES
        if type(size) is not int or not SEG.size <= size <= cap:
            raise ValueError("Invalid segment size")
        entries[slot] = (generation, size)
    return fmt, boot_id, entries


def write_new_file(path, data):
    # Exclusive creation, private permissions on POSIX, no existing-file replacement.
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def sync_once(base, dest):
    """Fetch at most five verified prefixes from the initial manifest.

    The destination must be a new directory below a trusted existing local
    parent. A successful snapshot.json is written last. On local write failure
    the newly created incomplete directory is retained, never silently replaced.
    """
    base = origin_url(base)
    dest = Path(dest)
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Snapshot destination already exists")
    if not dest.parent.is_dir():
        raise ValueError("Snapshot parent must be an existing directory")
    # Never follow redirects or implicitly route private receiver data via proxies.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    fmt, boot_id, slots = manifest_snapshot(opener, base)
    buffers = {}
    receipt_slots = []
    # Validate raw bytes with the already-published decoder before creating output.
    with tempfile.TemporaryDirectory(prefix="rx11-check-", dir=dest.parent) as scratch:
        for slot, (generation, size) in sorted(slots.items()):
            query = urllib.parse.urlencode({"i": slot, "generation": generation, "size": size})
            data = retrieve(opener, base + "/flightlog/slot?" + query, size)
            if len(data) != size:
                raise ValueError("Incomplete segment response")
            stream = "legacy" if fmt == "jrx11-v1" else ("sensor" if slot < 3 else "diagnostic")
            name = (f"jrx11_{slot}.bin" if stream == "legacy" else
                    f"jrx12_sensor_{slot}.bin" if stream == "sensor" else
                    f"jrx12_diag_{slot-3}.bin")
            temp = Path(scratch) / name
            write_new_file(temp, data)
            saved_generation, rows = read_slot(temp, max_bytes=MAX_DIAG_BYTES if stream == "diagnostic" else MAX_SEGMENT_BYTES)
            if not stream_ok(stream, rows):
                raise ValueError("Unexpected record type in RX12 stream")
            if saved_generation != generation:
                raise ValueError("Segment generation changed")
            buffers[name] = data
            receipt_slots.append({"slot": slot, "generation": generation, "size": size,
                                  "records": len(rows), "sha256": hashlib.sha256(data).hexdigest()})
        # Same-generation growth is normal: the firmware serves the requested
        # prefix. Rotation, truncation or known boot change is not accepted.
        later_fmt, later_boot, later_slots = manifest_snapshot(opener, base)
        if fmt != later_fmt:
            raise ValueError("Receiver format changed during download")
        if boot_id != later_boot:
            raise ValueError("Receiver boot changed during download")
        for slot, (generation, size) in slots.items():
            current = later_slots.get(slot)
            if current is None or current[0] != generation or current[1] < size:
                raise ValueError("Snapshot slot rotated or shrank during download")
    dest.mkdir(mode=0o700, exist_ok=False)
    for name, data in buffers.items():
        write_new_file(dest / name, data)
    receipt = {"format": "jrx11-host-snapshot-v1" if fmt == "jrx11-v1" else "jrx12-host-snapshot-v1", "segments_saved": len(buffers),
               "slots": receipt_slots}
    write_new_file(dest / "snapshot.json", (json.dumps(receipt, indent=2) + "\n").encode())
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Explicit trusted HTTP(S) receiver origin")
    parser.add_argument("--dest", required=True, type=Path, help="New private local directory")
    args = parser.parse_args(argv)
    try:
        result = sync_once(args.url, args.dest)
    except (OSError, ValueError, RuntimeError, HTTPException) as exc:
        # Do not log a receiver URL, payload, device identity or credentials.
        print(f"RX11 export failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps({"segments_saved": result["segments_saved"],
                      "records": sum(slot["records"] for slot in result["slots"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
