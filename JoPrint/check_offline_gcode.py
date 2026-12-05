#!/usr/bin/env python3
"""Static gate for JoPrint's zero-temperature offline technical slices only."""
import collections, hashlib, json, re, sys
from pathlib import Path
run = Path(sys.argv[1]).resolve()
files = list((run / "output").glob("*.gcode")) + list((run / "output").glob("*.gcode.disabled"))
errors = []
if len(files) != 1:
    raise SystemExit("Expected exactly one offline G-code")
p = files[0]
allowed = {"G0","G1","G21","G90","G92","M73","M83","M104","M109","M140","M190","M106","M107","M204","M400"}
counts = collections.Counter()
bounds = {a: [] for a in "XYZ"}
relative_e = False
absolute_xyz = False
feed = 0.0
max_deposition_e = 0.0
for n, line in enumerate(p.read_text().splitlines(), 1):
    code = line.split(";", 1)[0].strip()
    if not code:
        continue
    op = code.split()[0]
    counts[op] += 1
    args = {k:float(v) for k,v in re.findall(r"([XYZEFSPR])([-+]?(?:\d*\.\d+|\d+))", code)}
    if op not in allowed:
        errors.append(f"{n}: unapproved offline command {op}")
    if op == "G90":
        absolute_xyz = True
    if op == "M83":
        relative_e = True
    if op == "G92" and any(a in args for a in "XYZ"):
        errors.append(f"{n}: XYZ coordinate reset unsupported in offline gate")
    if op in {"M104","M109","M140","M190"} and (args.get("S") != 0 or args.get("R",0) != 0):
        errors.append(f"{n}: nonzero or missing temperature target")
    if op == "M106" and args.get("S",255) != 0:
        errors.append(f"{n}: nonzero fan")
    if op in {"G0","G1"}:
        if not absolute_xyz or not relative_e:
            errors.append(f"{n}: unknown coordinate/extrusion mode")
        feed = args.get("F",feed)
        for a in "XYZ":
            if a in args:
                bounds[a].append(args[a])
                limit = 205 if a == "Z" else 210
                if not 0 <= args[a] <= limit:
                    errors.append(f"{n}: {a} outside documented stock envelope")
        if "E" in args and abs(args["E"]) > 6.01:
            errors.append(f"{n}: unexpected extrusion/retraction >6 mm")
        if args.get("E",0) > 0 and ("X" in args or "Y" in args):
            max_deposition_e = max(max_deposition_e,args["E"])
result = json.loads((run/"output/result.json").read_text())
settings = json.loads((run/"effective-settings.json").read_text())
if result.get("return_code") != 0 or result.get("warnings") or not result.get("strict_mode"):
    errors.append("Slicer result failed strict warning gate")
if settings.get("seam_slope_type") != "none":
    errors.append("Scarf seam still active")
if max_deposition_e <= 0:
    errors.append("No deposited paths")
report = {
    "purpose":"OFFLINE technical verification only - DO NOT PRINT",
    "gcode_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),
    "gcode_bytes":p.stat().st_size,
    "slicer_return_code":result.get("return_code"),
    "slicer_warnings":result.get("warnings"),
    "commands":dict(counts),
    "explicit_axis_ranges_mm":{a:[min(v),max(v)] for a,v in bounds.items() if v},
    "largest_positive_deposition_e_mm":max_deposition_e,
    "settings":{k:settings.get(k) for k in [
        "printer_settings_id","print_settings_id","filament_settings_id",
        "layer_height","initial_layer_print_height","filament_flow_ratio",
        "first_layer_flow_ratio","nozzle_temperature","nozzle_temperature_initial_layer",
        "hot_plate_temp","hot_plate_temp_initial_layer","seam_position","seam_slope_type",
        "retraction_length","retraction_speed","deretraction_speed","emit_machine_limits_to_gcode"]},
    "errors":errors,
    "passed":not errors,
    "limitation":"No physical, firmware, homing, hotend, dimensional or print-quality validation."
}
(run/"verification.json").write_text(json.dumps(report,indent=2)+"\n")
print(json.dumps(report,indent=2))
raise SystemExit(bool(errors))
