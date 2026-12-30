# SPDX-License-Identifier: EUPL-1.2
"""Wrap an evaluated original heating register report for local file viewing.

Called by the existing snapshot/capture entry points using the same selected
units. This is a presentation envelope, not provenance or control authority.
"""
from __future__ import annotations

import json
from ..heating_snapshot import BLOCKED_INPUTS, decode, reference, timestamp

MAX_ROWS=5000
MAX_BYTES=2*1024*1024


def wrap_evaluated(report,*,heating_unit,meter_unit,source_kind):
    if (type(heating_unit) is not int or type(meter_unit) is not int
            or not 1<=heating_unit<=247 or not 1<=meter_unit<=247 or heating_unit==meter_unit):
        raise ValueError('invalid explicit unit roles')
    if source_kind not in ('register_copy','passive_capture_copy'):
        raise ValueError('unknown report source')
    if (not isinstance(report,dict) or report.get('control_enabled') is not False
            or report.get('provenance_verified') is not False
            or not isinstance(report.get('cop'),dict) or report['cop'].get('confirmed') is not False):
        raise ValueError('expected an unconfirmed evaluated report')
    now=timestamp(report.get('as_of'))
    rows=report.get('registers');selected={heating_unit,meter_unit}
    if not isinstance(rows,list) or len(rows)>MAX_ROWS:
        raise ValueError('register view row limit')
    copied=[];seen=set()
    for r in rows:
        if not isinstance(r,dict):raise ValueError('invalid register row')
        u,fc,addr=(r.get(k) for k in ('unit','fc','address0'))
        if (any(type(x) is not int for x in (u,fc,addr)) or u not in selected
                or fc not in (1,2,3,4) or not 0<=addr<=65535
                or (u,fc,addr) in seen or timestamp(r.get('observed_at'))>now):
            raise ValueError('inconsistent register role or time')
        raw=r.get('raw')
        if (type(raw) is not int or not 0<=raw<=(1 if fc in (1,2) else 65535)
                or (u==heating_unit and fc==4 and addr in BLOCKED_INPUTS)):
            raise ValueError('inconsistent register word for role')
        # The existing decoder can detect a swapped role on a previously
        # evaluated report without reinterpreting values or COP in the view.
        expected=decode(u,fc,addr,raw,heating_unit,meter_unit)
        actual=tuple(r.get(k) for k in ('label','value','units','source'))
        if any(type(a) is not type(b) or a!=b for a,b in zip(actual,expected)):
            raise ValueError('evaluated register role does not agree with decoder')
        seen.add((u,fc,addr));copied.append(dict(r,reference=reference(fc,addr)))
    for name in ('metrics','meter'):
        group=report.get(name)
        if not isinstance(group,dict) or any(row is not None and (not isinstance(row,dict)
                or row.get('confirmed') is not False or timestamp(row.get('observed_at'))>now) for row in group.values()):
            raise ValueError('inconsistent unconfirmed metric')
    payload={k:report[k] for k in ('as_of','metrics','meter','cop','control_enabled','provenance_verified')}
    payload['registers']=copied
    if source_kind=='passive_capture_copy':
        queries=report.get('queries')
        if (not isinstance(queries,list) or len(queries)>MAX_ROWS
                or any(not isinstance(q,dict) or type(q.get('unit')) is not int or q['unit'] not in selected
                       or timestamp(q.get('last_observed'))>now for q in queries)
                or not isinstance(report.get('capture_quality'),dict)
                or report.get('capture_status') not in ('no_capture_frames','no_matched_reads','provisional_read_pairs')):
            raise ValueError('invalid capture report or query limit')
        for k in ('capture_status','capture_quality','queries','source','note'):
            if k in report:payload[k]=report[k]
    envelope={'schema':'joenergy.heating-copy/v1','as_of':now.isoformat(),'source_kind':source_kind,
              'roles':{'heating_unit':heating_unit,'meter_unit':meter_unit},'report':payload}
    if len(json.dumps(envelope,ensure_ascii=False,allow_nan=False,indent=2).encode('utf-8'))+1>MAX_BYTES:
        raise ValueError('view copy size limit; choose a smaller capture')
    return envelope
