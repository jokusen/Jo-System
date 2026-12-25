from __future__ import annotations

import json
import os
import re
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field


def _local(tag: str) -> str:
    return tag.rsplit('}', 1)[-1]


def _slug(text: str) -> str:
    s = re.sub(r'[^a-z0-9]+', '_', text.lower()).strip('_')
    return s or 'fixture'


def _children(node: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in list(node) if _local(c.tag) == name]


def _first(node: ET.Element, name: str) -> ET.Element | None:
    for e in node.iter():
        if _local(e.tag) == name:
            return e
    return None


def _text(node: ET.Element, name: str, default: str = '') -> str:
    e = _first(node, name)
    return (e.text or '').strip() if e is not None else default


_COLOR_WORDS = {
    'white': (255, 255, 255), 'weiss': (255, 255, 255), 'open': (255, 255, 255),
    'red': (255, 0, 0), 'rot': (255, 0, 0), 'green': (0, 255, 0), 'gruen': (0, 255, 0),
    'blue': (0, 80, 255), 'blau': (0, 80, 255), 'yellow': (255, 235, 0), 'gelb': (255, 235, 0),
    'orange': (255, 120, 0), 'amber': (255, 150, 0), 'pink': (255, 0, 180), 'magenta': (255, 0, 255),
    'cyan': (0, 255, 255), 'turquoise': (0, 255, 255), 'turkis': (0, 255, 255), 'purple': (160, 0, 255),
}


def _label_rgb(label: str) -> tuple[int, int, int] | None:
    low = label.lower().replace('ü', 'u')
    hits = [rgb for word, rgb in _COLOR_WORDS.items() if word in low]
    if not hits:
        return None
    if len(hits) == 1:
        return hits[0]
    return tuple(int(sum(c[i] for c in hits) / len(hits)) for i in range(3))


def _map_preset(preset: str, name: str, group: str) -> str | None:
    p = (preset or '').lower()
    n = (name or '').lower()
    g = (group or '').lower()
    exact = {
        'positionpan': 'pan', 'positionpanfine': 'pan_fine',
        'positiontilt': 'tilt', 'positiontiltfine': 'tilt_fine',
        'intensitydimmer': 'dimmer', 'intensityred': 'red', 'intensitygreen': 'green',
        'intensityblue': 'blue', 'intensitywhite': 'white', 'intensityamber': 'amber',
        'intensityuv': 'uv', 'colorwheel': 'color_wheel', 'gobowheel': 'gobo_wheel',
        'speedpantiltfastslow': 'move_speed_fastslow', 'speedpantiltslowfast': 'move_speed_slowfast',
    }
    if p in exact:
        return exact[p]
    if 'xy speed' in n or 'pan tilt speed' in n or 'pan/tilt speed' in n: return 'move_speed_fastslow'
    if 'pan fine' in n: return 'pan_fine'
    if 'tilt fine' in n: return 'tilt_fine'
    if n == 'pan' or ('pan' in n and 'fine' not in n): return 'pan'
    if n == 'tilt' or ('tilt' in n and 'fine' not in n): return 'tilt'
    if 'dimmer' in n and 'strobe' not in n: return 'dimmer'
    if n in ('color mode','colour mode','color speed','colour speed'): return 'constant'
    if n in ('red', 'rot'): return 'red'
    if n in ('green', 'grün', 'gruen'): return 'green'
    if n in ('blue', 'blau'): return 'blue'
    if n in ('white', 'weiß', 'weiss'): return 'white'
    if 'haze' in n or 'fog' in n or 'dunst' in n: return 'haze'
    if 'fan' in n or 'wind' in n or 'lüfter' in n or 'lufter' in n: return 'fan'
    if 'gobo' in n: return 'gobo_wheel'
    if 'colour' in n or 'color wheel' in n or g == 'colour': return 'color_wheel'
    if 'strobe' in n or g == 'shutter': return 'strobe'
    if g == 'maintenance' or 'reset' in n: return 'constant'
    if 'auto' in n or 'sound' in n or 'music' in n: return 'constant'
    return None


def _caps_to_ranges(channel: ET.Element) -> list[dict]:
    out = []
    for cap in _children(channel, 'Capability'):
        try:
            lo = int(cap.attrib['Min']); hi = int(cap.attrib['Max'])
        except (ValueError, KeyError) as exc:
            raise ValueError('Ungültiger QXF-Kanalbereich') from exc
        if not 0 <= lo <= hi <= 255:
            raise ValueError('Ungültiger QXF-Kanalbereich')
        label = ''.join(cap.itertext()).strip()
        item = {'min': lo, 'max': hi, 'label': label}
        rgb = _label_rgb(label)
        if rgb is not None:
            item['rgb'] = list(rgb)
        out.append(item)
    return out


def _qxf_channel_spec(channel: ET.Element, number: int) -> tuple[dict, list[str]]:
    name = channel.attrib.get('Name', f'Channel {number}')
    preset = channel.attrib.get('Preset', '')
    group_el = _first(channel, 'Group')
    group = (group_el.text or '').strip() if group_el is not None else ''
    ranges = _caps_to_ranges(channel)
    kind = _map_preset(preset, name, group)
    warnings: list[str] = []
    safe = 0  # Original heuristic; never a verified safe output.
    params: dict = {}

    # Common combined dimmer/strobe channel: identify a dimmer range and a strobe range.
    lowname = name.lower()
    if 'dimmer' in lowname and 'strobe' in lowname:
        dim = next((r for r in ranges if 'dimmer' in r['label'].lower()), None)
        stro = next((r for r in ranges if 'strobe' in r['label'].lower()), None)
        if dim and stro:
            kind = 'dimmer_strobe'
            params = {'dimmer_min': dim['min'], 'dimmer_max': dim['max'],
                      'strobe_min': stro['min'], 'strobe_max': stro['max']}

    if kind == 'color_wheel':
        choices = [r for r in ranges if 'rgb' in r]
        if choices:
            params['choices'] = choices
        else:
            warnings.append(f'Kanal {number} {name}: Farbrad erkannt, aber keine Farben automatisch ableitbar.')
    elif kind == 'gobo_wheel':
        opens = [r for r in ranges if any(k in r['label'].lower() for k in ('open', 'offen', 'kein gobo', 'gobo 0'))]
        active = [r for r in ranges if r not in opens and 'shake' not in r['label'].lower()]
        params['open_value'] = (opens[0]['min'] + opens[0]['max']) // 2 if opens else safe
        if active:
            params['active_value'] = (active[0]['min'] + active[0]['max']) // 2
    elif kind == 'strobe':
        stro = next((r for r in ranges if 'strobe' in r['label'].lower()), None)
        if stro:
            params.update(minimum=stro['min'], maximum=stro['max'])
    elif kind == 'constant':
        if any(k in (name + ' ' + group).lower() for k in ('reset', 'maintenance', 'auto', 'sound', 'music')):
            params['dangerous'] = True
            warnings.append(f'Kanal {number} {name}: Steuerfunktion erkannt; Rückfallwert {safe} ist nicht geprüft.')

    if kind is None:
        kind = 'constant'
        params['unsupported'] = True
        warnings.append(f'Kanal {number} {name}: noch nicht semantisch unterstützt; Rückfallwert {safe} ist nicht geprüft.')

    spec = {'number': number, 'name': name, 'kind': kind, 'unverified_default': safe}
    if kind == 'strobe' and 'minimum' in params:
        spec['minimum'] = params.pop('minimum'); spec['maximum'] = params.pop('maximum')
    if params:
        spec['params'] = params
    if ranges:
        spec['source_ranges'] = ranges
    return spec, warnings


@dataclass
class ImportedProfile:
    key: str
    name: str
    manufacturer: str
    model: str
    mode: str
    channels: int
    fixture_type: str
    capabilities: list[str]
    mapping: list[dict]
    source_format: str
    source_file: str
    warnings: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    def as_json(self) -> dict:
        return {
            'schema': 'jolight-qxf-preview/v1', 'key': self.key, 'name': self.name, 'manufacturer': self.manufacturer,
            'model': self.model, 'mode': self.mode, 'channels': self.channels,
            'fixture_type': self.fixture_type, 'capabilities': self.capabilities,
            'mapping': self.mapping, 'source': {'format': self.source_format, 'file': self.source_file},
            'warnings': self.warnings, 'metadata': self.metadata, 'enabled': False, 'hardware_verified': False,
        }


def _focus_metadata(scope: ET.Element) -> dict:
    # Direct physical settings of this fixture or mode, never a sibling mode.
    focuses = _children(scope, 'Focus')
    for physical in _children(scope, 'Physical'):
        focuses.extend(_children(physical, 'Focus'))
    if len(focuses) > 1:
        raise ValueError('Mehrdeutige Fokuswinkel')
    metadata = {}
    if focuses:
        for source_key, target_key in (('PanMax', 'pan_degrees'), ('TiltMax', 'tilt_degrees')):
            if source_key not in focuses[0].attrib:
                continue
            try:
                value = float(focuses[0].attrib[source_key])
                if not math.isfinite(value) or value < 0:
                    raise ValueError('Ungültiger Fokuswinkel')
                if value > 0:
                    metadata[target_key] = value
            except (TypeError, ValueError) as exc:
                raise ValueError('Ungültiger Fokuswinkel') from exc
    return metadata


def import_qxf(path: str) -> list[ImportedProfile]:
    with open(path, 'rb') as handle:
        raw = handle.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('QXF überschreitet 1 MiB')
    xml = raw.decode('utf-8-sig')
    # QLC+ commonly uses an inert doctype with no DTD contents.
    xml = re.sub(r'<!DOCTYPE\s+FixtureDefinition\s*>', '', xml, count=1)
    if '\x00' in xml or re.search(r'<!\s*(DOCTYPE|ENTITY)', xml, re.IGNORECASE):
        raise ValueError('DTD/Entity-Deklarationen sind nicht zugelassen')
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('Ungültiges QXF-XML') from exc
    if _local(root.tag) != 'FixtureDefinition':
        raise ValueError('QXF FixtureDefinition erwartet')
    if sum(1 for _ in root.iter()) > 12000:
        raise ValueError('Zu viele XML-Elemente')
    manufacturer = _text(root, 'Manufacturer', 'Unknown')
    model = _text(root, 'Model', os.path.splitext(os.path.basename(path))[0])
    fixture_type = _text(root, 'Type', 'Fixture')
    if any(len(v) > 1024 for v in (manufacturer, model, fixture_type)):
        raise ValueError('QXF-Identitätsfeld zu lang')
    channel_nodes = {}
    for node in _children(root, 'Channel'):
        name = node.attrib.get('Name', '').strip()
        if not name or name in channel_nodes:
            raise ValueError('Fehlende oder doppelte QXF-Kanaldefinition')
        # Validate even unused channel definitions.
        _caps_to_ranges(node)
        channel_nodes[name] = node
    modes = _children(root, 'Mode')
    if len(modes) > 32:
        raise ValueError('Zu viele QXF-Modi')
    keys = set()
    expanded = 0
    if not modes:
        raise ValueError('QXF enthält keinen Mode.')
    out: list[ImportedProfile] = []
    physical_metadata = _focus_metadata(root)
    for mode in modes:
        mode_metadata = {**physical_metadata, **_focus_metadata(mode)}
        mode_name = mode.attrib.get('Name', 'Mode')
        if len(mode_name) > 1024:
            raise ValueError('QXF-Modusname zu lang')
        ordered: list[tuple[int, str]] = []
        for chref in _children(mode, 'Channel'):
            try:
                n = int(chref.attrib['Number']) + 1
            except (ValueError, KeyError) as exc:
                raise ValueError('Ungültige QXF-Kanalnummer') from exc
            ordered.append((n, (chref.text or '').strip()))
        ordered.sort()
        if not 1 <= len(ordered) <= 512 or [n for n, _ in ordered] != list(range(1, len(ordered)+1)):
            raise ValueError('Kanalnummern müssen eindeutig und lückenlos sein (1–512)')
        mapping=[]; warnings=[]; caps=set()
        for num, chname in ordered:
            node = channel_nodes.get(chname)
            # Bound repeated expansion of a single source definition across modes.
            if node is not None:
                expanded += sum(len(v or '') for v in node.itertext())
                expanded += sum(len(k)+len(v) for e in node.iter() for k,v in e.attrib.items())
            else:
                expanded += len(chname)
            expanded += 512
            if expanded > 2 * 1024 * 1024:
                raise ValueError('QXF-Vorschau zu groß')
            if node is None:
                mapping.append({'number': num, 'name': chname, 'kind': 'constant', 'unverified_default': 0,
                                'params': {'unsupported': True}})
                warnings.append(f'Kanal {num} {chname}: Definition nicht gefunden; Rückfallwert 0 ist nicht geprüft.')
                continue
            spec, w = _qxf_channel_spec(node, num)
            mapping.append(spec); warnings.extend(w)
            k=spec['kind']
            cmap={'pan':'position.pan','pan_fine':'position.pan','tilt':'position.tilt','tilt_fine':'position.tilt',
                  'dimmer':'dimmer','dimmer_strobe':'dimmer','red':'color.rgb','green':'color.rgb','blue':'color.rgb',
                  'white':'color.white','color_wheel':'color.wheel','gobo_wheel':'gobo','strobe':'strobe',
                  'haze':'haze','fan':'fan','move_speed_slowfast':'position.speed','move_speed_fastslow':'position.speed'}
            if k in cmap: caps.add(cmap[k])
        key = _slug(f'qxf_{manufacturer}_{model}_{mode_name}')
        if key in keys:
            raise ValueError('Mehrdeutige QXF-Moduskennung')
        keys.add(key)
        out.append(ImportedProfile(key, f'{manufacturer} {model} – {mode_name}', manufacturer, model, mode_name,
                                   max((n for n,_ in ordered), default=0), fixture_type, sorted(caps), mapping,
                                   'qxf', os.path.basename(path), warnings,mode_metadata))
    return out



def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Lokale QXF-Importvorschau, ohne Geräteausgabe")
    parser.add_argument("qxf", help="Eigene UTF-8-QXF-Datei")
    args = parser.parse_args()
    try:
        profiles = import_qxf(args.qxf)
        print(json.dumps({"schema": "jolight-qxf-report/v1",
                          "profiles": [p.as_json() for p in profiles]},
                         ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"QXF nicht ausgewertet: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
