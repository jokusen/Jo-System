from __future__ import annotations

import json
import os
import re
import math
import zipfile
import stat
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
            'schema': f'jolight-{self.source_format}-preview/v1', 'key': self.key, 'name': self.name, 'manufacturer': self.manufacturer,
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



def _gdtf_attribute_kind(attr: str) -> str | None:
    a = attr.lower()
    # Restrict the original heuristics to clear attribute names. In particular,
    # PanTiltSpeed and rotation/macro functions are not position channels.
    if a in ('pan', 'tilt', 'dimmer'):
        return a
    for letter, kind in (('r','red'), ('g','green'), ('b','blue'), ('w','white')):
        if a in (f'coloradd_{letter}', f'colouradd_{letter}'):
            return kind
    if re.fullmatch(r'(?:shutter|strobe)[0-9]*', a): return 'strobe'
    if re.fullmatch(r'gobo[0-9]*', a): return 'gobo_wheel'
    if re.fullmatch(r'colou?r[0-9]*', a): return 'color_wheel'
    return None


def _gdtf_description(path: str) -> ET.Element:
    try:
        with open(path, 'rb') as handle:
            if handle.seek(0, os.SEEK_END) > 32 * 1024 * 1024:
                raise ValueError('GDTF überschreitet 32 MiB')
            handle.seek(0)
            with zipfile.ZipFile(handle) as archive:
                infos = archive.infolist()
                if len(infos) > 2048:
                    raise ValueError('Zu viele GDTF-Archiveinträge')
                matches = [i for i in infos
                           if i.filename.replace('\\', '/').rsplit('/', 1)[-1].casefold() == 'description.xml']
                if len(matches) != 1 or matches[0].filename != 'description.xml':
                    raise ValueError('Genau eine description.xml im Archivwurzelverzeichnis erwartet')
                info = matches[0]
                file_type = stat.S_IFMT(info.external_attr >> 16)
                if info.is_dir() or file_type not in (0, stat.S_IFREG) or info.flag_bits & 1:
                    raise ValueError('Ungültiger GDTF-Deskriptoreintrag')
                if info.file_size > 1024 * 1024:
                    raise ValueError('GDTF-Deskriptor überschreitet 1 MiB')
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ValueError('Nicht unterstützte GDTF-Kompression')
                # Only this entry is decompressed in memory. No extraction.
                with archive.open(info) as descriptor:
                    raw = descriptor.read(1024 * 1024 + 1)
                if len(raw) != info.file_size or len(raw) > 1024 * 1024:
                    raise ValueError('Ungültige GDTF-Deskriptorgröße')
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
        raise ValueError('Ungültiges GDTF-Archiv') from exc
    xml = raw.decode('utf-8-sig')
    if '\x00' in xml or re.search(r'<!\s*(DOCTYPE|ENTITY)', xml, re.IGNORECASE):
        raise ValueError('DTD/Entity-Deklarationen sind nicht zugelassen')
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('Ungültiges GDTF-XML') from exc
    if _local(root.tag) != 'GDTF' or sum(1 for _ in root.iter()) > 12000:
        raise ValueError('Ungültiger GDTF-Deskriptor')
    return root


def import_gdtf(path: str) -> list[ImportedProfile]:
    root = _gdtf_description(path)
    fixtures = _children(root, 'FixtureType')
    if len(fixtures) != 1:
        raise ValueError('Genau ein GDTF-FixtureType erwartet')
    fixture = fixtures[0]
    if _first(fixture, 'GeometryReference') is not None:
        raise ValueError('GDTF-Geometriereferenzen noch nicht unterstützt')
    manufacturer = fixture.attrib.get('Manufacturer', 'Unknown')
    model = fixture.attrib.get('LongName') or fixture.attrib.get('Name') or fixture.attrib.get('ShortName') or os.path.splitext(os.path.basename(path))[0]
    containers = _children(fixture, 'DMXModes')
    if len(containers) != 1:
        raise ValueError('Genau ein GDTF-DMXModes-Abschnitt erwartet')
    modes = _children(containers[0], 'DMXMode')
    if not 1 <= len(modes) <= 32:
        raise ValueError('1–32 GDTF-DMX-Modi erwartet')
    out = []
    keys = set()
    cmap = {'pan':'position.pan','tilt':'position.tilt','dimmer':'dimmer',
            'red':'color.rgb','green':'color.rgb','blue':'color.rgb','white':'color.white',
            'strobe':'strobe','gobo_wheel':'gobo','color_wheel':'color.wheel'}
    for mode in modes:
        mode_name = mode.attrib.get('Name', 'Mode')
        if any(len(v) > 1024 for v in (manufacturer, model, mode_name)):
            raise ValueError('GDTF-Identitätsfeld zu lang')
        mapping = []; warnings = []; caps = set(); used = set(); virtual = 0
        groups = _children(mode, 'DMXChannels')
        if len(groups) != 1:
            raise ValueError('Genau ein DMXChannels-Abschnitt je Modus erwartet')
        for dmx in _children(groups[0], 'DMXChannel'):
            if dmx.attrib.get('DMXBreak', '1') != '1':
                raise ValueError('Nur GDTF-DMXBreak 1 wird unterstützt')
            offset = dmx.attrib.get('Offset')
            if offset == 'None':
                virtual += 1
                continue
            if offset is None:
                raise ValueError('Fehlender GDTF-Offset')
            try:
                offsets = [int(part.strip()) for part in offset.split(',')]
            except ValueError as exc:
                raise ValueError('Ungültiger GDTF-Offset') from exc
            if (not 1 <= len(offsets) <= 4 or any(not 1 <= n <= 512 for n in offsets)
                    or len(set(offsets)) != len(offsets) or used.intersection(offsets)):
                raise ValueError('Ungültige oder mehrdeutige GDTF-Offsets')
            used.update(offsets)
            logical = _children(dmx, 'LogicalChannel')
            functions = [f for l in logical for f in _children(l, 'ChannelFunction')]
            attrs = [(f.attrib.get('Attribute') or '').split('.')[-1] for f in functions]
            logical_attr = (logical[0].attrib.get('Attribute','').split('.')[-1] if len(logical)==1 else '')
            attr = attrs[0] if len(attrs)==1 and attrs[0] else logical_attr
            if len(attr) > 1024 or any(len(a)>1024 for a in attrs):
                raise ValueError('GDTF-Attribut zu lang')
            # Multi-function channels cannot be reduced to the first function.
            kind = _gdtf_attribute_kind(attr) if len(logical)==1 and len(functions)==1 else None
            if attrs and logical_attr and attrs[0] and logical_attr != attrs[0]:
                kind = None
            base = offsets[0]
            if kind is None:
                warnings.append(f'Kanal {base}: GDTF-Attribut nicht eindeutig unterstützt; keine geprüfte Zuordnung.')
            for index, n in enumerate(offsets):
                label = attr or f'Channel {base}'
                candidate = kind if index == 0 else kind+'_fine' if index == 1 and kind in ('pan','tilt') else None
                entry = {'number':n, 'name':label if index==0 else f'{label} Byte {index+1}',
                         'kind':candidate or 'constant', 'unverified_default':0}
                if candidate is None:
                    entry['params'] = {'unsupported':True, 'source_attribute':attr}
                    if index == 0:
                        entry['params']['source_function_attributes'] = attrs
                    else:
                        warnings.append(f'Kanal {n}: zusätzliches Datenbyte nicht unterstützt.')
                mapping.append(entry)
            if kind in cmap:
                caps.add(cmap[kind])
        if not used:
            raise ValueError('GDTF-Modus enthält keine physischen DMX-Kanäle')
        maxch = max(used)
        key = _slug(f'gdtf_{manufacturer}_{model}_{mode_name}')
        if key in keys:
            raise ValueError('Mehrdeutige GDTF-Moduskennung')
        keys.add(key)
        if virtual:
            warnings.append(f'{virtual} virtuelle Kanäle nicht ausgewertet.')
        out.append(ImportedProfile(key, f'{manufacturer} {model} – {mode_name}', manufacturer, model, mode_name,
                                   maxch, 'GDTF Fixture', sorted(caps), sorted(mapping,key=lambda x:x['number']),
                                   'gdtf', os.path.basename(path), warnings,
                                   metadata={'virtual_channels':virtual, 'unassigned_offsets': sorted(set(range(1,maxch+1))-used),
                                             'geometry_verified':False, 'channel_functions_verified':False}))
    return out


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Lokale QXF/GDTF-Importvorschau, ohne Geräteausgabe")
    parser.add_argument("fixture", help="Eigene QXF- oder GDTF-Datei")
    args = parser.parse_args()
    try:
        ext = os.path.splitext(args.fixture)[1].lower()
        if ext == ".qxf":
            profiles = import_qxf(args.fixture)
        elif ext == ".gdtf":
            profiles = import_gdtf(args.fixture)
        else:
            raise ValueError("QXF oder GDTF erwartet")
        print(json.dumps({"schema": f"jolight-{profiles[0].source_format}-report/v1",
                          "profiles": [p.as_json() for p in profiles]},
                         ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Fixturedefinition nicht ausgewertet: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
