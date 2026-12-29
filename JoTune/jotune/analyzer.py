import math
import numpy as np
from .models import AnalysisResult, PEQSuggestion, validate_response


def _rolling_log_smooth(freq, mag, width_oct=1/6):
    """Simple logarithmic moving average; intentionally conservative and dependency-light."""
    out = np.empty_like(mag, dtype=float)
    half = width_oct / 2.0
    logf = np.log2(freq)
    for i, x in enumerate(logf):
        mask = np.abs(logf - x) <= half
        out[i] = np.nanmean(mag[mask]) if np.any(mask) else mag[i]
    return out


def _estimate_q(freq, residual, idx, threshold_db):
    peak = residual[idx]
    edge = max(threshold_db, peak / 2.0)
    l = idx
    while l > 0 and residual[l] > edge:
        l -= 1
    r = idx
    while r < len(residual) - 1 and residual[r] > edge:
        r += 1
    f1, f2, fc = max(freq[l], 1e-6), max(freq[r], 1e-6), freq[idx]
    bw = max(f2 - f1, fc / 20.0)
    return float(np.clip(fc / bw, 0.4, 10.0))


def analyze_response(fr, role, setup):
    if role not in ("LOW", "MID", "HIGH") or role not in setup["outputs"]:
        raise ValueError("Unbekannte Messrolle")
    cfg = setup["outputs"][role]
    safety = setup["safety"]
    lo, hi = cfg["search_band_hz"]
    if not (math.isfinite(lo) and math.isfinite(hi) and 0 < lo < hi):
        raise ValueError("Ungültiger Analysebereich")
    all_f, all_m = validate_response(fr)
    mask = (all_f >= lo) & (all_f <= hi)
    f = all_f[mask]
    m = all_m[mask]
    warnings = []
    if len(f) < 20:
        raise ValueError(f"Zu wenige Messpunkte im Analysebereich {lo}-{hi} Hz")

    # Use a broad local baseline so narrow room/system peaks become visible.
    narrow = _rolling_log_smooth(f, m, 1/12)
    baseline = _rolling_log_smooth(f, m, 2/3)
    residual = narrow - baseline
    prominence = float(safety.get("min_peak_prominence_db", 2.5))
    max_cut = float(safety.get("max_cut_db", 6.0))
    limits = (safety.get("max_filters", 8), cfg.get("peq_limit", 8))
    if (not math.isfinite(prominence) or not 0 < prominence <= 100
            or not math.isfinite(max_cut) or not 0 <= max_cut <= 6
            or any(type(n) is not int or not 0 <= n <= 8 for n in limits)):
        raise ValueError("Ungültige PEQ-Grenzen")
    max_filters = min(limits)

    candidates = []
    for i in range(1, len(f)-1):
        if residual[i] >= prominence and residual[i] >= residual[i-1] and residual[i] > residual[i+1]:
            q = _estimate_q(f, residual, i, prominence * 0.5)
            gain = -min(max_cut, float(residual[i]))
            # Reject extremely broad/edge-like candidates; those are better handled by crossover/level/target.
            if 0.45 <= q <= 10.0:
                candidates.append((float(residual[i]), i, gain, q))

    candidates.sort(reverse=True, key=lambda x: x[0])
    selected = []
    for prom, idx, gain, q in candidates:
        if len(selected) >= max_filters or max_cut == 0 or round(gain, 1) >= 0:
            break
        fc = float(f[idx])
        # Avoid stacking filters within roughly 1/6 octave of one another.
        if any(abs(math.log2(fc / s.frequency_hz)) < 1/6 for s in selected):
            continue
        selected.append(PEQSuggestion(
            frequency_hz=round(fc, 1),
            gain_db=round(gain, 1),
            q=round(q, 2),
            reason=f"lokale Überhöhung ca. +{prom:.1f} dB gegenüber dem lokalen Verlauf",
            confidence="mittel" if prom < 4.0 else "hoch",
        ))
        if len(selected) >= max_filters:
            break

    if not selected:
        warnings.append("Keine ausreichend eindeutigen schmalbandigen Überhöhungen gefunden. Das ist kein Fehler; JoTune vermeidet in V0.1 automatische Boosts.")
    warnings.append("V0.1 korrigiert absichtlich nur Peaks mit negativen PEQ-Gains. Tiefe Einbrüche werden nicht hochgezogen.")

    return AnalysisResult(
        measurement_title="",
        role=role,
        median_level_db=round(float(np.median(narrow)), 2),
        peak_to_peak_db=round(float(np.percentile(narrow, 95) - np.percentile(narrow, 5)), 2),
        peq=selected,
        warnings=warnings,
    )


def compare_delay(a_summary, b_summary):
    a = a_summary.time_of_ir_peak_seconds
    b = b_summary.time_of_ir_peak_seconds
    if a is None or b is None:
        return None, "Mindestens eine Messung enthält keine IR-Peakzeit."
    try:
        delta_ms = (float(b) - float(a)) * 1000.0
    except (ValueError, TypeError, OverflowError):
        return None, "Ungültige IR-Peakzeit."
    if not math.isfinite(delta_ms):
        return None, "Ungültige IR-Peakzeit."
    note = (
        "Vorläufiger Laufzeitunterschied aus den IR-Peakzeiten. Nur verwenden, wenn beide Messungen "
        "mit derselben Timing-Referenz und unveränderter Mikrofonposition aufgenommen wurden."
    )
    return delta_ms, note
