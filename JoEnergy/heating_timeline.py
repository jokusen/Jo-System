"""Read-only compressor timeline from the EXISTING passive LG Modbus RX journal.

No socket, polling, bus master, device configuration or persistent writer.
All times describe observation of status input bits, not proof of power draw.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from collections import deque
import argparse
import stat
import os
import re
import json
from pathlib import Path

WINDOWS = {"6h": 21600, "24h": 86400, "7d": 604800}
MAX_FILE_BYTES = 45_000_000
MAX_SEGMENTS = 6000
MAX_EVENTS = 300
MAX_LINE_BYTES = 128 * 1024
MAX_STATUS_FRAMES = 250000
GAP_SECONDS = 16
# LG HM093MR, FC02, assumed zero-based status bits 1,3,4,5.
BITS = {"water_pump": 1, "compressor": 3, "defrost": 4, "hot_water": 5}


def _files(start: int, end: int, directory: Path) -> list[Path]:
    day = datetime.fromtimestamp(start - GAP_SECONDS, timezone.utc).date()
    final = datetime.fromtimestamp(end, timezone.utc).date()
    files = []
    while day <= final:
        file = directory / f"rx_{day.isoformat()}.jsonl"
        if file.is_symlink():
            raise RuntimeError("Symlink im Mitschnitt verweigert")
        if file.exists():
            if not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
                raise RuntimeError("Mitschnitt nicht sicher lesbar")
            files.append(file)
        day += timedelta(days=1)
    return files


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Doppelter JSON-Schlüssel im Mitschnitt")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("Nicht-endliche JSON-Zahl im Mitschnitt")


def _observations(files: list[Path], start: int, end: int, heating_unit: int):
    """Recognize only the expected RX response shape, not the request address."""
    prefix = f"000000000006{heating_unit:02x}0203"
    for path in files:
        try:
            # Open an explicit regular-file copy; refuse a redirected symlink
            # even if it appeared after enumeration.
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(fd, "rb") as source:
                st = os.fstat(source.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
                    raise RuntimeError("Mitschnitt nicht sicher lesbar")
                read_bytes = 0
                while line := source.readline(MAX_LINE_BYTES + 1):
                    read_bytes += len(line)
                    if len(line) > MAX_LINE_BYTES or read_bytes > MAX_FILE_BYTES:
                        raise ValueError("Mitschnittzeile oder Datei zu groß")
                    record = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_pairs,
                                        parse_constant=_invalid_constant)
                    if not isinstance(record, dict):
                        raise ValueError("Ungültige Mitschnittzeile")
                    raw = record.get("hex")
                    if record.get("direction") != "bus_to_jostage" or not isinstance(raw, str):
                        continue
                    if not raw.lower().startswith(prefix):
                        continue
                    if (len(raw) != 24 or not re.fullmatch(r"[a-fA-F0-9]{24}", raw)
                            or ("length" in record and (type(record["length"]) is not int or record["length"] != 12))):
                        raise ValueError("Ungültiger Statusrahmen")
                    dt = datetime.fromisoformat(record["timestamp"])
                    if dt.tzinfo is None or dt.utcoffset() is None:
                        raise ValueError("Statusrahmen ohne Zeitzone")
                    stamp = dt.timestamp()
                    if not start - GAP_SECONDS <= stamp <= end:
                        continue
                    if path.name != dt.astimezone(timezone.utc).strftime("rx_%Y-%m-%d.jsonl"):
                        raise ValueError("Statusrahmen im falschen Tagesmitschnitt")
                    value = int.from_bytes(bytes.fromhex(raw[18:]), "little")
                    if value >= (1 << 17):
                        raise ValueError("Statusrahmen mit ungültigen Restbits")
                    yield stamp, {name: bool(value & (1 << bit)) for name, bit in BITS.items()}
        except OSError as exc:
            raise RuntimeError("Modbus-Archiv nicht lesbar") from exc
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError("Ungültiger Statusrahmen") from exc


def diagnostics(window: str, *, now: int, directory: Path, heating_unit: int) -> dict:
    if window not in WINDOWS:
        raise ValueError("Ungültiger Zeitraum")
    if type(heating_unit) is not int or not 1 <= heating_unit <= 247:
        raise ValueError("Explizite Modbus-Gerätenummer 1–247 erforderlich")
    if type(now) is not int:
        raise ValueError("Explizites Zeitfensterende in Unix-Sekunden erforderlich")
    end = now
    directory = Path(directory)
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("Explizites lokales Kopieverzeichnis erforderlich")
    start = end - WINDOWS[window]
    paths = _files(start, end, directory)
    durations = {name: 0.0 for name in BITS}
    counts = {name: {"start": 0, "stop": 0} for name in BITS}
    segments = []
    events = deque(maxlen=MAX_EVENTS)
    event_count = 0
    iterations = 0
    observed = 0
    coverage = 0.0
    previous = None
    last_timestamp = None
    largest_gap = None
    for stamp, flags in _observations(paths, start, end, heating_unit):
        iterations += 1
        if iterations > MAX_STATUS_FRAMES:
            raise ValueError("Zu viele Statusrahmen; kürzeren Zeitraum verwenden")
        if last_timestamp is not None and stamp <= last_timestamp:
            if stamp == last_timestamp and previous is not None and flags == previous[1]:
                continue
            raise ValueError("Widersprüchliche oder rückwärts laufende Statusrahmen")
        last_timestamp = stamp
        if stamp < start:
            previous = (stamp, flags)
            continue
        observed += 1
        if previous is not None:
            before, prior = previous
            delta = stamp - max(before, start)
            continuity = 0 < stamp - before <= GAP_SECONDS
            if not continuity:
                largest_gap = max(largest_gap or 0.0, stamp - before)
            else:
                if delta > 0:
                    coverage += delta
                    for key in BITS:
                        if prior[key]:
                            durations[key] += delta
                    segment = {"start": max(before, start),
                               "end": stamp, **prior}
                    if segments and all(segments[-1][key] == prior[key] for key in BITS) and segments[-1]["end"] == segment["start"]:
                        segments[-1]["end"] = segment["end"]
                    else:
                        segments.append(segment)
                        if len(segments) > MAX_SEGMENTS:
                            raise RuntimeError("Zu viele Zeitsegmente")
                for key in BITS:
                    if prior[key] != flags[key]:
                        edge = "start" if flags[key] else "stop"
                        counts[key][edge] += 1
                        event_count += 1
                        events.append({"at": stamp, "previous_at": before, "signal": key,
                                       "edge": edge, "quality": "observed_status_change_between_samples"})
        previous = (stamp, flags)
    return {
        "mode": "READ_ONLY_CAPTURE",
        "range": window, "start": start, "end": end,
        "source": "supplied_passive_rx_copy",
        "request_address_verified": False,
        "physical_runtime_verified": False,
        "interpretation": "assumed_lg_fc02_address0_quantity17",
        "observed_status_frames": observed,
        "status_registers": ["10002", "10004", "10005", "10006"],
        "coverage_seconds": round(coverage, 3),
        "coverage_percent": round(100 * coverage / WINDOWS[window], 1),
        "last_observed_at": last_timestamp if observed else None,
        "largest_gap_seconds": round(largest_gap, 3) if largest_gap is not None else None,
        "durations_seconds": {k: round(v, 3) if coverage > 0 else None for k, v in durations.items()},
        "transitions": counts,
        "segments": segments,
        "events": list(events),
        "events_truncated": event_count > MAX_EVENTS,
        "note": ("Bekannte LG-Statusbit-Zuordnung unter Annahme der passenden FC02-Anfrage. "
                 "Die Antwort allein beweist weder Startadresse noch Geräteidentität. "
                 "Lücken über 16 Sekunden werden nicht überbrückt; Zeitwerte sind "
                 "Schätzungen mit dem vorherigen Status innerhalb abgedeckter Intervalle, "
                 "keine physisch bestätigte Laufzeit oder elektrische Leistung."),
    }


def main():
    parser = argparse.ArgumentParser(description="Lokale Kopie eines passiven Modbus-RX-Mitschnitts auswerten")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--window", choices=WINDOWS, default="24h")
    parser.add_argument("--as-of", type=int, required=True, help="Unix-Sekunden am Fensterende")
    parser.add_argument("--heating-unit", type=int, required=True)
    args = parser.parse_args()
    try:
        report = diagnostics(args.window, now=args.as_of, directory=args.directory, heating_unit=args.heating_unit)
        print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
    except (ValueError, RuntimeError, OSError, OverflowError) as exc:
        parser.exit(2, f"Mitschnitt nicht ausgewertet: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
