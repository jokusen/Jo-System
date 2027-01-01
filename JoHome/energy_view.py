# SPDX-License-Identifier: EUPL-1.2
"""Validate the existing JoEnergy live snapshot at JoHome's read-only boundary."""
from datetime import datetime,timezone

FAST_SECONDS=60
PV_SAMPLE_SECONDS=930
# Source age is frequently serialized as whole seconds, and may be truncated.
AGE_ROUNDING_SECONDS=1


def _object(value):
    return value if isinstance(value,dict) else {}


def _number(value,low,high):
    return value if type(value) in (int,float) and low<=value<=high else None


def _stamp(value):
    if not isinstance(value,str) or len(value)>64:
        return None
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else None
    except (ValueError,TypeError,OverflowError,OSError):
        return None


def _observation(row, reference, now, limit):
    if (reference is None or row.get("available") is not True or row.get("online") is not True
            or ("clock_skew" in row and row["clock_skew"] is not False)):
        return None
    stamp=_stamp(row.get("observed_at"))
    reported=_number(row.get("age_seconds"),0,limit)
    if stamp is None or reported is None:
        return None
    source_age=(reference-stamp).total_seconds()
    view_age=(now-stamp).total_seconds()
    if not (0<=source_age<=view_age<=limit and abs(source_age-reported)<=AGE_ROUNDING_SECONDS):
        return None
    return stamp


def overview_snapshot(data, *, now):
    """Allowlisted display values only; never infer or refresh missing observations.

    JoEnergy's status time and observation time are independent of device time.
    Reconcile the reported age with both, retain genuine zero, and distinguish
    fast current power from the bounded 15-minute PV observation. No device,
    Cloud, controller, storage, or network interaction.
    """
    if not isinstance(now,datetime) or now.tzinfo is None:
        raise ValueError("explicit timezone-aware view time required")
    now=now.astimezone(timezone.utc)
    data=_object(data)
    as_of=_stamp(data.get("as_of"))
    reference=as_of if as_of is not None and 0<=(now-as_of).total_seconds()<=FAST_SECONDS else None
    readings=_object(data.get("readings"))
    out={}
    for role in ("house","ev","lab"):
        row=_object(readings.get(role))
        calibration=row.get("calibration_valid") is True
        proof=all(field not in row or row[field] is True for field in ("record_hash_valid","source_binding_valid"))
        valid=(row.get("fresh") is True and calibration and proof
               and _observation(row,reference,now,FAST_SECONDS) is not None)
        watts=_number(row.get("power_w"),-1e9,1e9) if valid else None
        out[role]={"online":row.get("online") is True,"available":row.get("available") is True,
                   "fresh":watts is not None,"calibration_valid":calibration,"power_w":watts}
    pv=_object(data.get("solar"))
    live=_number(pv.get("ac_power_w"),0,100000) if pv.get("fresh") is True and _observation(pv,reference,now,FAST_SECONDS) is not None else None
    periodic_stamp=_observation(pv,reference,now,PV_SAMPLE_SECONDS) if pv.get("fresh") is False else None
    periodic=_number(pv.get("last_sample_ac_power_w"),0,1200) if periodic_stamp is not None else None
    return {"as_of":as_of.isoformat() if as_of is not None else None,"readings":out,
            "pv":{"available":pv.get("available") is True,"online":pv.get("online") is True,
                  "fresh":live is not None,"ac_power_w":live,"last_sample_ac_power_w":periodic,
                  "observed_at":periodic_stamp.isoformat() if periodic is not None else None}}
