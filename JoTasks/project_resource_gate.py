# SPDX-License-Identifier: EUPL-1.2
"""Optional read-only resource-deferral reasons for the fixed offline regression only.

No approval, new execution route, retry, cancellation or service operation.
The existing owner is the only writer and still verifies its own authority.
"""
from . import host_resource_reader as obs
from .resource_policy import read_linux_snapshot

PROFILE = "regression-resource-deferral-v1"
WAIT_SECONDS = 60
UNKNOWN = "MEASUREMENTS_UNKNOWN"

def reasons(*, archive_rows=None, now=None):
    try:
        measured = obs.validate(obs.read_observation(read_linux_snapshot(),archive_rows=archive_rows,now=now))
        return tuple(measured["reasons"])
    except (OSError, ValueError, TypeError, OverflowError):
        return (UNKNOWN,)

def binding():
    return (PROFILE, WAIT_SECONDS, obs.MIN_FREE_MIB, obs.MIN_RAM_MIB,
            obs.MAX_MEMORY_PSI, obs.MAX_IO_PSI, sorted(obs.MAX_AGE.items()))
