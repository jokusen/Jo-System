# SPDX-License-Identifier: EUPL-1.2
"""Read the latest complete local JoPower meter record for a dashboard view.

No network, switching, write, scan, retry, or unconfirmed fallback; the caller
supplies the existing explicit private source descriptor and date paths.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import os
import stat

from JoPower.telemetry_record import PowerSourceDescriptor,PowerDomain,MAX_LINE,validate_record,_number,_stamp
from JoPower.telemetry_summary import _unique_pairs,_invalid_constant

FRESH_SECONDS=60
ROLES={'house':(PowerDomain.HOUSE_MAIN,'shelly_em','total_active_power_w'),
       'ev':(PowerDomain.EV_CHARGING,'shelly_em','total_active_power_w'),
       'lab':(PowerDomain.JOLAB_POWER,'shelly_switch','active_power_w')}


def _base(reason):
    return {'available':False,'online':False,'fresh':False,'clock_skew':False,
            'observed_at':None,'age_seconds':None,'power_w':None,'calibration_valid':False,
            'energy_import_wh':None,'energy_export_wh':None,'energy_capture_valid':False,'voltage_v':None,'temperature_c':None,'phases':{},
            'record_hash_valid':False,'source_binding_valid':False,'physical_sample_time_verified':False,
            'device_authenticated':False,'reason':reason}


def _identity(info):
    return (info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def _last_complete(path):
    before=path.lstat()
    if not stat.S_ISREG(before.st_mode) or not hasattr(os,'O_NOFOLLOW'):
        raise ValueError('regular POSIX telemetry file required')
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        if _identity(os.fstat(f.fileno()))!=_identity(before):raise ValueError('telemetry changed before read')
        start=max(0,before.st_size-MAX_LINE-2)
        f.seek(start);raw=f.read(MAX_LINE+2)
        if _identity(os.fstat(f.fileno()))!=_identity(before) or _identity(path.lstat())!=_identity(before):
            raise ValueError('telemetry changed during read')
    if not raw.endswith(b'\n'):raise ValueError('unconfirmed final record')
    lines=raw[:-1].rsplit(b'\n',1)
    if len(lines)==1 and start:raise ValueError('record exceeds tail bound')
    latest=lines[-1]
    if not latest or len(latest)>MAX_LINE:raise ValueError('invalid final record size')
    return json.loads(latest,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)


def read_meter_view(paths, *, role,source,now,corrector=None):
    """Existing latest reading view with strict local source/quality/time gates.

    Paths are explicitly ordered newest first, at most today and two previous
    UTC days. A missing file may fall back to an older one (never fresh past
    the 60 s limit). A present but invalid newest file never falls back.
    House power requires the caller's existing reviewed calibration function.
    The hash and descriptor prove internal consistency, not device authenticity.
    """
    if role not in ROLES or not isinstance(source,PowerSourceDescriptor):raise ValueError('explicit meter role/descriptor required')
    domain,backend,power_key=ROLES[role]
    if source.domain!=domain or source.backend!=backend or source.read_only is not True:raise ValueError('meter role mismatch')
    if not isinstance(now,datetime) or now.tzinfo is None:raise ValueError('explicit timezone required')
    now=now.astimezone(timezone.utc)
    if not isinstance(paths,(list,tuple)) or not 1<=len(paths)<=3:raise ValueError('bounded meter file list required')
    prior=None;validated=[]
    for arg in paths:
        path=Path(arg)
        if path.suffix!='.jsonl':raise ValueError('meter date path required')
        day=datetime.strptime(path.stem,'%Y-%m-%d').date()
        if day.isoformat()!=path.stem or not 0<=(now.date()-day).days<=2 or (prior is not None and day>=prior):raise ValueError('meter date order/range')
        prior=day;validated.append((path,day))
    row=None
    for path,day in validated:
        try:path.lstat()
        except FileNotFoundError:continue
        except OSError:return _base('invalid_record')
        try:
            row=_last_complete(path);stamp=validate_record(row)
            if row['source']!=source.to_dict() or stamp.date()!=day:return _base('source_or_date_mismatch')
        except (OSError,ValueError,TypeError,KeyError,UnicodeError,RecursionError,OverflowError):
            return _base('invalid_or_unconfirmed_record')
        break
    if row is None:return _base('missing_record')
    age=(now-stamp).total_seconds()
    out=_base('not_eligible')
    out.update(available=True,online=row['online'],clock_skew=age<0,age_seconds=age,
               observed_at=stamp.isoformat(),record_hash_valid=True,source_binding_valid=True,backend=backend)
    if row['online'] is not True or row['quality']!='raw' or not 0<=age<=FRESH_SECONDS:
        return out
    metrics=row['metrics']
    if _number(metrics.get(power_key),-1e9,1e9) is None:
        out['reason']='invalid_power';return out
    if role=='house' and corrector is None:
        out['reason']='calibration_required';return out
    try:
        corrected=corrector(dict(metrics),stamp) if corrector is not None else metrics
        if not isinstance(corrected,dict) or corrected.get('calibration_valid',True) is not True:
            out['reason']='calibration_invalid';return out
        power=_number(corrected.get(power_key),-1e9,1e9)
        if power is None:out['reason']='calibration_invalid';return out
    except (ValueError,TypeError,KeyError,OverflowError,ArithmeticError):
        out['reason']='calibration_invalid';return out
    phases={}
    for name in ('a','b','c'):
        data=corrected.get('phases',{})
        p=data.get(name,{}) if isinstance(data,dict) else {}
        if not isinstance(p,dict) or not p:continue
        phases[name]={'power_w':_number(p.get('active_power_w'),-1e9,1e9),
                      'voltage_v':_number(p.get('voltage_v'),0,1e9),
                      'current_a':_number(p.get('current_a'),0,1e9)}
    energy_capture_valid=backend=='shelly_switch'
    if backend=='shelly_em':
        try:
            extra=row.get('extra')
            energy_stamp=_stamp(extra.get('energy_observed_at_utc') if isinstance(extra,dict) else None)
            energy_capture_valid=stamp<=energy_stamp<=now
        except (ValueError,TypeError,OverflowError):
            energy_capture_valid=False
    out.update(reason='raw_local_observation',fresh=True,calibration_valid=True,power_w=power,phases=phases,
               energy_capture_valid=energy_capture_valid,
               energy_import_wh=_number(corrected.get('energy_import_wh'),0,1e15) if energy_capture_valid else None,
               energy_export_wh=_number(corrected.get('energy_export_wh'),0,1e15) if energy_capture_valid else None,
               voltage_v=_number(corrected.get('voltage_v'),0,1e9),
               temperature_c=_number(corrected.get('temperature_c'),-273.15,1000))
    return out
