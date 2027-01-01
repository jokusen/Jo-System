"""Pure JoEnergy data-freshness transitions from the existing Health monitor.

No decoder execution, device query, database write, notification or control.
The caller supplies separately established FAST observations and retains state.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import stat

from .health_status import _stamp as _finite

FAST_AGE_SECONDS=35
DEBOUNCE_SECONDS=60
MAX_CHECK_GAP_SECONDS=120
_MAX_TIME=253402300799
_FIELDS={"source_id","active","pending_at","recovering_at","checked_at","last_fresh_at"}


def _stamp(value):
    stamp=_finite(value)
    return stamp if stamp is not None and 0<=stamp<=_MAX_TIME else None


def _state(source_id,previous):
    if previous is None:
        return {"source_id":source_id,"active":False,"pending_at":None,
                "recovering_at":None,"checked_at":None,"last_fresh_at":None}
    if (not isinstance(previous,dict) or set(previous)!=_FIELDS
            or previous["source_id"]!=source_id or type(previous["active"]) is not bool):
        raise ValueError("invalid or other-source state")
    checked=_stamp(previous["checked_at"])
    if checked is None:
        raise ValueError("invalid prior check")
    for field in ("pending_at","recovering_at","last_fresh_at"):
        raw=previous[field]
        if raw is not None:
            value=_stamp(raw)
            if value is None or value>checked:
                raise ValueError("invalid prior timestamp")
    if ((previous["active"] and previous["pending_at"] is not None)
            or (not previous["active"] and previous["recovering_at"] is not None)
            or (previous["recovering_at"] is not None and previous["last_fresh_at"] is None)):
        raise ValueError("inconsistent prior state")
    pending=previous["pending_at"]
    recovering=previous["recovering_at"]
    last_fresh=previous["last_fresh_at"]
    if pending is not None and (checked-pending>=DEBOUNCE_SECONDS
            or (last_fresh is not None and last_fresh>pending)):
        raise ValueError("inconsistent pending timestamps")
    if recovering is not None and (checked-last_fresh>FAST_AGE_SECONDS
            or last_fresh-recovering>=DEBOUNCE_SECONDS):
        raise ValueError("inconsistent recovery timestamps")
    return dict(previous)


def _classify(observation,now):
    if not isinstance(observation,dict) or "observed_at" not in observation:
        return "unknown",None
    stamp=_stamp(observation.get("observed_at"))
    fresh,reason=observation.get("fresh"),observation.get("reason")
    if stamp is not None and stamp>now:
        return "unknown",None
    if fresh is True and reason=="current" and stamp is not None and now-stamp<=FAST_AGE_SECONDS:
        return "fresh",stamp
    if fresh is False:
        if reason=="missing" and observation.get("observed_at") is None:
            return "missing",None
        if reason in ("stale","stale_or_invalid") and stamp is not None and now-stamp>FAST_AGE_SECONDS:
            return "stale",stamp
    return "unknown",None


def transition(source_id,now,observation,*,previous=None):
    """Advance exactly one source; return state, phase and optional event.

    An unavailable decoder or invalid evidence is unknown, not demonstrated
    data loss. Monitor downtime cannot advance either debounce interval.
    Events concern data only, not a physical device fault or recovery.
    """
    if not isinstance(source_id,str) or not source_id.strip() or len(source_id)>128:
        raise ValueError("explicit source ID required")
    now=_stamp(now)
    if now is None:
        raise ValueError("invalid check timestamp")
    state=_state(source_id,previous)
    active=state["active"]
    pending,recovering=state["pending_at"],state["recovering_at"]
    checked,last_fresh=state["checked_at"],state["last_fresh_at"]
    if checked is not None and (now<checked or now-checked>MAX_CHECK_GAP_SECONDS):
        pending=recovering=None
        if now<checked:
            last_fresh=None
    status,stamp=_classify(observation,now)
    if stamp is not None and last_fresh is not None and stamp<last_fresh:
        status,stamp="unknown",None
    new_fresh=status=="fresh" and (last_fresh is None or stamp>last_fresh)
    event=None
    if status=="fresh":
        pending=None
        if active:
            if recovering is None:
                recovering=now
            elif new_fresh and now-recovering>=DEBOUNCE_SECONDS:
                active=False
                recovering=None
                event="data_restored"
        else:
            recovering=None
        last_fresh=stamp
    elif status in ("missing","stale"):
        recovering=None
        if not active:
            if pending is None:
                pending=now
            elif now-pending>=DEBOUNCE_SECONDS:
                active=True
                pending=None
                event="data_lost"
    else:
        pending=recovering=None
    phase=("unknown" if status=="unknown" else
           ("recovering" if recovering is not None else "alarm") if active else
           "pending" if pending is not None else "healthy")
    state.update(active=active,pending_at=pending,recovering_at=recovering,
                 checked_at=now,last_fresh_at=last_fresh)
    return {"schema":"joenergy.freshness/v1","state":state,"phase":phase,
            "fresh":status=="fresh","reason":status,"alarm_active":active,
            "observed_at":stamp,"age_seconds":now-stamp if stamp is not None else None,
            "event":event,"physical_device_verified":False,"control_enabled":False}


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key]=value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",type=Path)
    args=parser.parse_args()
    try:
        if args.input.is_symlink() or not stat.S_ISREG(args.input.stat().st_mode):
            raise ValueError("input type")
        with args.input.open("rb") as stream:
            raw=stream.read(65537)
        if len(raw)>65536:
            raise ValueError("input size")
        data=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if not isinstance(data,dict) or not {"source_id","now","observation"}<=set(data) or set(data)-{"source_id","now","observation","previous"}:
            raise ValueError("input schema")
        result=transition(data["source_id"],data["now"],data["observation"],previous=data.get("previous"))
    except (OSError,ValueError,TypeError,RecursionError):
        print(json.dumps({"phase":"input_unavailable","control_enabled":False}))
        return 2
    print(json.dumps(result,allow_nan=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
