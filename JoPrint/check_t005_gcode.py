#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""Fail-closed static gate for the finite JoPrint T005 G-code subset.

This is a numerical/program-order check, not print release or physical validation.
Only G0/G1 Cartesian millimetre moves, absolute XYZ and relative E are modelled.
Homing is assumed to establish (0,0,0); actual endstops/firmware remain unverified.
Comments provide slicer context, not independent evidence of the intended geometry.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re

FILAMENT_AREA = math.pi * (1.75 / 2) ** 2
EPS = 1e-7
DEBT_TOL = 0.001
RECOVERY_TOL = 0.0001
LIMITS = {"X": 210.0, "Y": 210.0, "Z": 205.0}
# Conservative command caps: X/Y/E intentionally stricter than manual M203.
SPEED_LIMITS = {"X": 180.0, "Y": 180.0, "Z": 6.0, "E": 50.0}
ACCEL_LIMITS = {"X": 3000.0, "Y": 2000.0, "Z": 60.0, "E": 10000.0}
PARAMETERS = {
    "G0": set("XYZEF"), "G1": set("XYZEF"), "G21": set(),
    "G90": set(), "M83": set(), "G92": {"E"}, "G28": set(),
    "M104": {"S"}, "M109": set("SR"), "M140": {"S"}, "M190": set("SR"),
    "M106": {"S"}, "M107": set(), "M204": set("SR"), "M73": set("PR"),
    "M400": set(), "M84": set(),
}
OBJECT_ROLES = {
    "Outer wall", "Inner wall", "Sparse infill", "Internal solid infill",
    "Top surface", "Bottom surface", "Gap infill", "Bridge", "Internal Bridge",
}
AUXILIARY_ROLES = {"Skirt", "Brim"}
NUMBER = re.compile(r"[A-Z][+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\Z")
COMMAND = re.compile(r"[GM](?:0|[1-9][0-9]*)\Z")
MARKERS = {
    "JOPRINT_START_BEGIN": ("before", "start"),
    "JOPRINT_START_END": ("start", "body"),
    "JOPRINT_END_BEGIN": ("body", "end"),
    "JOPRINT_END_END": ("end", "after"),
}


def check_text(text):
    """Return a JSON-serializable safety report; no printer or filesystem access."""
    errors = []
    error_count = 0
    commands = Counter()
    phase = "before"
    markers = Counter()
    position = {axis: None for axis in "XYZ"}
    ranges = {axis: [None, None] for axis in "XYZ"}
    deposited_ranges = {axis: [None, None] for axis in "XYZ"}
    peak_speed = {axis: 0.0 for axis in "XYZE"}
    peak_axis_acceleration = {axis: 0.0 for axis in "XYZE"}
    path_acceleration = retract_acceleration = None
    peak_feed = peak_acceleration = peak_vol = peak_ratio = 0.0
    units = absolute = relative_e = homed = False
    homings = 0
    feed = None
    motion_seen = False
    explicit_prime_origin = False
    nozzle = bed = None
    nozzle_wait = bed_wait = False
    bed75_seen = False
    fan = None
    disabled = False
    flushed = False
    park_seen = False
    nozzle_off = bed_off = fan_off = False
    debt = peak_debt = total_retracted = total_recovered = 0.0
    layer_count = 0
    deposited_layers = set()
    role = None
    active_object = None
    object_depositions = prime_depositions = scarf_depositions = 0
    max_deposited_z = None

    def fail(n, message):
        nonlocal error_count
        error_count += 1
        if len(errors) < 200:
            errors.append(f"{n}: {message}")

    def extend(bounds, point):
        for axis in "XYZ":
            value = point[axis]
            if value is not None:
                low, high = bounds[axis]
                bounds[axis] = [value if low is None else min(low, value),
                                value if high is None else max(high, value)]

    # Accept only LF or CRLF. Python splitlines also splits VT/FF/U+2028,
    # which firmware need not recognize as command boundaries.
    lines = text.split("\n")
    for n, raw in enumerate(lines, 1):
        if raw.endswith("\r") and n < len(lines):
            raw = raw[:-1]
        if any((ord(char) < 32 and char != "\t") or ord(char) == 127 for char in raw):
            fail(n, "unsupported control character in G-code line")
            continue
        code, separator, comment = raw.partition(";")
        if any((ord(char) < 32 and char != "\t") or ord(char) > 126 for char in code):
            fail(n, "unsupported executable control character or Unicode whitespace")
            continue
        code = code.strip(" \t")
        comment = comment.strip()
        if not code and separator:
            if comment in MARKERS:
                previous, following = MARKERS[comment]
                markers[comment] += 1
                if phase != previous or markers[comment] != 1:
                    fail(n, f"invalid marker order or duplicate {comment}")
                else:
                    phase = following
                if comment == "JOPRINT_START_END" and not prime_depositions:
                    fail(n, "startup has no validated prime deposition")
                if comment == "JOPRINT_END_BEGIN":
                    role = None
            elif comment == "LAYER_CHANGE":
                if phase != "body":
                    fail(n, "layer marker outside object body")
                layer_count += 1
                role = None
            elif comment.startswith("TYPE:"):
                role = comment[5:].strip()
                if role == "Custom":
                    role = None
            elif comment.startswith("printing object "):
                active_object = comment[len("printing object "):]
                role = None
            elif comment.startswith("stop printing object "):
                stopped = comment[len("stop printing object "):]
                if active_object != stopped:
                    fail(n, "stop printing object does not match active object")
                active_object = None
                role = None
        if not code:
            continue
        tokens = code.split()
        op = tokens[0]
        if not COMMAND.fullmatch(op) or op not in PARAMETERS:
            fail(n, f"unsupported command {op!r}")
            continue
        commands[op] += 1
        args = {}
        malformed = False
        for token in tokens[1:]:
            if not NUMBER.fullmatch(token):
                fail(n, f"malformed parameter token {token!r}")
                malformed = True
                continue
            key, value = token[0], float(token[1:])
            if not math.isfinite(value) or abs(value) > 1e9:
                fail(n, f"nonfinite or excessive numeric magnitude for {key}")
                malformed = True
            if key in args:
                fail(n, f"duplicate parameter {key}")
                malformed = True
            if key not in PARAMETERS[op]:
                fail(n, f"unsupported parameter {key} for {op}")
                malformed = True
            args[key] = value
        if malformed:
            continue
        if phase in {"before", "after"} and op != "M73":
            fail(n, "executable command outside start/end envelope")
        if op == "G21":
            units = True
        elif op == "G90":
            absolute = True
            # Marlin G90/G91 also clear an earlier M82/M83 E override.
            relative_e = False
        elif op == "M83":
            relative_e = True
        elif op == "G28":
            homings += 1
            if phase != "start" or motion_seen or homings != 1:
                fail(n, "G28 must home all axes once before startup motion")
            homed = True
            position = {axis: 0.0 for axis in "XYZ"}
            extend(ranges, position)
        elif op == "G92":
            if set(args) != {"E"}:
                fail(n, "G92 requires E only")
            if not relative_e:
                fail(n, "G92 requires known relative E mode")
        elif op in {"M104", "M109", "M140", "M190"}:
            if len(args) != 1 or not ({"S", "R"} & args.keys()):
                fail(n, "temperature requires exactly one unambiguous S or R")
                continue
            target = next(iter(args.values()))
            hotend = op in {"M104", "M109"}
            allowed = {235.0} if hotend else {80.0, 75.0}
            if target == 0:
                if phase != "end":
                    fail(n, "temperature shutdown outside end section")
                if hotend:
                    nozzle_off = True
                else:
                    bed_off = True
            elif target not in allowed:
                fail(n, f"unapproved {'nozzle' if hotend else 'bed'} target {target:g}")
            elif phase not in {"start", "body"}:
                fail(n, "nonzero temperature outside startup/body")
            if not hotend:
                if target == 75:
                    bed75_seen = True
                    if phase != "body" or layer_count < 2:
                        fail(n, "75 C bed transition must follow first layer")
                if target == 80 and bed75_seen:
                    fail(n, "bed must not return to 80 C after 75 C transition")
            if hotend:
                nozzle = target
                if target != 235:
                    nozzle_wait = False
                if op == "M109" and target == 235:
                    nozzle_wait = True
            else:
                bed = target
                if target not in {80, 75}:
                    bed_wait = False
                if op == "M190" and target == 80:
                    bed_wait = True
        elif op == "M106":
            if set(args) != {"S"} or not 0 <= args.get("S", -1) <= 255:
                fail(n, "M106 requires fan S in 0..255")
            else:
                fan = args["S"]
                if phase == "end" and fan == 0:
                    fan_off = True
        elif op == "M107":
            fan = 0.0
            if phase == "end":
                fan_off = True
        elif op == "M204":
            if not args or any(not 0 < value <= 1250 for value in args.values()):
                fail(n, "M204 requires S and/or R acceleration in (0,1250]")
            else:
                # Marlin M204 S sets printing+travel, R sets E-only retract/recover.
                # https://marlinfw.org/docs/gcode/M204.html
                if "S" in args:
                    path_acceleration = args["S"]
                if "R" in args:
                    retract_acceleration = args["R"]
                peak_acceleration = max(peak_acceleration, *args.values())
        elif op == "M73":
            if not args:
                fail(n, "M73 requires P and/or R")
            if "P" in args and (not 0 <= args["P"] <= 100 or args["P"] != int(args["P"])):
                fail(n, "M73 P must be an integer percent")
            if "R" in args and (args["R"] < 0 or args["R"] != int(args["R"])):
                fail(n, "M73 R must be nonnegative integer minutes")
        elif op == "M400":
            flushed = True
        elif op == "M84":
            if phase != "end":
                fail(n, "motor disable outside end section")
            if not flushed:
                fail(n, "motor disable requires M400 after final motion")
            disabled = True
        elif op in {"G0", "G1"}:
            if not args:
                fail(n, "empty motion command")
            if not units or not absolute or not relative_e or not homed:
                fail(n, "motion requires G21/G90/M83 and known homed XYZ")
            if "F" in args:
                feed = args["F"]
            if feed is None or not 0.001 <= feed <= 10800:
                fail(n, "unknown or invalid modal feed; range 0.001..10800 mm/min")
            if feed is not None:
                peak_feed = max(peak_feed, feed)
            if disabled:
                fail(n, "motion/extrusion after motor disable")
            previous = position.copy()
            following = {axis: args.get(axis, position[axis]) for axis in "XYZ"}
            for axis, value in following.items():
                if value is not None and not 0 <= value <= LIMITS[axis]:
                    fail(n, f"{axis} outside documented stock envelope")
            position = following
            extend(ranges, position)
            if any(previous[a] is None or position[a] is None for a in "XYZ"):
                fail(n, "unknown position for motion")
                continue
            delta = {axis: position[axis] - previous[axis] for axis in "XYZ"}
            distance = math.sqrt(sum(value * value for value in delta.values()))
            e = args.get("E", 0.0)
            moved = distance > EPS or abs(e) > EPS
            if moved:
                motion_seen = True
                flushed = False
                acceleration = path_acceleration if distance > EPS else retract_acceleration
                if acceleration is None:
                    fail(n, "motion requires known M204 S/R acceleration")
                else:
                    length = distance if distance > EPS else abs(e)
                    components = {axis: acceleration * abs(delta[axis]) / length for axis in "XYZ"}
                    components["E"] = acceleration * abs(e) / length
                    for axis, value in components.items():
                        peak_axis_acceleration[axis] = max(peak_axis_acceleration[axis], value)
                        if value > ACCEL_LIMITS[axis] + EPS:
                            fail(n, f"{axis} component acceleration exceeds {ACCEL_LIMITS[axis]:g} mm/s2")
            if phase == "start" and args.get("X") == 5 and args.get("Y") == 1:
                explicit_prime_origin = True
            xy_moved = abs(delta["X"]) > EPS or abs(delta["Y"]) > EPS
            if phase == "end" and xy_moved:
                if max_deposited_z is None or min(previous["Z"], position["Z"]) < max_deposited_z + 5 - EPS:
                    fail(n, "end XY park requires prior Z clearance >= deposited max Z + 5")
                park_seen = True
            if phase == "end" and "E" in args and abs(e) > EPS:
                fail(n, "end section must not add extrusion or retraction")
            if feed is not None and 0.001 <= feed <= 10800:
                speed = feed / 60.0
                duration = distance / speed if distance > EPS else (abs(e) / speed if abs(e) > EPS else 0)
                if duration:
                    component = {axis: abs(delta[axis]) / duration for axis in "XYZ"}
                    component["E"] = abs(e) / duration
                    for axis, value in component.items():
                        peak_speed[axis] = max(peak_speed[axis], value)
                        if value > SPEED_LIMITS[axis] + EPS:
                            fail(n, f"{axis} component speed exceeds {SPEED_LIMITS[axis]:g} mm/s")
            else:
                duration = 0
            individual_limit = 19.0 if phase == "start" and e > 0 else 6.0001
            if abs(e) > individual_limit + EPS:
                fail(n, f"individual E exceeds {individual_limit:g} mm limit")
            if e < -EPS:
                debt += -e
                total_retracted += -e
                peak_debt = max(peak_debt, debt)
                if debt > 6 + DEBT_TOL:
                    fail(n, "cumulative retraction/wipe debt exceeds 6.001 mm")
            elif e > EPS:
                if nozzle != 235 or bed not in {80, 75} or not nozzle_wait or not bed_wait:
                    fail(n, "positive extrusion requires current 235/80->75 targets and blocking 235/80 waits")
                if debt > EPS:
                    if distance > EPS:
                        fail(n, "deposition/moving recovery while retraction debt remains")
                    if abs(e - debt) > RECOVERY_TOL:
                        fail(n, "recovery must exactly equal cumulative retraction debt")
                    else:
                        total_recovered += e
                        debt = 0.0
                else:
                    if not xy_moved or distance <= EPS:
                        fail(n, "positive deposition requires a nonzero XY path")
                    if phase == "start":
                        if not explicit_prime_origin:
                            fail(n, "startup prime requires explicit X5 Y1 origin")
                        prime_depositions += 1
                    elif phase == "body":
                        if layer_count < 1:
                            fail(n, "object deposition requires a layer marker")
                        if role not in OBJECT_ROLES | AUXILIARY_ROLES:
                            fail(n, "object deposition requires a known TYPE role")
                        if role in OBJECT_ROLES and not active_object:
                            fail(n, "object deposition requires active object selection")
                        object_depositions += 1
                        deposited_layers.add(layer_count)
                        if abs(delta["Z"]) > EPS:
                            scarf_depositions += 1
                    else:
                        fail(n, "deposition outside startup/body")
                    if distance > EPS:
                        ratio = e / distance
                        peak_ratio = max(peak_ratio, ratio)
                        if ratio > 0.35 + EPS:
                            fail(n, "deposited E/path exceeds 0.35 mm/mm")
                    if duration > 0:
                        volumetric = e * FILAMENT_AREA / duration
                        peak_vol = max(peak_vol, volumetric)
                        if volumetric > 5.05 + EPS:
                            fail(n, "volumetric deposition exceeds 5.05 mm3/s")
                    extend(deposited_ranges, previous)
                    extend(deposited_ranges, position)
                    max_deposited_z = max(previous["Z"], position["Z"],
                                          max_deposited_z if max_deposited_z is not None else 0.0)

    end_line = len(lines) + 1
    for marker in MARKERS:
        if markers[marker] != 1:
            fail(end_line, f"requires exactly one {marker}")
    if phase != "after":
        fail(end_line, "end marker sequence incomplete")
    if homings != 1:
        fail(end_line, "requires exactly one startup all-axis home")
    if not units or not absolute or not relative_e:
        fail(end_line, "final mode must be G21/G90/M83")
    if not disabled:
        fail(end_line, "final motors not disabled")
    if not (nozzle_off and bed_off and fan_off and nozzle == 0 and bed == 0 and fan == 0):
        fail(end_line, "requires explicit final nozzle/bed/fan shutdown")
    if not park_seen:
        fail(end_line, "missing final XY park after clearance")
    if max_deposited_z is None or position["Z"] is None or position["Z"] < max_deposited_z + 5 - EPS:
        fail(end_line, "final Z must retain deposited max Z + 5 clearance")
    if any(value is None or not 1 <= value <= LIMITS[axis] - 1 for axis, value in position.items()):
        fail(end_line, "final XYZ park requires positive 1 mm boundary margin")
    if not prime_depositions or not object_depositions or layer_count < 2 or len(deposited_layers) < 2:
        fail(end_line, "requires startup prime and object deposition on at least two layers")
    if not bed75_seen:
        fail(end_line, "missing 80->75 C bed transition")
    if active_object is not None:
        fail(end_line, "object selection left active")
    return {
        "purpose": "T005 static candidate gate; NOT PHYSICAL PRINT RELEASE",
        "gcode_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "commands": dict(commands),
        "layer_count": layer_count,
        "deposited_layer_count": len(deposited_layers),
        "prime_deposition_segments": prime_depositions,
        "object_deposition_segments": object_depositions,
        "scarf_deposition_segments": scarf_depositions,
        "axis_ranges_mm": ranges,
        "deposited_axis_ranges_mm": deposited_ranges,
        "maximum_deposited_z_mm": max_deposited_z,
        "conservative_speed_caps_mm_s": SPEED_LIMITS,
        "firmware_snapshot": "historical T005 numerical assumptions only; no live firmware evidence",
        "manual_M203_mm_s": {"X": 500, "Y": 500, "Z": 6, "E": 60},
        "manual_M201_mm_s2": ACCEL_LIMITS,
        "required_speed_and_flow_percent": 100,
        "peak_feed_mm_min": peak_feed,
        "peak_component_speed_mm_s": peak_speed,
        "peak_acceleration_mm_s2": peak_acceleration,
        "peak_component_acceleration_mm_s2": peak_axis_acceleration,
        "peak_volumetric_rate_mm3_s": peak_vol,
        "peak_deposited_e_per_path_mm": peak_ratio,
        "max_retraction_debt_mm": peak_debt,
        "total_retracted_mm": total_retracted,
        "total_recovered_mm": total_recovered,
        "final_state": {
            "position_mm": position, "homed_xyz": homed, "millimetres": units,
            "absolute_xyz": absolute, "relative_e": relative_e,
            "path_acceleration_mm_s2": path_acceleration,
            "retract_acceleration_mm_s2": retract_acceleration,
            "nozzle_target_c": nozzle, "bed_target_c": bed, "fan_pwm": fan,
            "motors_disabled": disabled, "retraction_debt_mm": debt,
            "active_object": active_object, "phase": phase,
        },
        "errors": errors,
        "error_count": error_count,
        "errors_truncated": error_count > len(errors),
        "passed": error_count == 0,
        "limitations": [
            "No printer commands are sent. Endstop locations and real firmware are assumed.",
            "Static context comments do not validate geometry, material or print quality.",
            "Actual temperatures, motion, maximum acceleration and physical readiness remain unverified.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("report", type=Path, nargs="?", help="optional JSON report path")
    parser.add_argument("--output", type=Path, help="optional JSON report path")
    args = parser.parse_args()
    if args.report and args.output:
        parser.error("specify report path once")
    try:
        # newline='' preserves source bytes for the hash for normal UTF-8 G-code.
        with args.input.open(encoding="utf-8", newline="") as handle:
            result = check_text(handle.read())
    except (OSError, UnicodeError) as exc:
        result = {"passed": False, "errors": [f"cannot read input: {exc}"]}
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output or args.report:
        try:
            # Never truncate an input, existing report, symlink or another file.
            with (args.output or args.report).open("x", encoding="utf-8") as handle:
                handle.write(payload)
        except OSError as exc:
            parser.exit(2, f"cannot create new report: {exc}\n")
    print(payload, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
