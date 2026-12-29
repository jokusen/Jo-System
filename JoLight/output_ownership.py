from __future__ import annotations

from enum import Enum


class OutputOwner(str, Enum):
    NONE = "none"
    NORMAL_SHOW = "normal_show"
    AUTONOMOUS_TEST = "autonomous_test"
    MANUAL_OPERATOR = "manual_operator"
    ADMIN_OVERRIDE = "admin_override"
    BLACKOUT = "blackout"


_PRIORITY = {
    OutputOwner.NONE: 0,
    OutputOwner.NORMAL_SHOW: 1,
    OutputOwner.AUTONOMOUS_TEST: 2,
    OutputOwner.MANUAL_OPERATOR: 3,
    OutputOwner.ADMIN_OVERRIDE: 4,
    OutputOwner.BLACKOUT: 5,
}


def owner_priority(owner: OutputOwner) -> int:
    return _PRIORITY[OutputOwner(owner)]
