"""Read-only JoEnergy measurement sanity checks (never hardware-control decisions)."""
from __future__ import annotations

import math

SOURCES = {"house": "Hausanschluss", "ev": "E-Auto", "lab": "JoPower-Testlabor"}


def evaluate(readings: dict) -> dict:
    issues: list[dict[str, str]] = []
    for key, title in SOURCES.items():
        reading = readings.get(key) or {}
        if not reading.get("available"):
            issues.append({"source": key, "code": "missing", "message": f"{title}: keine Messdaten"})
        elif not reading.get("online"):
            issues.append({"source": key, "code": "offline", "message": f"{title}: Messquelle offline"})
        elif reading.get("clock_skew"):
            issues.append({"source": key, "code": "clock_skew", "message": f"{title}: Zeitstempel liegt in der Zukunft"})
        elif not reading.get("fresh"):
            issues.append({"source": key, "code": "stale", "message": f"{title}: Messwert älter als 60 Sekunden"})

    house = readings.get("house") or {}
    if house.get("available") and house.get("calibration_valid") is False:
        issues.append({"source": "house", "code": "l2_calibration_invalid",
                       "message": "Hausanschluss: L2-Korrektur nicht möglich; Netzsaldo wird nicht berechnet"})
    if house.get("available") and house.get("online") and house.get("fresh"):
        power = house.get("power_w")
        phases = house.get("phases") or {}
        watts = [(phases.get(key) or {}).get("power_w") for key in ("a", "b", "c")]
        if not all(isinstance(v, (float, int)) and math.isfinite(v) for v in watts):
            issues.append({"source": "house", "code": "incomplete_phases", "message": "Hausanschluss: mindestens eine Phasenleistung fehlt"})
        elif isinstance(power, (float, int)) and math.isfinite(power):
            summed = sum(watts)
            tolerance = max(30.0, 0.05 * max(abs(power), sum(abs(v) for v in watts)))
            if abs(power - summed) > tolerance:
                issues.append({"source": "house", "code": "phase_mismatch", "message": "Hausanschluss: Phasensumme und Gesamtleistung weichen erheblich ab"})
    return {"ok": not issues, "warning_count": len(issues), "issues": issues, "controls_affected": False}
