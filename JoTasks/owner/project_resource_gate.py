"""Additional restrictive start gate for the fixed offline regression only.

No approval, new execution route, retry, cancellation or service operation.
The existing owner is the only writer and still verifies its own authority.
"""
import host_observation as obs
from resource_policy import read_linux_snapshot

PROFILE = "regression-resource-deferral-v1"
WAIT_SECONDS = 60
UNKNOWN = "MEASUREMENTS_UNKNOWN"

def reasons():
    try:
        measured = obs.validate(obs.read_observation(read_linux_snapshot()))
        return tuple(measured["reasons"])
    except (OSError, ValueError, TypeError, OverflowError):
        return (UNKNOWN,)

def binding():
    return (PROFILE, WAIT_SECONDS, obs.MIN_FREE_MIB, obs.MIN_RAM_MIB,
            obs.MAX_MEMORY_PSI, obs.MAX_IO_PSI, sorted(obs.MAX_AGE.items()))
