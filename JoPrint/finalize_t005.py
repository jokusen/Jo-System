# SPDX-License-Identifier: EUPL-1.2
"""Compare finite T005 candidates offline; never grants print release."""
from pathlib import Path
import argparse, hashlib, json, math, re
from decimal import Decimal
if __package__:
    from .check_t005_gcode import check_text
    from .t005_flow import transform
else:
    from check_t005_gcode import check_text
    from t005_flow import transform

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def save(p, d):
    with p.open('x', encoding='utf-8') as stream:
        json.dump(d, stream, indent=2, allow_nan=False, sort_keys=True)
        stream.write('\n')

def value(v):
    return v[0] if isinstance(v, list) and len(v) == 1 else v

def validate_effective(s, variant, snapshot):
    if variant not in ('aligned', 'scarf'):
        raise ValueError('unknown variant')
    expected = {'layer_height': '0.2', 'initial_layer_print_height': '0.24', 'nozzle_diameter': '0.4', 'nozzle_temperature': '235', 'nozzle_temperature_initial_layer': '235', 'hot_plate_temp': '75', 'hot_plate_temp_initial_layer': '80', 'retraction_length': '6', 'filament_flow_ratio': '1', 'print_flow_ratio': '1', 'first_layer_flow_ratio': '1', 'seam_position': 'aligned', 'seam_slope_type': 'none' if variant == 'aligned' else 'external', 'travel_speed_z': '6', 'emit_machine_limits_to_gcode': '0', 'filament_max_volumetric_speed': '4.85', 'travel_speed': '6', 'default_acceleration':'60', 'initial_layer_acceleration':'60', 'outer_wall_acceleration':'60'}
    # Both Orca normal/silent mode limits must describe the manual firmware
    # snapshot, never a firmware-limit command or an enlarged physical envelope.
    speeds = {'X': 500, 'Y': 500, 'Z': 6, 'E': 60}
    accelerations = {'X': 3000, 'Y': 2000, 'Z': 60, 'E': 10000}
    if (snapshot['evidence_type'] != 'manual_user_confirmed_snapshot'
            or snapshot['commands']['M203'] != speeds
            or snapshot['commands']['M201'] != accelerations
            or snapshot['commands']['M220']['feedrate_percent'] != 100
            or snapshot['commands']['M221']['flow_percent'] != 100
            or snapshot['commands']['M200']['S'] != 0
            or snapshot['policy']['conservative_print_volume_mm'] != {'X':210,'Y':210,'Z':205}):
        raise ValueError('manual firmware snapshot differs from reviewed T005 basis')
    for prefix, limits in [('machine_max_speed_', speeds), ('machine_max_acceleration_', accelerations)]:
        for axis, limit in limits.items():
            key = prefix + axis.lower()
            if s.get(key) != [str(limit), str(limit)]:
                raise ValueError((key, s.get(key), [str(limit), str(limit)]))
    if s.get('printable_height') != '205' or s.get('printable_area') != ['0x0','210x0','210x210','0x210']:
        raise ValueError('conservative geometry must remain 210x210x205')
    for k, want in expected.items():
        if not value(s.get(k)) == want:
            raise ValueError((k, s.get(k), want))

def compare_effective_pair(effectives):
    diff = {k: [effectives[0].get(k), effectives[1].get(k)] for k in set(effectives[0]) | set(effectives[1]) if effectives[0].get(k) != effectives[1].get(k)}
    if not (set(diff) <= {'name','printer_settings_id','print_settings_id','seam_slope_type'} and value(effectives[0].get('seam_slope_type')) == 'none' and value(effectives[1].get('seam_slope_type')) == 'external'):
        raise ValueError(('effective profile pair mismatch',diff))
    return diff

def _parse_json(raw):
    def pairs(items):
        result = {}
        for key, val in items:
            if key in result:
                raise ValueError('duplicate JSON key')
            result[key] = val
        return result

    def reject_constant(value):
        raise ValueError('nonfinite JSON value: ' + value)

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError('nonfinite JSON value')
        return number

    return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                      parse_constant=reject_constant, parse_float=finite_float)


def _read_json(path):
    return _parse_json(path.read_bytes())


def _first_layer_commands(text):
    layer = 0
    out = []
    for line in text.split('\n'):
        code, sep, comment = line.partition(';')
        code = code.strip()
        if not code and sep and comment.strip() == 'LAYER_CHANGE':
            layer += 1
        if layer >= 2:
            break
        if code and code.split()[0] != 'M73':
            out.append(' '.join(code.split()))
    return out


def _validated_variant(run, variant, snapshot):
    v = run / variant
    files = list((v / 'output').glob('*.gcode.disabled'))
    if len(files) != 1:
        raise ValueError('one native disabled output expected for ' + variant)
    native = files[0]
    raw = native.read_bytes().decode('utf-8')
    settings = _read_json(v / 'effective-settings.json')
    result = _read_json(v / 'output/result.json')
    plates = result.get('sliced_plates')
    if ((v / 'exit-code.txt').read_text().strip() != '0'
            or type(result.get('return_code')) is not int
            or result['return_code'] != 0
            or result.get('strict_mode') is not True
            or result.get('warnings') != []
            or not isinstance(plates, list) or len(plates) != 1
            or not isinstance(plates[0], dict) or plates[0].get('warning_message')):
        raise ValueError('T005 slicer verification failed')
    validate_effective(settings, variant, snapshot)
    levels = re.findall(r'^;Z:([\d.]+)\r?$', raw, re.M)
    if len(levels) != 45 or any(
        abs(Decimal(z) - (Decimal('0.24') + i * Decimal('0.2'))) >= Decimal('0.00001')
        for i, z in enumerate(levels)
    ):
        raise ValueError('T005 layer marker verification failed')
    report = check_text(raw)
    if not report['passed'] or report['layer_count'] != 45 or report['deposited_layer_count'] != 45:
        raise ValueError('native static gate failed')
    patched, audit = transform(raw)
    report103 = check_text(patched)
    if not report103['passed']:
        raise ValueError('candidate static gate failed')
    original_lines = raw.split('\n')
    modified_lines = patched.split('\n')
    if len(original_lines) != len(modified_lines):
        raise ValueError('candidate line count changed')
    selected = set(audit['changed_lines'])
    for i, (before, after) in enumerate(zip(original_lines, modified_lines), 1):
        if i not in selected:
            if before != after:
                raise ValueError('unselected line changed')
        else:
            # Compare exactly one E token in the executable portion, not comments.
            mask = re.compile(r'(?<!\S)E([-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))(?=\s|$)')
            bcode, bsep, bcomment = before.partition(';')
            acode, asep, acomment = after.partition(';')
            bm, am = list(mask.finditer(bcode)), list(mask.finditer(acode))
            if (len(bm) != 1 or len(am) != 1 or bsep != asep or bcomment != acomment
                    or mask.sub('E#', bcode) != mask.sub('E#', acode)
                    or abs(Decimal(am[0][1]) - Decimal(bm[0][1]) * Decimal('1.03')) > Decimal('0.0000005')):
                raise ValueError('candidate differs beyond selected E scaling')
    return settings, raw, patched, audit, report, report103


def main(run, snapshot_path, destination):
    """Read caller-owned candidate files; write to a new local directory only."""
    run = Path(run).resolve()
    snapshot_path = Path(snapshot_path)
    dest = Path(destination)
    snapshot_raw = snapshot_path.read_bytes()
    snapshot = _parse_json(snapshot_raw)
    variants = {variant: _validated_variant(run, variant, snapshot)
                for variant in ('aligned', 'scarf')}
    diff = compare_effective_pair([variants[v][0] for v in ('aligned', 'scarf')])
    same_first = _first_layer_commands(variants['aligned'][1]) == _first_layer_commands(variants['scarf'][1])
    if not same_first:
        raise ValueError('unexpected first-layer pair mismatch')
    # No output directory, even partial, is created before both variants pass.
    dest.mkdir(exist_ok=False)
    summaries = {}
    for variant, (_, raw, patched, audit, report, report103) in variants.items():
        native = dest / f'T005_{variant}_NATIVE_FLOW100_NOT_PRINT_RELEASED.gcode.disabled'
        candidate = dest / f'T005_{variant}_OBJECT_FLOW103_NOT_PRINT_RELEASED.gcode.disabled'
        for target, content in ((native, raw), (candidate, patched)):
            with target.open('xb') as f:
                f.write(content.encode('utf-8'))
        save(dest / (variant + '-native-gate.json'), report)
        save(dest / (variant + '-flow103-gate.json'), report103)
        save(dest / (variant + '-flow-audit.json'), audit)
        summaries[variant] = {'native': native.name, 'native_sha256': sha(native),
                              'candidate': candidate.name, 'candidate_sha256': sha(candidate),
                              'flow_audit': {k: v for k, v in audit.items() if k != 'changed_lines'}}
    summary = {'status': 'NOT_PRINT_RELEASED', 'firmware_snapshot_sha256': hashlib.sha256(snapshot_raw).hexdigest(),
               'profile_pair_differences': diff,
               'native_first_layer_commands_identical_excluding_M73': same_first,
               'variants': summaries, 'physical_print_validation': False,
               'release_blockers': ['Hotend suitability, physical clearance and actual firmware are not verified',
                                    'No physical print or seam-quality comparison performed']}
    save(dest / 'summary.json', summary)
    save(dest / 'sha256.json', {p.name: sha(p) for p in sorted(dest.iterdir()) if p.is_file()})
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--snapshot', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        result = main(args.run, args.snapshot, args.output)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, IndexError) as exc:
        parser.exit(1, f'Comparison refused: {exc}\n')
    print(json.dumps(result, indent=2, allow_nan=False, sort_keys=True))
