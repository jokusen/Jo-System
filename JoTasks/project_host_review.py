# SPDX-License-Identifier: EUPL-1.2
"""Pure independent-host review contract. No privileged I/O or authorization.

Positive fixture inputs describe independently confirmed facts, not evidence
that this module can establish. The future trusted publisher must collect
those facts itself, not accept them from the queue, user config or worker.
"""
from dataclasses import dataclass
import math
from . import project_host_evidence as evidence
from . import host_resource_reader as resources
from .project_schedule import integer

MAX_REVIEW_SECONDS = 60
MAX_CLEARANCE_SECONDS = 7 * 86400
MIN_UPTIME_SECONDS = 3600
MAX_SMART_AGE_SECONDS = 3700
SMART_ROLES = frozenset({"system","usb","sata"})

@dataclass(frozen=True)
class RescueClearance:
    boot: str
    starts: int
    expires: int
    raw_rescue_inactive: bool
    restart_interlock_verified: bool

@dataclass(frozen=True)
class Health:
    role: str
    recorded: int
    unremarkable: bool

@dataclass(frozen=True)
class Review:
    boot: str
    checked_at: int
    uptime_seconds: int
    smart_monitor_active: bool
    smart_allowlist_verified: bool
    smart: tuple
    kernel_window_complete: bool
    kernel_error_count: int
    raw_recovery_process_absent: bool
    resources: dict

def assess(review, clearance, now, boot):
    """Report blockers only. A clear review is not an execution grant."""
    result = {"mode":"review_only","reasons":[],"authorizes_execution":False}
    reasons = result["reasons"]
    if (type(boot) is not str or evidence.BOOT.fullmatch(boot) is None
            or not integer(now,1) or type(review) is not Review
            or review.boot != boot or not integer(review.checked_at,1)
            or not 0 <= now-review.checked_at <= MAX_REVIEW_SECONDS):
        reasons.append("REVIEW_INVALID_OR_STALE")
        return result
    if not integer(review.uptime_seconds,MIN_UPTIME_SECONDS):
        reasons.append("UPTIME_INSUFFICIENT")
    if review.smart_monitor_active is not True or review.smart_allowlist_verified is not True:
        reasons.append("SMART_MONITOR_UNVERIFIED")
    seen=set()
    if type(review.smart) is tuple and len(review.smart)==len(SMART_ROLES):
        for v in review.smart:
            if (type(v) is Health and type(v.role) is str and v.role in SMART_ROLES
                    and v.unremarkable is True and integer(v.recorded,1)
                    and 0 <= now-v.recorded <= MAX_SMART_AGE_SECONDS):
                seen.add(v.role)
    if seen != SMART_ROLES:
        reasons.append("SMART_EVIDENCE_INCOMPLETE")
    if review.kernel_window_complete is not True or not integer(review.kernel_error_count) or review.kernel_error_count != 0:
        reasons.append("KERNEL_EVIDENCE_UNCLEAR")
    if review.raw_recovery_process_absent is not True:
        reasons.append("RAW_RECOVERY_PROCESS_PRESENT_OR_UNKNOWN")
    try:
        observation=resources.validate(review.resources)
        if observation["reasons"]:
            reasons.append("RESOURCE_WAIT")
    except (ValueError,TypeError,OverflowError):
        reasons.append("RESOURCES_INVALID")
    if (type(clearance) is not RescueClearance or clearance.boot != boot
            or clearance.raw_rescue_inactive is not True
            or clearance.restart_interlock_verified is not True
            or not integer(clearance.starts,1) or not integer(clearance.expires,1)
            or not 0 < clearance.expires-clearance.starts <= MAX_CLEARANCE_SECONDS
            or not clearance.starts <= now < clearance.expires):
        reasons.append("INDEPENDENT_RESCUE_CLEARANCE_MISSING")
    return result
