"""Review-only model of a single-intent prelaunch handoff.

No collector, receipt, signal, launch, database, or permission operation.
All input records are fixture facts; a matching result is NOT authority.
"""
from dataclasses import dataclass
import re
from project_schedule import KEY, DIGEST, REQUEST, integer
from project_host_evidence import BOOT
from project_regression import SOURCE_DIGEST
from project_pinned_launcher import SHA256

PROFILE = "jotasks-prelaunch-review-v1"
MAX_AGE = 30
UNIT = re.compile(r"jotasks-project-[0-9a-f]{32}\.service\Z")


def matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


@dataclass(frozen=True)
class Intent:
    job: int
    request: str
    project: str
    generation: int
    policy: str
    boot: str
    unit: str
    source: str
    launcher: str
    argv: str
    expires_at: int
    expires_boot: int

    def valid(self):
        return (integer(self.job, 1) and matches(REQUEST, self.request)
                and matches(KEY, self.project) and integer(self.generation, 1)
                and matches(DIGEST, self.policy) and matches(BOOT, self.boot)
                and matches(UNIT, self.unit) and self.source == SOURCE_DIGEST
                and self.launcher == SHA256 and matches(DIGEST, self.argv)
                and integer(self.expires_at, 1) and integer(self.expires_boot, 1))


@dataclass(frozen=True)
class Process:
    invocation: str
    pid: int
    start_ticks: int
    cgroup_device: int
    cgroup_inode: int
    namespaces: tuple

    def valid(self):
        return (matches(REQUEST, self.invocation) and integer(self.pid, 2)
                and integer(self.start_ticks, 1) and integer(self.cgroup_device)
                and integer(self.cgroup_inode, 1)
                and type(self.namespaces) is tuple and len(self.namespaces) == 4
                and all(integer(n, 1) for n in self.namespaces))


@dataclass(frozen=True)
class Observation:
    intent: Intent
    process: Process
    mode: str
    checked_at: int
    checked_boot: int
    held: bool
    exact_bootstrap: bool
    independent_isolation: bool
    resource_clear: bool
    health_clear: bool
    custody_clear: bool


def review(intent, measured, current, *, now, boot_now, boot, consumed, revoked):
    """Compare hypothetical observations; never return a launch permission.

    The current sample must come from the SAME live process identity,
    not an earlier inert diagnostic or a separate future unit.  A trusted
    live implementation must independently establish these facts and bind
    a durable one-use decision; the fixture records themselves prove nothing.
    """
    def result(reason):
        return {"mode": "review_only", "result": reason,
                "authorizes_execution": False, "receipt_created": False}
    if (type(intent) is not Intent or not intent.valid()
            or not integer(now, 1) or not integer(boot_now, 1)
            or not matches(BOOT, boot) or boot != intent.boot
            or type(consumed) is not bool or type(revoked) is not bool):
        return result("INVALID_OR_UNKNOWN")
    if consumed or revoked:
        return result("RETIRED_OR_REVOKED")
    if not (now < intent.expires_at and boot_now < intent.expires_boot
            and abs((intent.expires_at-now)-(intent.expires_boot-boot_now)) <= 2):
        return result("INTENT_EXPIRED_OR_CLOCK_CHANGED")
    for item in (measured, current):
        if (type(item) is not Observation or type(item.intent) is not Intent
                or not item.intent.valid() or item.intent != intent
                or type(item.process) is not Process or not item.process.valid()):
            return result("INTENT_OR_PROCESS_UNBOUND")
        if item.mode != "exact_held_bootstrap" or any(
                getattr(item, field) is not True for field in
                ("held", "exact_bootstrap", "independent_isolation",
                 "resource_clear", "health_clear", "custody_clear")):
            return result("NOT_EXACT_HELD_QUALIFICATION")
        if (not integer(item.checked_at, 1) or not integer(item.checked_boot, 1)
                or not 0 <= now-item.checked_at < MAX_AGE
                or not 0 <= boot_now-item.checked_boot < MAX_AGE
                or abs((now-item.checked_at)-(boot_now-item.checked_boot)) > 2):
            return result("OBSERVATION_STALE_OR_CLOCK_CHANGED")
    if measured.process != current.process:
        return result("PROCESS_IDENTITY_CHANGED")
    if current.checked_at < measured.checked_at or current.checked_boot < measured.checked_boot:
        return result("OBSERVATION_ORDER")
    return result("MATCH_REVIEW_ONLY")
