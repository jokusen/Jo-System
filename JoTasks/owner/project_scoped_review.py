"""Non-authorizing review for a proposed parallel fixed-offline workload.

Never use this result as a legacy host receipt or an execution grant.
The independent verifier and a separately bound new scheduler profile
remain prerequisites. Positive fixtures are not observed host facts.
"""
from dataclasses import dataclass
import project_host_review as host
import project_host_evidence as evidence
import project_regression as regression
from project_schedule import DIGEST, integer

PROFILE = "jotasks-parallel-offline-review-v1"
MAX_AGE = 60

@dataclass(frozen=True)
class Isolation:
    boot: str
    checked_at: int
    policy: str
    source: str
    profile: str
    independent_verified: bool
    exact_workload: bool
    private_devices: bool
    no_effective_privileges: bool
    no_network: bool
    source_readonly: bool
    outside_data_denied: bool
    scratch_only: bool
    resource_limits_verified: bool

def assess(review, isolation, policy, now, boot):
    result = {"mode":"review_only","scope":PROFILE,"reasons":[],
              "rescue_inactivity_required":None,"authorizes_execution":False}
    reasons = result["reasons"]
    if (type(policy) is not str or DIGEST.fullmatch(policy) is None
            or type(boot) is not str or evidence.BOOT.fullmatch(boot) is None
            or not integer(now,1)):
        reasons.append("INVALID_SCOPE")
        return result
    # Reuse the current independent review, preserving every shared health,
    # resource and freshness restriction. Do not reinterpret rescue as inactive.
    old = host.assess(review,None,now,boot)
    if old["reasons"] == ["REVIEW_INVALID_OR_STALE"]:
        reasons.extend(old["reasons"])
        return result
    valid = (type(isolation) is Isolation and isolation.boot==boot
             and integer(isolation.checked_at,1) and 0<=now-isolation.checked_at<=MAX_AGE
             and isolation.policy==policy and isolation.source==regression.SOURCE_DIGEST
             and isolation.profile==PROFILE and all(getattr(isolation,k) is True for k in (
                 "independent_verified","exact_workload","private_devices","no_effective_privileges",
                 "no_network","source_readonly","outside_data_denied","scratch_only",
                 "resource_limits_verified")))
    if not valid:
        reasons.extend(old["reasons"])
        reasons.append("ISOLATION_UNVERIFIED")
        return result
    # Only for this hypothetical separately verified scope, raw rescue does
    # not itself prove a conflict. Shared pressure and archive waits remain.
    result["rescue_inactivity_required"]=False
    reasons.extend(r for r in old["reasons"] if r not in (
        "RAW_RECOVERY_PROCESS_PRESENT_OR_UNKNOWN","INDEPENDENT_RESCUE_CLEARANCE_MISSING"))
    return result
