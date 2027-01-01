# SPDX-License-Identifier: EUPL-1.2
# Original MIT-licensed version and its earlier grants remain effective.
"""Offline LG/Eastron register interpretation and water-side estimate.
Based on JoEnergy's existing passive-capture analysis, without capture I/O.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import struct
import sys

from JoHealth.device_freshness import TEMPERATURES, FAST_AGE_SECONDS

BLOCKED_INPUTS = {16, 18, 19, 20, 21, 22, 23, 24}
FC_NAMES = {1: "Coils", 2: "Statusbits", 3: "Halteregister", 4: "Eingangsregister"}
COILS = ["Heizen/Kühlen freigegeben", "Warmwasser freigegeben", "Silent-Modus", "Desinfektion auslösen",
         "Not-Aus", "Notbetrieb auslösen"]
BITS = ["Durchflussalarm (Zuordnung prüfen)", "Wasserpumpe", "Externe Wasserpumpe", "Verdichter",
        "Abtauung", "Warmwasserbereitung", "Desinfektion", "Silent-Modus", "Kühlbetrieb",
        "Solarpumpe", "Zusatzheizung 1", "Zusatzheizung 2", "WW-Booster", "Fehlerstatus",
        "Notbetrieb Heizen verfügbar", "Notbetrieb WW verfügbar", "Mischkreispumpe"]
HOLD = {0:"Betriebsart", 1:"Regelart", 2:"Heizkreis 1 Solltemperatur",
        3:"Raum Kreis 1 Solltemperatur", 4:"Auto-Verschiebung Kreis 1",
        5:"Heizkreis 2 Solltemperatur", 6:"Raum Kreis 2 Solltemperatur",
        7:"Auto-Verschiebung Kreis 2", 8:"Warmwasser Solltemperatur",
        9:"Smart-Grid-Vorgabe", 23:"Verdichter-Modulationsbegrenzung (prüfen)"}
EASTRON_INPUT = {
    52: ("Gesamtwirkleistung", "W"),
    72: ("Strombezug gesamt", "kWh"),
    74: ("Stromeinspeisung gesamt", "kWh"),
}
INPUT = {0:"Fehlercode", 1:"Betriebszustand",
         2:"Rücklauf", 3:"Vorlauf", 4:"Zusatzheizung Vorlauf",
         5:"Warmwasserspeicher", 6:"Solarkollektor (ggf. unbelegt)",
         7:"Raum Kreis 1", 8:"Wasserdurchfluss",
         9:"Vorlauf Kreis 2 (ggf. unbelegt)", 10:"Raum Kreis 2 (ggf. unbelegt)",
         11:"Energiezustand", 12:"Außentemperatur", 13:"Wasserdruck",
         36:"Elektrische Momentanleistung High (vorläufig)",
         37:"Elektrische Momentanleistung Low (vorläufig)",
         38:"Stromverbrauch gesamt High", 39:"Stromverbrauch gesamt Low",
         40:"Stromverbrauch Heizen High", 41:"Stromverbrauch Heizen Low",
         42:"Stromverbrauch Kühlen High", 43:"Stromverbrauch Kühlen Low",
         44:"Stromverbrauch Warmwasser High", 45:"Stromverbrauch Warmwasser Low",
         48:"Thermische Leistung High (unbestätigt)",
         49:"Thermische Leistung Low (unbestätigt)",
         50:"Thermische Energie High (unbestätigt)",
         51:"Thermische Energie Low (unbestätigt)",
         9997:"Produktgruppe", 9998:"Produktinformation"}

def reference(fc, addr):
    return {1: f"{addr+1:05d}", 2: f"{10001+addr:05d}",
            3: f"{40001+addr:05d}", 4: f"{30001+addr:05d}"}.get(fc, str(addr))

def decode(unit, fc, address, raw, heating_unit, meter_unit):
    if unit == meter_unit:
        pair = address if address % 2 == 0 else address - 1
        if fc == 4 and pair in EASTRON_INPUT:
            label, units = EASTRON_INPUT[pair]
            part = "High-Word" if address == pair else "Low-Word"
            return f"{label} ({part})", raw, "", "Eastron SDM72D-M, 32-Bit IEEE754-Float"
        return "Eastron – nicht zugeordnet", raw, "", "Eastron SDM72D-M"
    if unit != heating_unit:
        return "Nicht zugeordnet", raw, "", "Modbus-Gerät nicht identifiziert"
    if fc == 1:
        return (COILS[address] if address < len(COILS) else "Coil",
                bool(raw), "", "LG-Grundtabelle")
    if fc == 2:
        return (BITS[address] if address < len(BITS) else "Status",
                bool(raw), "", "LG-Grundtabelle; Statusbits gegen Bediengerät prüfen")
    if fc == 3:
        name = HOLD.get(address, "Unbekanntes Halteregister")
        # HM093MR installation guide, Modbus holding register 40001/40002.
        if address == 0:
            return name, {0:"Kühlen", 3:"Automatik", 4:"Heizen"}.get(raw, f"Unbekannt (Code {raw})"), "", "LG HM093MR, Register 40001"
        if address == 1:
            return name, {0:"Vorlauftemperatur-Regelung", 1:"Rücklauftemperatur-Regelung",
                          2:"Raumtemperatur-Regelung"}.get(raw, f"Unbekannt (Code {raw})"), "", "LG HM093MR, Register 40002"
        if address in (2,3,5,6,8):
            return name, round((raw if raw < 32768 else raw-65536)/10,1), "°C", "LG-Grundtabelle"
        return name, raw, "", "LG-Grundtabelle" if address<10 else "Erweiterung, vorläufig"
    if fc == 4:
        name = INPUT.get(address, "Unbekanntes Eingangsregister")
        if address in (2,3,4,5,6,7,9,10,12):
            value=raw if raw<32768 else raw-65536
            if value <= -6000 or value >= 2000:  # unconnected sensor / invalid range
                return name, None, "°C", "Sensor möglicherweise unbelegt"
            return name,round(value/10,1),"°C","LG-Grundtabelle"
        if address == 8: return name,raw/10,"l/min","LG-Grundtabelle"
        if address == 13: return name,raw/10,"bar","LG-Erweiterung; beobachtet"
        if address == 1:
            return name,{0:"Aus",1:"Kühlen",2:"Heizen"}.get(raw,str(raw)),"","LG-Grundtabelle"
        return name,raw,"","LG-Grundtabelle" if address<=12 or address>=9997 else "Erweiterung / Wert noch prüfen"
    return "Unbekannt",raw,"","Unbekannt"

def approximate_cop(registers, meter, thermal_register=None, *, heating_unit):
    """Non-certified water-side estimate for diagnostics; no control or billing use.

    Assumes water density ~1 kg/l and heat capacity ~4.18 kJ/(kg*K).
    Requires fresh, contemporaneous readings and reported heating, compressor
    active, no defrost or domestic hot water. Register meanings are not
    verified by this calculation. A separate
    meter might include other electrical consumers; never call this measured COP.
    """
    result = {"heat_output_estimate_w": None, "cop_estimate": None,
              "lg_heat_register_w": None, "lg_difference_percent": None,
              "confirmed": False, "reason": ""}
    index = {(r["unit"],r["fc"],r["address0"]):r for r in registers}
    flow = index.get((heating_unit,4,8))
    outlet = index.get((heating_unit,4,3))
    inlet = index.get((heating_unit,4,2))
    running = index.get((heating_unit,2,3))
    mode = index.get((heating_unit,4,1))
    defrost = index.get((heating_unit,2,4))
    dhw = index.get((heating_unit,2,5))
    inputs = (flow,outlet,inlet,running,mode,defrost,dhw)
    if not all(x is not None and x.get("fresh") for x in inputs):
        result["reason"] = "Aktuelle Durchfluss-/Temperatur-/Verdichterdaten fehlen."
        return result
    if mode["raw"] != 2 or not running["raw"] or defrost["raw"] or dhw["raw"]:
        result["reason"] = "Register melden keine eindeutige Heizphase ohne Abtauung/WW."
        return result
    timestamps = [datetime.fromisoformat(x["observed_at"]) for x in inputs]
    if (max(timestamps)-min(timestamps)).total_seconds() > 10:
        result["reason"] = "Messwerte zeitlich nicht ausreichend synchron."
        return result
    if any(x.get("value") is None for x in (flow,outlet,inlet)):
        result["reason"] = "Temperatursensor nicht auswertbar."
        return result
    lpm = float(flow["value"])
    outlet_c = float(outlet["value"])
    inlet_c = float(inlet["value"])
    # Broad liquid-water estimate bounds, not manufacturer operating limits.
    if not (0 < inlet_c < 100 and 0 < outlet_c < 100):
        result["reason"] = "Absolute Wassertemperaturen für die Näherung ungeeignet."
        return result
    delta = outlet_c - inlet_c
    if not (1 <= lpm <= 80 and .3 <= delta <= 20):
        result["reason"] = "Durchfluss oder Temperaturdifferenz für COP ungeeignet."
        return result
    heat = round(lpm * delta * 69.67, 1)
    if not 400 <= heat <= 20000:
        result["reason"] = "Berechnete Wärmeleistung außerhalb plausiblen Bereichs."
        return result
    result["heat_output_estimate_w"] = heat
    if (thermal_register and thermal_register.get("fresh")
            and (max(timestamps+[datetime.fromisoformat(thermal_register["observed_at"])])
                 - min(timestamps+[datetime.fromisoformat(thermal_register["observed_at"])]
                       )).total_seconds() <= 10):
        lg = thermal_register.get("value")
        if isinstance(lg,(float,int)) and lg > 300:
            result["lg_heat_register_w"] = lg
            result["lg_difference_percent"] = round(100*(lg-heat)/heat,1)
    power = meter.get("active_power_w")
    if not power or not power.get("fresh"):
        result["reason"] = "Eastron-Leistung fehlt oder ist veraltet."
        return result
    electrical = power["value"]
    if not isinstance(electrical,(float,int)) or not 300 <= electrical <= 12000:
        result["reason"] = "Eastron-Leistung für eine COP-Schätzung zu gering oder unplausibel."
        return result
    meter_at = datetime.fromisoformat(power["observed_at"])
    all_times = timestamps + [meter_at]
    if (max(all_times)-min(all_times)).total_seconds() > 10:
        result["reason"] = "Elektrische und thermische Messwerte nicht zeitgleich."
        return result
    cop=heat/electrical
    if not .5 <= cop <= 10:
        result["reason"] = "Plausibilitätsprüfung für die COP-Schätzung nicht bestanden."
        return result
    result["cop_estimate"] = round(cop,2)
    result["reason"] = "Nur Näherung: Registerzuordnung nicht unabhängig bestätigt, Wasser ohne Glykolkorrektur, Eastron misst ggf. zusätzliche Verbraucher."
    return result


def timestamp(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("invalid timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timezone required")
    return parsed.astimezone(timezone.utc)


def evaluate(registers, as_of, *, heating_unit, meter_unit):
    """Interpret an explicit historical register snapshot, never a live read."""
    if (type(heating_unit) is not int or type(meter_unit) is not int
            or not 1 <= heating_unit <= 247 or not 1 <= meter_unit <= 247
            or heating_unit == meter_unit):
        raise ValueError("invalid unit selection")
    now = timestamp(as_of)
    if not isinstance(registers, list) or len(registers) > 8192:
        raise ValueError("invalid register list")
    rows = []
    seen = set()
    for row in registers:
        if not isinstance(row, dict):
            raise ValueError("invalid row")
        unit, fc, addr, raw, sample = (row.get(k) for k in
                                      ("unit", "fc", "address0", "raw", "sample_id"))
        if (any(type(x) is not int for x in (unit, fc, addr, raw, sample))
                or not 1 <= unit <= 247 or fc not in (1, 2, 3, 4)
                or not 0 <= addr <= 65535 or not 0 <= raw <= (1 if fc in (1, 2) else 65535)
                or not 1 <= sample <= 2**53-1):
            raise ValueError("invalid register word")
        key = unit, fc, addr
        at = timestamp(row.get("observed_at"))
        if at > now or key in seen:
            raise ValueError("future or duplicate observation")
        seen.add(key)
        quality = row.get("quality")
        if not isinstance(quality, str) or not quality or len(quality) > 128:
            raise ValueError("invalid register quality")
        if unit not in (heating_unit, meter_unit):
            continue
        if unit == heating_unit and fc == 4 and addr in BLOCKED_INPUTS:
            continue
        label, value, units, source = decode(unit, fc, addr, raw, heating_unit, meter_unit)
        age = (now - at).total_seconds()
        slow = (unit == heating_unit and fc == 4 and (36 <= addr <= 45 or addr >= 9997)) or (unit == meter_unit and addr >= 72)
        limit = 900 if slow else (120 if unit == heating_unit and fc == 4 and addr == 13 else FAST_AGE_SECONDS)
        plausible = value is not None
        spec = TEMPERATURES.get((fc, addr)) if unit == heating_unit else None
        if spec is not None:
            _, minimum, maximum = spec
            plausible = value is not None and minimum <= value <= maximum
        if unit == heating_unit and fc == 4 and addr in (8, 13):
            plausible = 0 <= value <= (100 if addr == 8 else 10)
        fresh = quality == "current" and age <= limit and plausible
        rows.append(dict(unit=unit, fc=fc, address0=addr, raw=raw, sample_id=sample,
                         label=label, value=value, units=units, source=source,
                         observed_at=at.isoformat(), age_seconds=age, fresh=fresh,
                         quality="current" if fresh else "unavailable_or_stale"))
    idx = {(r["unit"], r["fc"], r["address0"]): r for r in rows}
    def pair(unit, addr):
        hi, lo = idx.get((unit,4,addr)), idx.get((unit,4,addr+1))
        if (not hi or not lo or hi["sample_id"] != lo["sample_id"]
                or hi["observed_at"] != lo["observed_at"]):
            return None
        return hi, lo
    def group32(addr, factor, units, label):
        words = pair(heating_unit, addr)
        if words is None:
            return None
        hi, lo = words
        return dict(value=round((hi["raw"]*65536+lo["raw"])*factor,3),
                    units=units, label=label, observed_at=lo["observed_at"],
                    fresh=hi["fresh"] and lo["fresh"], confirmed=False)
    def float32(addr, label, units):
        words = pair(meter_unit, addr)
        if words is None:
            return None
        hi, lo = words
        val = struct.unpack(">f", struct.pack(">HH", hi["raw"], lo["raw"]))[0]
        if not math.isfinite(val) or not (-100000 <= val <= 100000 if addr == 52 else 0 <= val <= 1e9):
            return None
        return dict(value=round(val,3), units=units, label=label, confirmed=False,
                    fresh=hi["fresh"] and lo["fresh"], observed_at=lo["observed_at"])
    metrics = {
        "electrical_power_candidate": group32(36,1,"W","Momentane elektrische Leistung (prüfen)"),
        "electric_total": group32(38,.001,"kWh","Stromverbrauch Gesamt"),
        "electric_heating": group32(40,.001,"kWh","Stromverbrauch Heizen"),
        "electric_cooling": group32(42,.001,"kWh","Stromverbrauch Kühlen"),
        "electric_dhw": group32(44,.001,"kWh","Stromverbrauch Warmwasser"),
        "thermal_power_candidate": group32(48,1,"W","Thermische Leistung (unbestätigt)"),
        "thermal_total_candidate": group32(50,.001,"kWh","Thermische Energie (unbestätigt)"),
    }
    meter = {"active_power_w":float32(52,"Gesamtwirkleistung (Eastron)","W"),
             "import_kwh":float32(72,"Strombezug gesamt (Eastron)","kWh"),
             "export_kwh":float32(74,"Stromeinspeisung gesamt (Eastron)","kWh")}
    return dict(as_of=now.isoformat(), registers=rows, metrics=metrics, meter=meter,
                cop=approximate_cop(rows,meter,metrics["thermal_power_candidate"],heating_unit=heating_unit),
                control_enabled=False, provenance_verified=False)


def unique_pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError("nonfinite JSON")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--heating-unit", type=int, required=True)
    parser.add_argument("--meter-unit", type=int, required=True)
    parser.add_argument("--view-copy",action="store_true",help="bind the selected roles for the historical register view")
    args = parser.parse_args()
    try:
        if not args.snapshot.is_file():
            raise ValueError("regular input file required")
        with args.snapshot.open("rb") as stream:
            raw = stream.read(4*1024*1024+1)
        if len(raw)>4*1024*1024:
            raise ValueError("snapshot too large")
        data = json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=invalid_constant)
        if not isinstance(data, dict):
            raise ValueError("invalid snapshot")
        report = evaluate(data.get("registers"), data.get("as_of"),
                          heating_unit=args.heating_unit, meter_unit=args.meter_unit)
        if args.view_copy:
            from .snapshots.heating_view_copy import wrap_evaluated
            report=wrap_evaluated(report,heating_unit=args.heating_unit,meter_unit=args.meter_unit,source_kind="register_copy")
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, UnicodeError, RecursionError, OverflowError):
        print("Invalid or unavailable register snapshot.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
