"""Offline ONLY: transform structured Hoymiles HiFlow measurements to JoEnergy PV AC v1.

No imports from BLE stacks, no scanning, no connection, no GATT writes,
no power-control commands, and no filesystem writes.
"""
from __future__ import annotations
import math
from datetime import datetime, timezone

SCHEMA = "joenergy.pv-ac/v1"
MODEL = "HMS-800-2WB"
SOURCE = "hoymiles_hms800_2wb_ble"
# Conservative sanity ceiling above inverter nameplate (not a calibration).
MAX_PLAUSIBLE_AC_W = 1200.0

def _valid_raw(value: object, *, maximum: float) -> float | None:
    if type(value) not in (int, float):
        return None
    if not 0 <= value <= maximum or not math.isfinite(value):
        return None
    return float(value)

def ac_record_from_real_data(data: object, observed_at: datetime) -> dict:
    """Fail closed if no single well-formed SGS AC power sample exists."""
    if not isinstance(observed_at, datetime) or observed_at.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")
    at = observed_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    # An offline marker always breaks generation integration continuity.
    record = {
        "schema": SCHEMA,
        "observed_at_utc": at,
        "online": False,
        "ac_power_w": None,
        "source": SOURCE,
        "read_only": True,
        "billing_grade": False,
    }
    if data is None:
        return record
    try:
        sgs = data.sgs_data
        if len(sgs) != 1:
            return record
        sample = sgs[0]
        raw = sample.active_power  # Protobuf units: tenths of a watt.
        raw_voltage = sample.voltage  # Tenths of a volt; nonzero grid sanity.
        raw_frequency = sample.frequency  # Hundredths of hertz.
    except (AttributeError, IndexError, TypeError, ValueError):
        return record
    watts_raw = _valid_raw(raw, maximum=MAX_PLAUSIBLE_AC_W * 10)
    volts_raw = _valid_raw(raw_voltage, maximum=3000)
    hz_raw = _valid_raw(raw_frequency, maximum=6500)
    # Some protobuf numeric fields decode absent values as 0. Require valid
    # grid readings so missing payloads do not masquerade as measured 0 W.
    if (watts_raw is None or volts_raw is None or hz_raw is None
            or volts_raw < 1000 or hz_raw < 4000):
        return record
    # Protobuf can collapse absent implicit-presence scalars to zero even
    # when the grid fields are present. Only an explicit zero is a reading.
    if watts_raw == 0:
        fields = getattr(sample, "ListFields", None)
        if callable(fields):
            try:
                if not any(field.name == "active_power" for field, _ in fields()):
                    return record
            except (TypeError, ValueError, AttributeError):
                return record
    record["online"] = True
    record["ac_power_w"] = round(watts_raw / 10.0, 1)
    return record

def dc_panel_values(data: object) -> tuple[dict, ...]:
    """DC panel measurements are diagnostic only, never AC generation kWh."""
    try:
        ports = iter(data.pv_data)
    except (AttributeError, TypeError):
        return ()
    output = []
    for index, port in enumerate(ports):
        if index >= 2: break
        v = _valid_raw(getattr(port, "voltage", None), maximum=100000)
        a = _valid_raw(getattr(port, "current", None), maximum=100000)
        p = _valid_raw(getattr(port, "power", None), maximum=100000)
        if v is None or a is None or p is None:
            continue
        output.append({"port":index + 1,"dc_voltage_v":v * 0.1,
                       "dc_current_a":a * 0.01,"dc_power_w":p * 0.1})
    return tuple(output)
