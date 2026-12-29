"""Original JoLight power interface, using the existing shared JoPower types.

No second power controller, no automatic switching and no device connection.
"""
from JoPower.lifecycle_simulation import (
    PowerError, PowerUnavailableError, PowerState, PowerChannel, NullPowerSwitch,
)
from JoPower.shelly_switch import PowerMeasurement, PowerSwitch, PowerMeter, NullPowerMeter

def require_real_jopower(enabled: bool) -> None:
    """Fail closed until a reviewed real JoPower backend is explicitly implemented."""

    if enabled:
        raise PowerUnavailableError(
            "JoPower real hardware control is not available yet; use Null backends for development only."
        )
