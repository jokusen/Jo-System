"""Read-only 5-minute net-load profile, strictly from observed intervals."""
from __future__ import annotations

import math
import statistics
from datetime import datetime, timezone


from .energy_analytics import prepare_window, valid_power, crosses_cutover


def analyze_load(samples, start: datetime, end: datetime, *,
                 max_gap_seconds: float = 60.0, cutovers=()) -> dict:
    """Summarize 5-min grid-net-power. Never infer device usage or bridge gaps.

    A bucket must cover >=80% of its 300 seconds *and* have no explicitly
    invalid reading, out-of-order point, calibration cutover or known outage.
    Grid export (negative watts) is preserved, never relabeled as idle use.
    """
    samples, start, end, cutovers = prepare_window(samples, start, end, max_gap_seconds, cutovers)
    begin = start.timestamp()
    finish = end.timestamp()
    first_bucket = math.ceil(begin / 300) * 300
    buckets = {
        t: {"ws": 0.0, "seconds": 0.0, "tainted": False}
        for t in range(first_bucket, math.floor((finish - 300) / 300) * 300 + 1, 300)
    }
    previous_observed = None
    previous = None
    previous_w = None
    valid_samples = 0
    invalid_count = 0
    gap_count = 0
    cutovers_ts = sorted(t.timestamp() for t in cutovers)
    # A known calibration change invalidates its UTC bucket even when
    # no consecutive observed samples straddle the change.
    for cut in cutovers_ts:
        bucket = math.floor(cut / 300) * 300
        if bucket in buckets:
            buckets[bucket]["tainted"] = True

    def taint_between(a, b):
        lower, upper = min(a, b), max(a, b)
        if lower == upper:
            lower -= 0.001
            upper += 0.001
        cursor = int(math.floor(lower / 300) * 300)
        while cursor < upper:
            if cursor in buckets:
                buckets[cursor]["tainted"] = True
            cursor += 300

    for stamp, watts in samples:
        t = stamp.timestamp()
        if t < begin or t > finish:
            continue
        # Retain observation chronology even when the power reading is invalid.
        # A long known gap taints every overlapped bucket on either side.
        long_gap = previous_observed is not None and t - previous_observed > max_gap_seconds
        if long_gap:
            gap_count += 1
            taint_between(previous_observed, t)
        previous_observed = t
        if not valid_power(watts):
            invalid_count += 1
            taint_between(t, t)
            previous = previous_w = None
            continue
        valid_samples += 1
        value = float(watts)
        if previous is not None:
            delta = t - previous
            crosses = crosses_cutover(cutovers_ts, previous, t)
            if delta <= 0 or delta > max_gap_seconds or crosses:
                if not long_gap:
                    gap_count += 1
                    taint_between(previous, t)
            else:
                point = previous
                while point < t:
                    bucket = int(math.floor(point / 300) * 300)
                    stop = min(t, bucket + 300)
                    if bucket in buckets:
                        ratio_start = (point - previous) / delta
                        ratio_end = (stop - previous) / delta
                        w0 = previous_w + (value - previous_w) * ratio_start
                        w1 = previous_w + (value - previous_w) * ratio_end
                        seconds = stop - point
                        buckets[bucket]["ws"] += (w0 + w1) * seconds / 2
                        buckets[bucket]["seconds"] += seconds
                    point = stop
        previous = t
        previous_w = value

    valid_bins = [
        (timestamp, item["ws"] / item["seconds"])
        for timestamp, item in sorted(buckets.items())
        if not item["tainted"] and item["seconds"] >= 240
    ]
    clean_coverage = sum(
        item["seconds"] for item in buckets.values() if not item["tainted"]
    )
    total_seconds = (finish - begin)
    values = [watts for _, watts in valid_bins]
    if values:
        low = round(min(values), 1)
        high = round(max(values), 1)
        median = round(statistics.median(values), 1)
    else:
        low = high = median = None

    peaks = []
    if len(values) >= 6:
        threshold = max(1500.0, 2.5 * max(0.0, median))
        for at, power in sorted(valid_bins, key=lambda pair: pair[1], reverse=True):
            if power <= threshold:
                break
            if any(abs(at - entry["start_epoch"]) < 900 for entry in peaks):
                continue
            peaks.append({"start_epoch": at, "power_w": round(power, 1)})
            if len(peaks) == 3:
                break
    for peak in peaks:
        peak["start"] = datetime.fromtimestamp(
            peak.pop("start_epoch"), timezone.utc
        ).isoformat()

    return {
        "from": start.astimezone(timezone.utc).isoformat(),
        "to": end.astimezone(timezone.utc).isoformat(),
        "valid_5min_buckets": len(valid_bins),
        "possible_5min_buckets": len(buckets),
        "coverage_percent": round(100 * clean_coverage / total_seconds, 1),
        "observed_minutes": round(clean_coverage / 60, 1),
        "max_5min_w": high,
        "min_5min_w": low,
        "median_5min_w": median,
        "peak_events": peaks,
        "invalid_sample_count": invalid_count,
        "gap_count": gap_count,
        "method": "observed_grid_net_power_5min",
        "billing_grade": False,
        "read_only": True,
    }
