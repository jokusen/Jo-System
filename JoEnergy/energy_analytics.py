"""Pure, read-only JoEnergy analytics. No meter/network/hardware access."""
from __future__ import annotations

import bisect
from functools import lru_cache
from datetime import datetime, timezone


@lru_cache(maxsize=256)
def parse_utc(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("Calibration timestamp needs an explicit UTC offset")
    return timestamp.astimezone(timezone.utc)


MAX_SAMPLES = 500_000
MAX_CUTOVERS = 4096
MAX_WINDOW_SECONDS = 31 * 86400
MAX_ABS_WATTS = 1_000_000_000


def _utc(stamp):
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError("timestamp needs explicit timezone")
    try:
        return stamp.astimezone(timezone.utc)
    except (OverflowError, OSError) as exc:
        raise ValueError("invalid timestamp") from exc


def valid_power(value):
    # Numeric bounds before conversion also protect against huge Python integers.
    return type(value) in (int, float) and -MAX_ABS_WATTS <= value <= MAX_ABS_WATTS


def _prepare_window(samples, start, end, max_gap_seconds, cutovers, upper_gap):
    start, end = _utc(start), _utc(end)
    if not 0 < (end - start).total_seconds() <= MAX_WINDOW_SECONDS:
        raise ValueError("invalid analysis interval")
    if type(max_gap_seconds) not in (int, float) or not 1 <= max_gap_seconds <= upper_gap:
        raise ValueError("invalid gap threshold")
    rows = []
    previous = None
    for i, (stamp, watts) in enumerate(samples):
        if i >= MAX_SAMPLES:
            raise ValueError("too many samples")
        stamp = _utc(stamp)
        if previous is not None and stamp <= previous:
            # Partial restart at an earlier time can count interval overlap twice.
            raise ValueError("samples must be strictly chronological")
        previous = stamp
        if start <= stamp <= end:
            rows.append((stamp, watts))
    changes = []
    for i, stamp in enumerate(cutovers):
        if i >= MAX_CUTOVERS:
            raise ValueError("too many cutovers")
        stamp = _utc(stamp)
        if changes and stamp <= changes[-1]:
            raise ValueError("cutovers must be strictly chronological")
        changes.append(stamp)
    return rows, start, end, changes


def prepare_window(samples, start, end, max_gap_seconds, cutovers):
    return _prepare_window(samples, start, end, max_gap_seconds, cutovers, 300)


def crosses_cutover(cutovers, previous, current):
    i = bisect.bisect_right(cutovers, previous)
    return i < len(cutovers) and cutovers[i] <= current


def signed_trapezoids(w0: float, w1: float, seconds: float) -> tuple[float, float]:
    """Positive/negative Wh for linearly interpolated, phase-netted watts.

    A sign change splits at the zero crossing, avoiding fictitious
    cancellations of an import interval against an export interval.
    """
    if (not valid_power(w0) or not valid_power(w1)
            or type(seconds) not in (int, float) or not 0 <= seconds <= 300):
        raise ValueError("invalid signed interval")
    return _signed_trapezoids(w0,w1,seconds)


def _signed_trapezoids(w0,w1,seconds):
    if w0 >= 0 and w1 >= 0:
        return ((w0 + w1) * seconds / 7200.0, 0.0)
    if w0 <= 0 and w1 <= 0:
        return (0.0, -(w0 + w1) * seconds / 7200.0)
    crossing = abs(w0) / (abs(w0) + abs(w1))
    first_seconds = seconds * crossing
    last_seconds = seconds - first_seconds
    if w0 > 0:
        return (w0 * first_seconds / 7200.0, -w1 * last_seconds / 7200.0)
    return (w1 * last_seconds / 7200.0, -w0 * first_seconds / 7200.0)


def integrate_grid(samples, start: datetime, end: datetime, *, max_gap_seconds: float = 60.0, cutovers=()) -> dict:
    """Estimate a saldierende grid meter from adjacent net power samples.

    Samples are UTC-aware datetime / corrected total W pairs. The estimate
    covers only measured intervals; gaps are deliberately NOT extrapolated.
    No counter difference is presented as a billing-grade meter reading.
    """
    return _integrate_power(samples,start,end,max_gap_seconds,cutovers,300,valid_power)


def integrate_pv(samples, start: datetime, end: datetime, *, max_gap_seconds=60.0, cutovers=()):
    """Estimate independently supplied nonnegative inverter AC power only.

    Longer assumed interpolation intervals are opt-in specifically for PV;
    the grid-power contract and limits remain unchanged.
    """
    def valid_pv(watts):
        return type(watts) in (int,float) and 0<=watts<=100000
    result = _integrate_power(samples,start,end,max_gap_seconds,cutovers,1200,valid_pv,round_energy=False)
    result["method"]="sampled_pv_ac_generation"
    return result


def _integrate_power(samples,start,end,max_gap_seconds,cutovers,upper_gap,valid,*,round_energy=True):
    import_wh, export_wh, covered = 0.0, 0.0, 0.0
    first = last = None
    positive_interval = False
    count = segments = gap_count = 0
    invalid_sample_count = 0
    out_of_order_count = 0
    previous = None
    previous_w = None
    samples, start, end, cutovers = _prepare_window(samples, start, end, max_gap_seconds, cutovers,upper_gap)
    for stamp, watts in samples:
        # Invalid/offline readings break continuity; never bridge an outage.
        if not valid(watts):
            invalid_sample_count += 1
            if previous is not None:
                gap_count += 1
            previous = previous_w = None
            continue
        count += 1
        if first is None:
            first = stamp
        last = stamp
        if previous is not None:
            delta = (stamp - previous).total_seconds()
            calibration_changed = crosses_cutover(cutovers, previous, stamp)
            if 0 < delta <= max_gap_seconds and not calibration_changed:
                imported, exported = _signed_trapezoids(previous_w, watts, delta)
                positive_interval = positive_interval or previous_w>0 or watts>0
                import_wh += imported
                export_wh += exported
                covered += delta
                segments += 1
            elif delta > max_gap_seconds or calibration_changed:
                gap_count += 1
        previous, previous_w = stamp, float(watts)

    possible = max((end - start).total_seconds(), 0)
    coverage = round(100.0 * covered / possible, 1) if possible else 0.0
    def kwh(wh, *, positive=False):
        if not segments:
            return None
        value = wh / 1000.0
        if not round_energy:
            return None if positive and value==0 else value
        return round(value,3)

    return {
        "sample_count": count,
        "from": first.isoformat() if first else None,
        "to": last.isoformat() if last else None,
        "import_kwh": kwh(import_wh,positive=positive_interval),
        "export_kwh": kwh(export_wh),
        "net_kwh": kwh(import_wh-export_wh,positive=positive_interval and not round_energy),
        "covered_minutes": round(covered / 60.0, 1),
        "elapsed_minutes": round(possible / 60.0, 1),
        "coverage_percent": coverage,
        "gap_count": gap_count,
        "invalid_sample_count": invalid_sample_count,
        "out_of_order_count": out_of_order_count,
        "method": "sampled_phase_netted_power",
        "billing_grade": False,
        "complete": bool(segments and covered >= 0.95 * possible),
    }
