from __future__ import annotations

import json
import os
import re
import math
import zipfile
import stat
from pathlib import Path
from html import escape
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


# Original native JSON import and per-mode writer, with the public preview
# contract preserved. This route deliberately does not register a profile.
_PROFILE_KEY=re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}\Z")
_RESERVED={"CON","PRN","AUX","NUL"}|{f"{p}{i}" for p in ("COM","LPT") for i in range(1,10)}
_KINDS={"dimmer","red","green","blue","white","amber","uv","pan","pan_fine",
        "tilt","tilt_fine","move_speed_slowfast","move_speed_fastslow","strobe",
        "dimmer_strobe","color_wheel","gobo_wheel","haze","fan","constant"}


def _key(value):
    if (type(value) is not str or not _PROFILE_KEY.fullmatch(value)
            or value.upper() in _RESERVED):
        raise ValueError("invalid fixture profile key")
    return value


def _json_label(value,*,empty=False,multiline=False,limit=1024):
    whitespace="\t\r\n" if multiline else ""
    if (type(value) is not str or len(value)>limit or (not empty and not value.strip())
            or any((ord(c)<32 or ord(c)==127) and c not in whitespace for c in value)):
        raise ValueError("invalid profile label")
    return value


def _unique_pairs(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise ValueError("duplicate JSON key")
        out[k]=v
    return out


def _invalid_constant(_):
    raise ValueError("nonfinite JSON value")


def _byte(value):
    if type(value) is not int or not 0<=value<=255:
        raise ValueError("invalid channel byte")
    return value


def _json_object(value):
    if type(value) is not dict:
        raise ValueError("invalid profile object")
    # Reject nested non-finite numbers, including overflow exponent values.
    return json.loads(json.dumps(value,ensure_ascii=False,allow_nan=False))


def _labels(value,limit):
    if type(value) is not list or len(value)>limit:
        raise ValueError("invalid profile list")
    return [_json_label(x) for x in value]


def _json_profile(raw,path):
    allowed={"schema","enabled","hardware_verified","key","name","manufacturer","model",
             "mode","channels","fixture_type","capabilities","mapping","source","warnings","metadata"}
    if type(raw) is not dict or set(raw)-allowed:
        raise ValueError("invalid native profile fields")
    if raw.get("schema") not in (None,"jolight-generic-fixture/v1","jolight-qxf-preview/v1",
                                 "jolight-gdtf-preview/v1","jolight-jolight-json-preview/v1"):
        raise ValueError("unsupported native profile schema")
    for flag in ("enabled","hardware_verified"):
        if flag in raw and type(raw[flag]) is not bool:
            raise ValueError("invalid declared profile flag")
    key=_key(raw.get("key"))
    channels=raw.get("channels")
    if type(channels) is not int or not 1<=channels<=512:
        raise ValueError("invalid channel count")
    source_mapping=raw.get("mapping")
    if type(source_mapping) is not list or len(source_mapping)>channels:
        raise ValueError("invalid channel mapping")
    mapping=[]; used=set()
    warnings=_labels(raw.get("warnings",[]),1024)
    for row in source_mapping:
        if type(row) is not dict or set(row)-{"number","kind","name","minimum","maximum",
                                           "safe_value","unverified_default","params","source_ranges"}:
            raise ValueError("unsupported channel fields")
        n=row.get("number")
        if type(n) is not int or not 1<=n<=channels or n in used:
            raise ValueError("invalid or duplicate channel offset")
        used.add(n)
        kind=_json_label(row.get("kind"))
        lo,hi=_byte(row.get("minimum",0)),_byte(row.get("maximum",255))
        if lo>hi:
            raise ValueError("invalid channel range")
        declared=_byte(row.get("unverified_default",row.get("safe_value",0)))
        if "safe_value" in row and _byte(row["safe_value"])!=declared:
            raise ValueError("conflicting channel defaults")
        item={"number":n,"kind":kind,"unverified_default":declared}
        if "name" in row:item["name"]=_json_label(row["name"],empty=True)
        for k,v in (("minimum",lo),("maximum",hi)):
            if k in row:item[k]=v
        params=_json_object(row.get("params",{}))
        if kind not in _KINDS:
            if not params.get("unsupported") is True:
                warnings.append(f"Kanal {n}: Unbekannte Kanalart; Zuordnung ungeprüft.")
            params["unsupported"]=True
        if params:item["params"]=params
        if "source_ranges" in row:
            ranges=row["source_ranges"]
            if type(ranges) is not list or len(ranges)>256:
                raise ValueError("invalid declared source ranges")
            for r in ranges:
                if type(r) is not dict or set(r)-{"min","max","label","rgb"}:
                    raise ValueError("invalid source range")
                if _byte(r.get("min"))>_byte(r.get("max")):
                    raise ValueError("invalid source range")
                if "label" in r:_json_label(r["label"],empty=True,multiline=True,limit=1024*1024)
                if "rgb" in r:
                    if type(r["rgb"]) is not list or len(r["rgb"])!=3:
                        raise ValueError("invalid source color")
                    for v in r["rgb"]:_byte(v)
            item["source_ranges"]=ranges
        mapping.append(item)
    metadata=_json_object(raw.get("metadata",{}))
    metadata["unassigned_offsets"]=sorted(set(range(1,channels+1))-used)
    for k in ("pan_degrees","tilt_degrees"):
        if k in metadata and (type(metadata[k]) not in (int,float) or
                not math.isfinite(metadata[k]) or metadata[k]<=0):
            raise ValueError("invalid declared focus angle")
    if metadata["unassigned_offsets"] and "Nicht zugewiesene Kanäle bleiben ungeprüft." not in warnings:
        warnings.append("Nicht zugewiesene Kanäle bleiben ungeprüft.")
    return ImportedProfile(key,_json_label(raw.get("name",key)),
              _json_label(raw.get("manufacturer",""),empty=True),
              _json_label(raw.get("model",""),empty=True),
              _json_label(raw.get("mode",""),empty=True),channels,
              _json_label(raw.get("fixture_type","Fixture")),
              _labels(raw.get("capabilities",[]),512),sorted(mapping,key=lambda x:x["number"]),
              "jolight-json",Path(path).name,warnings,metadata)


def import_fixture_file(path):
    path=Path(path)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("regular fixture definition required")
    ext=path.suffix.lower()
    if ext==".qxf":return import_qxf(str(path))
    if ext==".gdtf":return import_gdtf(str(path))
    if ext==".json":
        with path.open("rb") as stream:
            raw=stream.read(1024*1024+1)
        if len(raw)>1024*1024:
            raise ValueError("native profile exceeds 1 MiB")
        document=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        return [_json_profile(document,path)]
    raise ValueError("QXF, GDTF or native JoLight JSON expected")


def _export_payload(profile):
    if not isinstance(profile,ImportedProfile):
        raise ValueError("imported profile required")
    _key(profile.key)
    if profile.source_format not in ("qxf","gdtf","jolight-json"):
        raise ValueError("unknown preview source format")
    data=profile.as_json()
    if any("safe_value" in item for item in data["mapping"]):
        raise ValueError("unverified preview must not declare safe channel values")
    encoded=(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+"\n").encode()
    if len(encoded)>1024*1024:
        raise ValueError("preview exceeds 1 MiB")
    return profile.key+".json",encoded


def _write_new(path,raw):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_BINARY",0),0o600)
    with os.fdopen(fd,"wb") as handle:
        if handle.write(raw)!=len(raw):
            raise OSError("incomplete preview write")
        handle.flush()
        os.fsync(handle.fileno())
    return Path(path)


def write_imported_profile(profile,directory):
    """Export a new disabled preview inside an explicitly existing directory."""
    name,raw=_export_payload(profile)
    directory=Path(directory)
    if not stat.S_ISDIR(directory.lstat().st_mode):
        raise ValueError("regular preview directory required")
    return _write_new(directory/name,raw)


def write_imported_profiles(profiles,directory):
    """All modes to one new private directory; never replace existing files."""
    payloads=[_export_payload(p) for p in profiles]
    if not 1<=len(payloads)<=32 or len({p[0].casefold() for p in payloads})!=len(payloads):
        raise ValueError("empty or ambiguous fixture mode export")
    directory=Path(directory)
    directory.mkdir(mode=0o700,parents=False,exist_ok=False)
    return [_write_new(directory/name,raw) for name,raw in payloads]


def write_import_report(profiles,path):
    """Original fixture import HTML report; all values are unverified."""
    sections=[]
    for p in profiles:
        rows=[]
        for c in p.mapping:
            values=(c["number"],c.get("name",""),c["kind"],c.get("unverified_default","—"),
                    json.dumps(c.get("source_ranges",[]),ensure_ascii=False))
            rows.append("<tr>"+"".join(f"<td>{escape(str(v))}</td>" for v in values)+"</tr>")
        warnings="".join(f"<li>{escape(w)}</li>" for w in p.warnings) or "<li>Keine Importwarnung erkannt; dennoch ungeprüft.</li>"
        sections.append(f"<section><h2>{escape(p.name)}</h2><p>{p.channels} Kanäle · {escape(p.source_format)} · Ungeprüft, deaktiviert</p>"
            f"<table><tr><th>Ch</th><th>Name</th><th>JoLight-Kind</th><th>Ungeprüfter Rückfallwert</th><th>Deklarierte Bereiche</th></tr>{''.join(rows)}</table><ul>{warnings}</ul></section>")
    doc="""<!doctype html><html lang="de"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><title>JoLight – Fixture Import</title>
<style>body{font:14px Segoe UI,Arial;background:#111;color:#eee;margin:28px;max-width:1300px}section{background:#1b1b1b;padding:16px;margin:16px 0;border-radius:12px}table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #444;text-align:left;overflow-wrap:anywhere}</style>
<body><h1>JoLight – Fixture Import</h1><p>Ungeprüfte Deklarationen, keine sichere Steuerung, keine aktive Registrierung oder Geräteausgabe.</p>"""+''.join(sections)+"</body></html>"
    return _write_new(path,doc.encode("utf-8"))


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Lokaler QXF/GDTF/JSON-Import, ohne Geräteausgabe")
    parser.add_argument("fixture", help="Eigene QXF-, GDTF- oder JoLight-JSON-Datei")
    parser.add_argument("--export-dir",type=Path,help="New private preview directory")
    parser.add_argument("--html-output",type=Path,help="New private HTML report")
    args = parser.parse_args()
    try:
        profiles=import_fixture_file(args.fixture)
        if args.export_dir is not None:
            write_imported_profiles(profiles,args.export_dir)
        if args.html_output is not None:
            write_import_report(profiles,args.html_output)
        print(json.dumps({"schema": f"jolight-{profiles[0].source_format}-report/v1",
                          "profiles": [p.as_json() for p in profiles]},
                         ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        parser.exit(2,"Fixturedefinition oder Ausgabe ungültig; kein bestehendes Profil überschrieben.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
