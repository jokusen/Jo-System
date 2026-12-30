# SPDX-License-Identifier: EUPL-1.2
"""One checked PV capture; injectable dependencies. No hardware entry point."""
import asyncio
import math
from datetime import datetime, timezone

PERIOD_SECONDS = 900
MAX_WATTS = 1200
SESSION_TIMEOUT = 75

class CaptureDenied(RuntimeError):
    """Stop instead of writing an unverified sample."""

def _utc(value):
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc)
    except (ValueError,TypeError,OverflowError):
        pass
    raise CaptureDenied("PV_INVALID_TIMESTAMP")

def _format(report, now):
    if type(report) is not dict:
        raise CaptureDenied("PV_REPORT_INVALID")
    if (report.get("production_written") is not False
            or report.get("proxy_cleanup") != "DISCONNECTED_AND_SCANNER_GONE"
            or report.get("manager_cleanup") != "MANAGER_STOPPED"):
        raise CaptureDenied("PV_CLEANUP_UNVERIFIED")
    result, gatt, samples = (report.get(k) for k in ("result","gatt_cleanup","samples"))
    if type(samples) is not list or any(type(v) is not dict for v in samples):
        raise CaptureDenied("PV_SAMPLES_INVALID")
    observation = report.get("first_read_observation")
    if observation is not None and type(observation) is not dict:
        raise CaptureDenied("PV_REPLY_UNVERIFIED")
    classification = (observation or {}).get("classification")
    watts = None
    stamp = now
    if (result == "AC_SINGLE_PROBE_COMPLETE" and gatt == "CLIENT_DISCONNECTED"
            and classification == "VALID_REPLY" and len(samples)==1):
        watts = samples[0].get("ac_power_w")
        stamp = _utc(samples[0].get("observed_at_utc"))
        if (type(watts) not in (int,float) or not 0 <= watts <= MAX_WATTS or not math.isfinite(watts)
                or not -5 <= (now-stamp).total_seconds() <= SESSION_TIMEOUT):
            raise CaptureDenied("PV_VALUE_UNVERIFIED")
    elif not samples and (
        (result=="TARGET_NOT_VISIBLE" and gatt=="not_created")
        or (result in ("LINK_NOT_CONNECTED","AUTHENTICATED_LINK_LOST")
            and gatt in ("CLIENT_DISCONNECTED","not_created"))
        or (result=="PV_TRANSIENT_LINK_LOST" and gatt=="CLIENT_DISCONNECTED"
            and report.get("proxy_slots_verified") is True
            and ((report.get("failure_stage") in ("connect","nonce") and classification is None)
                 or (report.get("failure_stage")=="read" and classification in (
                     "LINK_DOWN_BEFORE_LOCAL_CLEANUP","LINK_DOWN_BEFORE_REQUEST"))))
        or (result=="INVALID_AC_SAMPLE" and gatt=="CLIENT_DISCONNECTED"
            and classification=="UNUSABLE_REPLY_STOP")
    ):
        pass
    else:
        raise CaptureDenied("PV_REPLY_UNVERIFIED")
    return {"schema":"joenergy.pv-ac/v1", "read_only":True, "online":watts is not None,
            "observed_at_utc":stamp.isoformat(), "ac_power_w":watts,
            "sample_period_seconds":PERIOD_SECONDS}

async def capture_once(acquire, check, sink, *, clock=lambda:datetime.now(timezone.utc)):
    if await check() is not True:
        raise CaptureDenied("PV_PRECHECK_DENIED")
    try:
        report = await asyncio.wait_for(acquire(),timeout=SESSION_TIMEOUT)
    except TimeoutError:
        raise CaptureDenied("PV_SESSION_TIMEOUT") from None
    if await check() is not True:
        raise CaptureDenied("PV_POSTCHECK_DENIED")
    now = clock()
    if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise CaptureDenied("PV_HOST_CLOCK_INVALID")
    record = _format(report,now.astimezone(timezone.utc))
    sink(record)
    return record
