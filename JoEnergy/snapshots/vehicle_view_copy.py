# SPDX-License-Identifier: EUPL-1.2
"""Historical local envelope for the original vehicle comparison view.

Use the existing report evaluator, explicit reference date and IANA zone;
never acquire data, edit vehicle records, send reminders or contact a car.
"""
from datetime import date, datetime, timezone
import json
from zoneinfo import ZoneInfo

from .. import vehicle_costs as vc

MAX_BYTES=2*1024*1024
EV_FIELDS=('distance_km','charged_kwh','kwh_per_100km','cost_eur','eur_per_km','eur_per_100km',
           'tariff_eur_kwh','note','rated_intervals','unrated_intervals','gapped_intervals','all_recorded_intervals_rated')
FUEL_FIELDS=('distance_km','liters_used','liters_per_100km','cost_eur','eur_per_km','eur_per_100km','full_tank_periods','note')
INTERVAL_FIELDS=('start','end','distance_km','charged_kwh','reason','quality','max_sample_gap_seconds','meter_start','meter_end')


def validate_historical_entries(ev,fuel,*,now,tz):
    if not isinstance(now,datetime) or now.utcoffset() is None or not isinstance(tz,ZoneInfo):
        raise ValueError('explicit aware reference time and IANA timezone required')
    vc._validate_entries(ev,'ev');vc._validate_entries(fuel,'fuel')
    # The existing report is a full set calculation, not an earlier cutoff.
    # Do not silently include or remove records beyond the selected reference.
    if any(vc.iso_utc(row['timestamp_utc'])>now for row in ev):
        raise ValueError('future EV entry after historical reference')
    if any(date.fromisoformat(row['date'])>now.astimezone(tz).date() for row in fuel):
        raise ValueError('future fuel date after historical reference')


def wrap_evaluated(report,*,now,tz):
    if (not isinstance(report,dict) or report.get('read_only_meter') is not True
            or report.get('manual_records_local') is not True):
        raise ValueError('expected evaluated local vehicle report')
    ev,fuel=report.get('ev'),report.get('clio')
    if not isinstance(ev,dict) or not isinstance(fuel,dict):
        raise ValueError('missing vehicle groups')
    entries,tanks=ev.get('entries'),fuel.get('entries')
    validate_historical_entries(entries,tanks,now=now,tz=tz)
    reminder=vc.odometer_reminder(entries,now,tz)
    if ev.get('odometer_reminder')!=reminder:
        raise ValueError('evaluated reminder does not match reference and timezone')
    intervals=ev.get('intervals')
    if not isinstance(intervals,list) or len(intervals)!=max(0,len(entries)-1):
        raise ValueError('inconsistent measured intervals')
    clean=[];rated=gapped=0
    for a,b,row in zip(entries,entries[1:],intervals):
        if (not isinstance(row,dict) or vc.iso_utc(row.get('start'))!=vc.iso_utc(a['timestamp_utc'])
                or vc.iso_utc(row.get('end'))!=vc.iso_utc(b['timestamp_utc'])
                or row.get('distance_km')!=b['odometer_km']-a['odometer_km']):
            raise ValueError('measured interval does not match odometer boundaries')
        quality=row.get('quality');energy=row.get('charged_kwh')
        if energy is None:
            if quality!='unknown':raise ValueError('unrated interval must remain unknown')
        else:
            vc.num(energy,0,1e9)
            if quality not in ('complete','has_gaps'):
                raise ValueError('rated interval quality missing')
            rated+=1;gapped+=int(quality=='has_gaps')
        clean.append({k:row[k] for k in INTERVAL_FIELDS if k in row})
    counts=(ev.get('rated_intervals'),ev.get('unrated_intervals'),ev.get('gapped_intervals'))
    if (any(type(n) is not int for n in counts) or counts!=(rated,len(intervals)-rated,gapped)
            or type(ev.get('all_recorded_intervals_rated')) is not bool
            or ev['all_recorded_intervals_rated']!=(bool(rated) and rated==len(intervals))):
        raise ValueError('inconsistent interval coverage')
    reduced_ev={k:ev[k] for k in EV_FIELDS};reduced_fuel={k:fuel[k] for k in FUEL_FIELDS}
    # Original IDs were only needed by the private edit/delete adapter.
    reduced_ev.update(entries=[{'timestamp_utc':vc.iso_utc(row['timestamp_utc']).isoformat(),'odometer_km':row['odometer_km']} for row in entries],
                      intervals=clean,odometer_reminder=reminder)
    reduced_fuel['entries']=[{'date':date.fromisoformat(row['date']).isoformat(),
                              **{k:row[k] for k in ('odometer_km','liters','price_eur_l','full_tank')}} for row in tanks]
    result={'schema':'joenergy.vehicle-copy/v1','as_of':now.astimezone(timezone.utc).isoformat(),'timezone':tz.key,
            'report':{'ev':reduced_ev,'clio':reduced_fuel,'read_only_meter':True,'manual_records_local':True}}
    if len(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2).encode('utf-8'))+1>MAX_BYTES:
        raise ValueError('vehicle view copy size limit')
    return result
