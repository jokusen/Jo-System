# SPDX-License-Identifier: EUPL-1.2
"""Offline model. Callers supply trusted policy and independently checked facts."""

import json
from pathlib import Path

from dataclasses import dataclass
from enum import Enum, auto
import re


class Action(Enum):
    LOCAL_CI = "local_ci"
    TEST = "test"
    START = "start_allowed_process"
    STOP = "stop_owned_process"
    CLEANUP = "cleanup_owned_resources"
    RECOVERY = "known_recovery"
    INSTALL = "approved_update"
    P004_RECOVERY = "p004_recovery"
    P004_LIVE_CI = "p004_live_ci"


class Decision(Enum):
    BLOCKED = auto()
    ELIGIBLE = auto()
    OPERATOR_REQUIRED = auto()
    OUTSIDE_ROUTINE_POLICY = auto()


@dataclass(frozen=True)
class Routine:
    project: str
    action: Action
    generation: int
    binding_sha256: str


@dataclass(frozen=True)
class OwnerState:
    observed: Routine
    grant_active: bool
    audit_available: bool
    eligible_job: bool
    zero_cost: bool
    hardware_action_none: bool
    operator_authorized: Routine | None = None


def decide(reviewed: Routine | None, state: OwnerState) -> Decision:
    """Classify a routine. This never grants access, queues, or executes work."""
    if type(reviewed) is not Routine or type(state) is not OwnerState or not isinstance(reviewed.action, Action):
        return Decision.BLOCKED
    if reviewed.action in (Action.P004_RECOVERY, Action.P004_LIVE_CI):
        return Decision.OUTSIDE_ROUTINE_POLICY
    if (
        type(reviewed.project) is not str or not reviewed.project
        or type(reviewed.generation) is not int
        or reviewed.generation < 1
        or type(reviewed.binding_sha256) is not str
        or re.fullmatch(r"[0-9a-f]{64}", reviewed.binding_sha256) is None
        or reviewed != state.observed
    ):
        return Decision.BLOCKED
    if not all(
        gate is True
        for gate in (
            state.grant_active,
            state.audit_available,
            state.eligible_job,
            state.zero_cost,
            state.hardware_action_none,
        )
    ):
        return Decision.BLOCKED
    if reviewed.action in (Action.RECOVERY, Action.INSTALL):
        if state.operator_authorized is None:
            return Decision.OPERATOR_REQUIRED
        if state.operator_authorized != reviewed:
            return Decision.BLOCKED
    return Decision.ELIGIBLE


def unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("DUPLICATE_FIELD")
    return result

def decode(raw):
    return json.loads(raw, object_pairs_hook=unique_pairs)


def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
