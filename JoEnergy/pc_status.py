# SPDX-License-Identifier: EUPL-1.2
"""Original JoEnergy PC report for local, explicit historical copies.

Reuse JoHealth observations rather than starting a second collector. The
original unattended-upgrades interpretation is applied to supplied copies
only. No systemctl, apt, sensor invocation, network, or restart authority.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys

from .grid_calendar import _json, _stable_input
from .grid_summary import _stamp

MAX_BYTES = 2*1024*1024
MAX_ROWS = 128
MAX_SAFE = 2**53-1
STATES = {'active','inactive','failed','activating','deactivating','reloading','not-configured'}


def _mapping(value):
    if value is None:
        return {}
    if not isinstance(value,dict):
        raise ValueError('object expected')
    return value


def _number(v,low=0,high=MAX_SAFE):
    if type(v) not in (int,float) or not low<=v<=high or not math.isfinite(v):
        return None
    return v


def _bytes(v):
    return v if type(v) is int and 0<=v<=MAX_SAFE else None


def _flag(v):
    return v if type(v) is bool else None


def _label(v,default):
    return v if isinstance(v,str) and 0<len(v)<=160 and v.isprintable() else default


def _rows(v):
    if v is None:
        return []
    if not isinstance(v,list) or len(v)>MAX_ROWS or any(not isinstance(row,dict) for row in v):
        raise ValueError('invalid rows or limit')
    return v


def _setting(text,key,choices):
    """Recognize only unambiguous single literal assignments, no include execution."""
    if not isinstance(text,str) or len(text)>MAX_BYTES:
        return None
    # Ignore ordinary block comments. An unterminated block is ambiguous.
    text=re.sub(r'/\*.*?\*/',' ',text,flags=re.S)
    if '/*' in text or '*/' in text:
        return None
    values=[]
    folded=key.casefold()
    components=folded.split('::')
    # APT can clear a whole ancestor scope, including a relative scope in
    # a copied nested block. Do not infer the effective value afterwards.
    scopes={'::'.join(components[i:j]) for i in range(len(components))
            for j in range(i+1,len(components)+1)}
    leaf=re.compile(r'(?<![A-Za-z0-9_.-])'+re.escape(components[-1])+r'(?![A-Za-z0-9_.-])',re.I)
    for line in text.splitlines():
        line=line.split('//',1)[0]
        if re.search(r'(?<!\w)#clear\b',line,re.I):
            directive=re.fullmatch(r'\s*#clear\s+(?:"([^"]*)"|([A-Za-z0-9_:.+-]+))\s*;\s*(?://.*)?',line,re.I)
            if not directive:
                return None
            scope=(directive[1] if directive[1] is not None else directive[2]).rstrip(':').casefold()
            if not scope or scope in scopes:
                return None
            continue
        line=line.split('#',1)[0].strip()
        if folded not in line.casefold():
            # A bare/quoted leaf can be a nested property. We intentionally
            # do not execute or interpret arbitrary APT scope syntax.
            if leaf.search(line):
                return None
            continue
        match=re.fullmatch(re.escape(key)+r'\s+"([^"\n]+)"\s*;',line,re.I)
        if not match or match[1] not in choices:
            return None
        values.append(choices[match[1]])
    # Multiple definitions might be overridden by other configuration.
    return values[0] if len(values)==1 else None


def _log_stamp(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d',value):
        return None
    try:
        datetime.strptime(value,'%Y-%m-%d %H:%M:%S')
        return value
    except ValueError:
        return None


START = ('Skript für automatische Systemaktualisierung wird gestartet', 'Starting unattended upgrades script')
RESULT = ('Alle Systemaktualisierungen installiert','keine Pakete gefunden','All upgrades installed',
          'No packages found that can be upgraded unattended')


def _log_evidence(text):
    start=result=previous=None
    start_index=result_index=None
    ordered=True
    if not isinstance(text,str) or len(text)>MAX_BYTES:
        return None,None,None
    for index,line in enumerate(text.splitlines()):
        match=re.fullmatch(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:[,.]\d+)?\s+INFO\s+(.*)',line)
        if not match:
            continue
        stamp=_log_stamp(match[1]);body=match[2]
        is_start=any(body==msg or body.startswith(msg+' ') or body.startswith(msg+'.') for msg in START)
        is_result=any(body==msg or body.startswith(msg+' ') or body.startswith(msg+'.') for msg in RESULT)
        if stamp is None or not (is_start or is_result):
            continue
        if previous is not None and stamp<previous:
            ordered=False
        previous=stamp
        if is_start:
            start=stamp;start_index=index
        if is_result:
            result=stamp;result_index=index
    return start,result,(result_index>start_index if ordered and start_index is not None and result_index is not None else None)


def parse_updates(evidence):
    """A copied config's literal value, not effective configuration or live health."""
    evidence=_mapping(evidence)
    start,result,since=_log_evidence(evidence.get('log'))
    return {'enabled':_setting(evidence.get('settings'),'APT::Periodic::Unattended-Upgrade',{'1':True,'0':False}),
            'automatic_reboot':_setting(evidence.get('config'),'Unattended-Upgrade::Automatic-Reboot',{'true':True,'false':False}),
            'reboot_required':_flag(evidence.get('reboot_required')),
            'last_start':start,'last_result':result,'result_since_start':since,'evidence':'copied_config'}


def _legacy_updates(raw):
    raw=_mapping(raw);start=_log_stamp(raw.get('last_start'));result=_log_stamp(raw.get('last_result'))
    return {'enabled':_flag(raw.get('enabled')),'automatic_reboot':_flag(raw.get('automatic_reboot')),
            'reboot_required':_flag(raw.get('reboot_required')),'last_start':start,'last_result':result,
            'result_since_start':None,'evidence':'legacy_report' if raw else 'unavailable'}


def _temperature(sensors):
    preferred={'cpu_c':[],'disk_c':[]}
    for path,temp in _mapping(sensors).items():
        v=_number(temp,-20,130)
        if not isinstance(path,str) or v is None:
            continue
        parts=path.split('/')
        if len(parts)!=3 or not parts[2].endswith('_input'):
            continue
        chip,label,_=parts
        if chip.startswith('coretemp') and label.lower().startswith('package'):
            preferred['cpu_c'].append(v)
        if chip.startswith('nvme') and label.lower()=='composite':
            preferred['disk_c'].append(v)
    return {name:round(max(values),1) if values else None for name,values in preferred.items()}


def _from_health(raw):
    ts=_number(raw.get('ts'),0,253402300799)
    if ts is None:
        raise ValueError('missing health sample time')
    extra=_mapping(raw.get('extra'));cpu=_mapping(extra.get('cpu'));swap=_mapping(extra.get('swap_io'))
    volumes=[]
    for name,row in _mapping(extra.get('mounts')).items():
        row=_mapping(row)
        volumes.append({'name':name,'mounted':True,'total_bytes':row.get('total_bytes'),
                        'available_bytes':row.get('free_bytes'),'used_bytes':row.get('used_bytes'),
                        'used_percent':row.get('used_percent')})
    network=_mapping(raw.get('network'));links=_mapping(extra.get('network_links'));interfaces=[]
    for name in sorted(set(network)|set(links)):
        counters=_mapping(network.get(name));link=_mapping(links.get(name));up=_flag(link.get('up'))
        interfaces.append({'name':name,'state':'up' if up is True else 'down' if up is False else 'unknown',
                           'rx_bytes':counters.get('recv'),'tx_bytes':counters.get('sent')})
    services=[]
    for name,item in _mapping(raw.get('services')).items():
        services.append({'name':name,'state':item.get('state') if isinstance(item,dict) else item})
    return {'as_of':datetime.fromtimestamp(ts,timezone.utc).isoformat(),'cpu_percent':raw.get('cpu_pct'),
            'cpu_cores':cpu.get('logical_cpus'),'load_average':raw.get('load'),'uptime_seconds':raw.get('uptime_sec'),
            'memory':{'used_percent':raw.get('mem_pct'),'used_bytes':raw.get('mem_used_bytes'),
                      'swap_used_bytes':swap.get('used_bytes'),'swap_total_bytes':swap.get('total_bytes')},
            'temperatures':_temperature(raw.get('sensors')),'volumes':volumes,'interfaces':interfaces,'services':services}


def build_copy(raw,*,source='legacy',update_evidence=None):
    raw=_mapping(raw)
    if source=='johealth':
        raw=_from_health(raw)
    elif source!='legacy':
        raise ValueError('unknown source')
    as_of=_stamp(raw['as_of']).isoformat()
    m=_mapping(raw.get('memory'));t=_mapping(raw.get('temperatures'))
    memory={key:_bytes(m.get(key)) for key in ('total_bytes','used_bytes','swap_total_bytes','swap_used_bytes')}
    memory['used_percent']=_number(m.get('used_percent'),0,100)
    for total,used,pct in (('total_bytes','used_bytes','used_percent'),('swap_total_bytes','swap_used_bytes',None)):
        if memory[total] is not None and memory[used] is not None and memory[used]>memory[total]:
            memory[used]=None
            if pct:memory[pct]=None
        if memory[total]==0 and pct:memory[pct]=None
    load=raw.get('load_average')
    report={'cpu_percent':_number(raw.get('cpu_percent'),0,100),
            'cpu_cores':_bytes(raw.get('cpu_cores')),'uptime_seconds':_number(raw.get('uptime_seconds')),
            'load_average':[_number(v) for v in load] if isinstance(load,list) and len(load)==3 else None,
            'memory':memory,'temperatures':{key:_number(t.get(key),-20,130) for key in ('cpu_c','disk_c')},
            'volumes':[],'interfaces':[],'services':[], 'alerts':[]}
    for i,row in enumerate(_rows(raw.get('volumes'))):
        mounted=_flag(row.get('mounted'));v={'name':_label(row.get('name'),f'Dateisystem {i+1}'),'mounted':mounted}
        for key in ('total_bytes','available_bytes','used_bytes'):
            v[key]=_bytes(row.get(key)) if mounted is True else None
        v['used_percent']=_number(row.get('used_percent'),0,100) if mounted is True else None
        if v['total_bytes']==0:v['used_percent']=None
        if v['total_bytes'] is not None and any(v[k] is not None and v[k]>v['total_bytes'] for k in ('available_bytes','used_bytes')):
            v.update(available_bytes=None,used_bytes=None,used_percent=None)
        report['volumes'].append(v)
    for i,row in enumerate(_rows(raw.get('interfaces'))):
        report['interfaces'].append({'name':_label(row.get('name'),f'Schnittstelle {i+1}'),
                       'state':row.get('state') if row.get('state') in ('up','down') else 'unknown',
                       'rx_bytes':_bytes(row.get('rx_bytes')),'tx_bytes':_bytes(row.get('tx_bytes'))})
    for i,row in enumerate(_rows(raw.get('services'))):
        state=row.get('state')
        report['services'].append({'name':_label(row.get('name'),f'Dienst {i+1}'),
                                   'state':state if isinstance(state,str) and state in STATES else 'unknown'})
    report['updates']=parse_updates(update_evidence) if update_evidence is not None else _legacy_updates(raw.get('updates'))
    alerts=report['alerts']
    for v,threshold,message in ((report['cpu_percent'],90,'CPU-Auslastung sehr hoch'),
                                (report['temperatures']['cpu_c'],85,'CPU-Temperatur sehr hoch'),
                                (memory['used_percent'],92,'Arbeitsspeicher fast voll')):
        if v is not None and v>=threshold:alerts.append(message)
    for v in report['volumes']:
        if v['mounted'] is False:alerts.append(v['name']+' nicht eingebunden')
        elif v['used_percent'] is not None and v['used_percent']>=90:alerts.append(v['name']+' fast voll')
    for svc in report['services']:
        if svc['state'] not in ('active','not-configured','unknown'):alerts.append(svc['name']+': '+svc['state'])
    if report['updates']['reboot_required'] is True:alerts.append('Neustartbedarf gemeldet – keine Aktion')
    return {'schema':'joenergy.pc-copy/v1','as_of':as_of,'source':source,'pc':report}


def _read(path):
    with _stable_input(path,MAX_BYTES) as file:
        return _json(file.read(MAX_BYTES+1))


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path)
    parser.add_argument('--source',choices=('legacy','johealth'),default='legacy')
    parser.add_argument('--update-evidence',type=Path,help='explicit local copies, no current host probe')
    parser.add_argument('--output',type=Path,required=True)
    a=parser.parse_args(argv)
    try:
        report=build_copy(_read(a.input),source=a.source,update_evidence=_mapping(_read(a.update_evidence)) if a.update_evidence else None)
        blob=json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2).encode('utf-8')
        if len(blob)>MAX_BYTES:raise ValueError('report exceeds size limit')
        flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0)
        with os.fdopen(os.open(a.output,flags,0o600),'wb') as file:file.write(blob)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError,KeyError):
        print('PC copy cannot be evaluated or written.',file=sys.stderr)
        return 2
    return 0


if __name__=='__main__':raise SystemExit(main())
