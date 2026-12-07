"""Read-only statistics for the JoMeasure demonstration CSV."""
# SPDX-License-Identifier: MIT

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean

HEADER = ["second", "channel", "value", "unit"]
DEMO = Path(__file__).with_name("synthetic_measurements.csv")


def summarize(source):
    rows = csv.reader(source, strict=True)
    if next(rows, []) != HEADER:
        raise ValueError("CSV-Kopf muss second,channel,value,unit sein.")
    channels = {}
    for number, row in enumerate(rows, start=2):
        try:
            if len(row) != 4:
                raise ValueError
            time, channel, value, unit = row
            time, value = float(time), float(value)
            if not channel.strip() or not unit.strip() or not math.isfinite(time) or time < 0 or not math.isfinite(value):
                raise ValueError
            times, values, first_unit = channels.setdefault(channel, ([], [], unit))
            if unit != first_unit or (times and time <= times[-1]):
                raise ValueError
        except ValueError:
            raise ValueError(f"CSV-Zeile {number}: Format, Einheit oder Zeitfolge ungültig.") from None
        times.append(time)
        values.append(value)
    if not channels:
        raise ValueError("CSV enthält keine Messwerte.")
    return {
        channel: {
            "unit": unit, "count": len(values), "min": min(values), "max": max(values),
            "mean": mean(values), "start_second": times[0], "end_second": times[-1],
        }
        for channel, (times, values, unit) in sorted(channels.items())
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", nargs="?", type=Path, default=DEMO)
    args = parser.parse_args()
    try:
        with args.csv_file.open(encoding="utf-8", newline="") as source:
            result = summarize(source)
    except (OSError, UnicodeError, csv.Error, ValueError) as error:
        parser.exit(2, f"JoMeasure: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
