# SPDX-License-Identifier: EUPL-1.2
"""Original current-state projection for the public JoStage Monitor copy.

Use the existing read-only JoHealth history reader. No collector, SMART
refresh, live database, device access, or health/execution authorization.
"""
from datetime import datetime, timezone
import json
import re

from .snapshot_diagnostics import _mapping, _number
from .hardware_details import project
from JoTasks.smart_record import MAX_SMART_AGE_SECONDS

MAX_MONITOR_ROWS=5000
MAX_MONITOR_BYTES=2*1024*1024
SAFE_INTEGER=2**53-1
POINT_FIELDS=('ts','cpu_pct','mem_pct','cpu_temp_c','gpu_temp_c','nvme_temp_c','quality')
STATES={'active','inactive','failed','activating','deactivating','reloading','maintenance','not-configured'}


def _object(value):
    return _mapping(value) or {}


def _label(value, fallback):
    return value if isinstance(value,str) and 0<len(value)<=160 and value.isprintable() else fallback


def _counter(value):
    return value if type(value) is int and 0<=value<=SAFE_INTEGER else None


def drive_data(snapshot, *, now, snapshot_ts):
    """Interpret cached SMART reports without converting absent flags to False."""
    out=[]
    for i,(device,item) in enumerate(sorted(_object(snapshot.get('smart')).items())):
        item=_object(item);smart=_object(item.get('smart'))
        bad=_counter(smart.get('SmartNumBadSectors'))
        failing=smart.get('SmartFailing') if type(smart.get('SmartFailing')) is bool else None
        temperature=_number(smart.get('temp_c'),-40,130)
        reported=smart.get('SmartUpdated')
        invalid_time=type(reported) is int and reported>snapshot_ts
        updated=reported if type(reported) is int and 0<reported<=snapshot_ts<=now else None
        quality=('invalid_time' if invalid_time else 'unknown' if updated is None
                 else 'stale' if now-updated>MAX_SMART_AGE_SECONDS else 'reported_cache')
        if invalid_time:
            bad=failing=temperature=None
        elif quality!='reported_cache':
            # Older positive warnings are still visible but stale/missing
            # zero/false must never become an all-clear signal.
            if bad==0:bad=None
            if failing is False:failing=None
        name=_label(device,f'Drive {i+1}')
        out.append({'device':name,'model':_label(item.get('model'),name),
                    'bad_sectors':bad,'temperature_c':temperature,'failing':failing,
                    'smart_updated':updated,'smart_quality':quality})
    return out


def storage_data(snapshot):
    rows=[]
    for i,(name,value) in enumerate(sorted(_object(snapshot.get('storage')).items())):
        v=_object(value)
        rows.append({'name':_label(name,f'Volume {i+1}'),'used_pct':_number(v.get('used_pct'),0,100),
                     'free_bytes':_counter(v.get('free'))})
    return rows


def service_data(snapshot):
    return [{'name':_label(name,f'Service {i+1}'),'state':state if isinstance(state,str) and state in STATES else 'unknown'}
            for i,(name,state) in enumerate(sorted(_object(snapshot.get('services')).items()))]


def alert_data(rows,now):
    result=[]
    for ts,level,code in rows:
        if len(result)>=MAX_MONITOR_ROWS:
            raise ValueError('monitor alert limit')
        if type(ts) is not int or not max(0,now-86400)<=ts<=now or level not in ('WARNING','CRITICAL'):
            raise ValueError('invalid monitor alert')
        # Original alert detail can contain private paths or device IDs.
        # Expose only bounded identifier-like codes, never raw detail text.
        message=code if isinstance(code,str) and re.fullmatch(r'[A-Za-z0-9._-]{1,80}',code) else 'Warnmeldung'
        result.append({'ts':ts,'level':level,'message':message})
    return result


def build_copy(report, snapshot, alert_rows, *, now):
    """Wrap the exact historical read for the browser; never repair missing values."""
    ts=report['last_sample_ts'];latest=report['latest'];points=report['points']
    if len(points)>MAX_MONITOR_ROWS:
        raise ValueError('monitor row limit; choose shorter window')
    raw=snapshot if isinstance(snapshot,dict) and snapshot.get('ts')==ts else {}
    health={'available':report['available'],'last_sample_ts':ts,'stale':report['stale'],
            'latest':latest,'points':[({k:p.get(k) for k in POINT_FIELDS}) for p in points],
            'alerts':alert_data(alert_rows,now),
            'drives':drive_data(raw,now=now,snapshot_ts=ts) if ts is not None else [],
            'storage':storage_data(raw),'services':service_data(raw),
            'details':project(raw,snapshot_ts=ts)}
    copy={'schema':'jostage.monitor-copy/v1','as_of':datetime.fromtimestamp(now,timezone.utc).isoformat(),
          'system_health_verified':False,'health':health}
    if len(json.dumps(copy,allow_nan=False).encode('utf-8'))+1>MAX_MONITOR_BYTES:
        raise ValueError('monitor copy size limit; choose shorter window')
    return copy
