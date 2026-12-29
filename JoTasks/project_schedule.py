"""Pure, non-authorizing daily planning contract for reviewed offline tests.

No filesystem, network, database writes, credential handling or dispatch.
The future owner adapter must obtain trusted evidence and a separately
approved schedule, then atomically recheck admission. This is not that adapter.
"""
from dataclasses import dataclass
import hashlib
import json
import re

PROFILE = "jotasks-daily-offline-plan-v1"
INTERVAL = 86400
MAX_SLOTS = 7
MAX_EVIDENCE_AGE = 300
MAX_EPOCH = 2**53-1
KEY = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
REQUEST = re.compile(r"[0-9a-f]{32}\Z")

def integer(value, low=0, high=MAX_EPOCH):
    return type(value) is int and low <= value <= high

@dataclass(frozen=True)
class Schedule:
    project: str
    generation: int
    policy: str
    begins: int
    slots: int

    def valid(self):
        return (type(self.project) is str and KEY.fullmatch(self.project) is not None
                and integer(self.generation, 1)
                and type(self.policy) is str and DIGEST.fullmatch(self.policy) is not None
                and integer(self.begins, 1)
                and integer(self.slots, 1, MAX_SLOTS)
                and self.begins + self.slots * INTERVAL <= MAX_EPOCH)

    def digest(self):
        if not self.valid():
            raise ValueError("SCHEDULE")
        raw = json.dumps([PROFILE, self.project, self.generation, self.policy,
                          self.begins, self.slots, INTERVAL, MAX_EVIDENCE_AGE],
                         separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()

    def request_id(self, slot):
        if not self.valid() or not integer(slot, 0, self.slots-1):
            raise ValueError("SLOT")
        return hashlib.sha256(("schedule:"+self.digest()+":"+str(slot)).encode()).hexdigest()[:32]

@dataclass(frozen=True)
class Observation:
    # Values are input facts, not an attestation or source of authority.
    schedule_digest: str
    generation: int
    active: bool
    policy: str
    host_verified_stable: bool
    rescue_state: str
    checked_at: int
    resource_denials: tuple
    open_jobs: int
    consumed_ids: frozenset
    last_observed_slot: int | None
    audit_available: bool

@dataclass(frozen=True)
class ScopedObservation:
    schedule_digest: str
    generation: int
    active: bool
    policy: str
    scope_verified: bool
    checked_at: int
    resource_denials: tuple
    open_jobs: int
    consumed_ids: frozenset
    last_observed_slot: int | None
    audit_available: bool

def preview(schedule, observation, now):
    return _preview(schedule,observation,now,False)

def preview_scoped(schedule, observation, now):
    # Distinct type and evidence semantics; never assert rescue inactivity.
    return _preview(schedule,observation,now,True)

def _preview(schedule, observation, now, scoped):
    """Return only advisory status and, when eligible, a deterministic ID.

    Caller must supply the complete consumed-ID set for this schedule and
    a durable high-water mark. No plan is a permission to queue or run work.
    """
    def result(reason, slot=None, request_id=None):
        return {"mode":"plan_only","reason":reason,"slot":slot,
                "request_id":request_id,"authorizes_execution":False}
    if type(schedule) is not Schedule or not schedule.valid() or not integer(now,1):
        return result("invalid_schedule")
    if type(observation) is not (ScopedObservation if scoped else Observation):
        return result("invalid_observation")
    o=observation
    if (type(o.active) is not bool or type(o.audit_available) is not bool
        or (scoped and type(o.scope_verified) is not bool)
        or (not scoped and (type(o.host_verified_stable) is not bool
             or type(o.rescue_state) is not str or o.rescue_state not in ("unknown","active","inactive")))
        or type(o.schedule_digest) is not str or type(o.policy) is not str
        or not integer(o.generation) or not integer(o.checked_at,1)
        or not integer(o.open_jobs) or type(o.resource_denials) is not tuple
        or any(type(x) is not str or not x or len(x)>64 for x in o.resource_denials)
        or len(o.resource_denials)>16
        or type(o.consumed_ids) is not frozenset or len(o.consumed_ids)>schedule.slots
        or any(type(x) is not str or REQUEST.fullmatch(x) is None for x in o.consumed_ids)
        or (o.last_observed_slot is not None and not integer(o.last_observed_slot,0,schedule.slots-1))):
        return result("invalid_observation")
    if not o.active or not o.audit_available or (o.schedule_digest,o.generation,o.policy)!=(schedule.digest(),schedule.generation,schedule.policy):
        return result("approval_missing_or_changed")
    if now < schedule.begins:
        return result("not_started")
    slot=(now-schedule.begins)//INTERVAL
    if slot>=schedule.slots:
        return result("expired")
    ids=[schedule.request_id(i) for i in range(schedule.slots)]
    if not o.consumed_ids.issubset(ids):
        return result("invalid_history")
    if (o.last_observed_slot is not None and slot<o.last_observed_slot
        or any(ids.index(x)>slot for x in o.consumed_ids)):
        return result("clock_regression")
    if scoped:
        if not o.scope_verified or not 0<=now-o.checked_at<=60:
            return result("scoped_evidence_missing_or_stale",slot)
    elif not o.host_verified_stable or o.rescue_state!="inactive" or not 0<=now-o.checked_at<=MAX_EVIDENCE_AGE:
        return result("host_evidence_missing_or_stale",slot)
    if ids[slot] in o.consumed_ids:
        return result("slot_consumed",slot)
    if o.open_jobs:
        return result("existing_open_job",slot)
    if o.resource_denials:
        return result("resource_wait",slot)
    return result("candidate",slot,ids[slot])
