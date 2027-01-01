"""JoPower lifecycle and demand simulation, isolated from hardware."""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
import time
import math
from typing import Callable, Sequence

class PowerError(RuntimeError):
    """Base error for JoPower backends."""


class PowerUnavailableError(PowerError):
    """Raised when a requested real power function is not available."""


class PowerState(str, Enum):
    UNKNOWN = "unknown"
    OFF = "off"
    STARTING = "starting"
    ON = "on"
    COOLDOWN = "cooldown"
    ERROR = "error"


@dataclass(frozen=True)
class PowerChannel:
    channel_id: str
    name: str


class NullPowerSwitch:
    """In-memory backend for tests only; performs no network or hardware I/O."""

    def __init__(self, channel_ids: Sequence[str] = ()) -> None:
        self._channels = tuple(PowerChannel(str(channel_id), str(channel_id)) for channel_id in channel_ids)
        self._states = {channel.channel_id: PowerState.OFF for channel in self._channels}

    def channels(self) -> Sequence[PowerChannel]:
        return self._channels

    def state(self, channel_id: str) -> PowerState:
        if channel_id not in self._states:
            return PowerState.UNKNOWN
        return self._states[channel_id]

    def set_power(self, channel_id: str, enabled: bool) -> PowerState:
        if channel_id not in self._states:
            raise PowerUnavailableError(f"unknown NullPowerSwitch channel: {channel_id}")
        self._states[channel_id] = PowerState.ON if enabled else PowerState.OFF
        return self._states[channel_id]


def _seconds(value):
    if type(value) not in (int, float) or not 0 <= value <= 1_000_000_000:
        raise ValueError("expected finite nonnegative simulation seconds")
    return float(value)


class PowerLifecycleController:
    """Fixture power lifecycle for the in-memory simulation only.

    The controller never assumes an initial state and performs no I/O in its
    constructor. Call precheck() before request_on(). Boot and cooldown timing
    use a monotonic clock so wall-clock changes cannot shorten safety delays.
    """

    def __init__(
        self,
        power_switch: NullPowerSwitch,
        channel_id: str,
        *,
        boot_s: float,
        cooldown_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if type(power_switch) is not NullPowerSwitch:
            raise ValueError("only the in-memory simulation backend is supported")
        if channel_id not in {ch.channel_id for ch in power_switch.channels()}:
            raise ValueError("unknown simulated channel")
        self._switch = power_switch
        self._channel_id = str(channel_id)
        self._boot_s = _seconds(boot_s)
        self._cooldown_s = _seconds(cooldown_s)
        self._clock = clock
        self._state = PowerState.UNKNOWN
        self._deadline_s: float | None = None
        self._boot_ready_s: float | None = None
        self._last_time: float | None = None

    @property
    def state(self) -> PowerState:
        return self._state

    def _now(self):
        try:
            now = _seconds(self._clock())
            if self._last_time is not None and now < self._last_time:
                raise ValueError("simulation clock moved backwards")
        except (ValueError, OverflowError) as exc:
            self._state = PowerState.ERROR
            self._deadline_s = None
            self._boot_ready_s = None
            raise PowerError("invalid or reversed simulation clock") from exc
        self._last_time = now
        return now

    def precheck(self) -> PowerState:
        now = self._now()
        # A second precheck cannot erase an outstanding boot/cooldown.
        if self._state is not PowerState.UNKNOWN:
            if self._state is PowerState.ERROR:
                raise PowerError("create a fresh simulation after an error")
            return self._state
        observed = self._switch.state(self._channel_id)
        if observed is PowerState.OFF:
            self._state = PowerState.OFF
            self._deadline_s = None
            return self._state
        if observed is PowerState.ON:
            self._state = PowerState.STARTING
            self._boot_ready_s = now + self._boot_s
            self._deadline_s = self._boot_ready_s
            return self._state

        self._state = PowerState.ERROR
        self._deadline_s = None
        raise PowerError(
            f"power precheck returned unknown state for {self._channel_id}"
        )

    def _require_precheck(self) -> None:
        if self._state is PowerState.UNKNOWN:
            raise PowerUnavailableError(
                "power lifecycle requires a successful precheck first"
            )
        if self._state is PowerState.ERROR:
            raise PowerUnavailableError(
                "power lifecycle is in error state and requires operator recovery"
            )

    def request_on(self) -> PowerState:
        self._require_precheck()
        now = self._now()

        if self._state is PowerState.OFF:
            confirmed = self._switch.set_power(self._channel_id, True)
            if confirmed is not PowerState.ON:
                self._state = PowerState.ERROR
                self._deadline_s = None
                raise PowerError(
                    f"power-on was not confirmed for {self._channel_id}"
                )
            self._state = PowerState.STARTING
            self._boot_ready_s = now + self._boot_s
            self._deadline_s = self._boot_ready_s
            return self._state

        if self._state is PowerState.COOLDOWN:
            # Output is intentionally still on during cooldown. A new need
            # cancels the pending off transition without power-cycling.
            if self._switch.state(self._channel_id) is not PowerState.ON:
                self._state = PowerState.ERROR
                self._deadline_s = None
                raise PowerError("simulated channel lost power during cooldown")
            if self._boot_ready_s is not None and now < self._boot_ready_s:
                self._state = PowerState.STARTING
                self._deadline_s = self._boot_ready_s
            else:
                self._state = PowerState.ON
                self._deadline_s = None
                self._boot_ready_s = None
            return self._state

        return self._state

    def release(self) -> PowerState:
        self._require_precheck()
        now = self._now()

        if self._state is PowerState.OFF:
            return self._state
        if self._state is PowerState.COOLDOWN:
            return self._state
        if self._state in {PowerState.STARTING, PowerState.ON}:
            self._state = PowerState.COOLDOWN
            self._deadline_s = max(now, self._boot_ready_s or now) + self._cooldown_s
            return self._state

        self._state = PowerState.ERROR
        raise PowerError(
            f"cannot release power from state {self._state.value}"
        )

    def tick(self) -> PowerState:
        self._require_precheck()
        now = self._now()

        if self._state is PowerState.STARTING:
            if self._deadline_s is not None and now < self._deadline_s:
                return self._state
            if self._switch.state(self._channel_id) is not PowerState.ON:
                self._state = PowerState.ERROR
                self._deadline_s = None
                raise PowerError(
                    f"powered channel did not remain on during boot: "
                    f"{self._channel_id}"
                )
            self._state = PowerState.ON
            self._deadline_s = None
            self._boot_ready_s = None
            return self._state

        if self._state is PowerState.COOLDOWN:
            if self._deadline_s is not None and now < self._deadline_s:
                return self._state
            confirmed = self._switch.set_power(self._channel_id, False)
            if confirmed is not PowerState.OFF:
                self._state = PowerState.ERROR
                self._deadline_s = None
                raise PowerError(
                    f"power-off was not confirmed for {self._channel_id}"
                )
            self._state = PowerState.OFF
            self._deadline_s = None
            self._boot_ready_s = None
            return self._state

        return self._state

class PowerDemandManager:
    """Reference-counted demand layer above power lifecycle controllers.

    Each consumer acquires a stable channel by its own stable consumer id.
    Power is requested on the first demand and released only after the final
    consumer lets go. Duplicate acquire/release calls are idempotent.
    """

    def __init__(
        self,
        controllers: dict[str, PowerLifecycleController],
    ) -> None:
        if any(type(c) is not PowerLifecycleController or key != c._channel_id
               for key,c in controllers.items()):
            raise ValueError("controller keys must match simulated channel IDs")
        self._controllers = dict(controllers)
        self._demands: dict[str, set[str]] = {
            channel_id: set()
            for channel_id in self._controllers
        }

    def _controller(self, channel_id: str) -> PowerLifecycleController:
        try:
            return self._controllers[channel_id]
        except KeyError as exc:
            raise PowerUnavailableError(
                f"unknown managed power channel: {channel_id}"
            ) from exc

    def precheck_all(self) -> dict[str, PowerState]:
        return {
            channel_id: controller.precheck()
            for channel_id, controller in self._controllers.items()
        }

    def demand_count(self, channel_id: str) -> int:
        self._controller(channel_id)
        return len(self._demands[channel_id])

    def acquire(self, channel_id: str, consumer_id: str) -> PowerState:
        controller = self._controller(channel_id)
        consumer = str(consumer_id).strip()
        if not consumer:
            raise ValueError("consumer_id is required")

        demands = self._demands[channel_id]
        if demands:
            state = controller.tick()
        else:
            if controller.state is PowerState.COOLDOWN:
                controller.tick()
            state = controller.request_on()
        demands.add(consumer)
        return state

    def release(self, channel_id: str, consumer_id: str) -> PowerState:
        controller = self._controller(channel_id)
        consumer = str(consumer_id).strip()
        if not consumer:
            raise ValueError("consumer_id is required")

        demands = self._demands[channel_id]
        if consumer not in demands:
            return controller.tick()

        if len(demands) > 1:
            state = controller.tick()
            demands.remove(consumer)
            return state
        state = controller.release()
        demands.remove(consumer)
        return state

    def tick(self) -> dict[str, PowerState]:
        return {
            channel_id: controller.tick()
            for channel_id, controller in self._controllers.items()
        }

class FixturePowerRouter:
    """Map stable fixture instance ids onto managed power channels."""

    def __init__(
        self,
        manager: PowerDemandManager,
        fixture_channels: dict[str, str],
    ) -> None:
        normalized: dict[str, str] = {}
        for fixture_id, channel_id in fixture_channels.items():
            fixture = str(fixture_id).strip()
            channel = str(channel_id).strip()
            if not fixture or not channel:
                raise ValueError("fixture and channel ids must be non-empty")
            if fixture in normalized or channel not in manager._controllers:
                raise ValueError("duplicate fixture or unknown channel")
            normalized[fixture] = channel
        self._manager = manager
        self._fixture_channels = normalized

    def precheck_all(self) -> dict[str, PowerState]:
        return self._manager.precheck_all()

    def managed_fixtures(self) -> tuple[str, ...]:
        return tuple(sorted(self._fixture_channels))

    def channel_for_fixture(self, fixture_id: str) -> str | None:
        return self._fixture_channels.get(str(fixture_id))

    def acquire_fixture(self, fixture_id: str) -> PowerState | None:
        fixture = str(fixture_id)
        channel = self._fixture_channels.get(fixture)
        if channel is None:
            return None
        return self._manager.acquire(channel, f"fixture:{fixture}")

    def release_fixture(self, fixture_id: str) -> PowerState | None:
        fixture = str(fixture_id)
        channel = self._fixture_channels.get(fixture)
        if channel is None:
            return None
        return self._manager.release(channel, f"fixture:{fixture}")

    def tick(self) -> dict[str, PowerState]:
        return self._manager.tick()


def simulate(config_path, events):
    """Simulate a saved version-1 configuration with a virtual event clock."""
    from .power_config import load_jopower_config
    config = load_jopower_config(config_path)
    if not config.channels:
        raise ValueError("at least one configured channel required")
    if not isinstance(events, list) or not 1 <= len(events) <= 1000:
        raise ValueError("expected 1 to 1000 simulated events")
    fixtures = {f: ch.channel_id for ch in config.channels for f in ch.fixtures}
    before = 0.0
    validated = []
    for row in events:
        if not isinstance(row, dict):
            raise ValueError("invalid event")
        action = row.get("action")
        if action == "tick":
            if set(row) != {"at", "action"}:
                raise ValueError("invalid tick")
        elif action in ("acquire", "release"):
            if (set(row) != {"at", "action", "fixture"} or
                    not isinstance(row["fixture"], str) or row["fixture"] not in fixtures):
                raise ValueError("unknown fixture or invalid event")
        else:
            raise ValueError("unknown simulation action")
        now = _seconds(row["at"])
        if now < before:
            raise ValueError("events must be chronological")
        validated.append((now, action, row.get("fixture")))
        before = now

    now = 0.0
    switch = NullPowerSwitch(tuple(ch.channel_id for ch in config.channels))
    controllers = {
        ch.channel_id: PowerLifecycleController(
            switch, ch.channel_id, boot_s=ch.boot_s, cooldown_s=ch.cooldown_s,
            clock=lambda: now)
        for ch in config.channels
    }
    manager = PowerDemandManager(controllers)
    router = FixturePowerRouter(manager, fixtures)
    router.precheck_all()
    rows = []
    for now, action, fixture in validated:
        router.tick()
        if action == "acquire":
            router.acquire_fixture(fixture)
        elif action == "release":
            router.release_fixture(fixture)
        router.tick()
        rows.append({
            "at": now,
            "action": action,
            "fixture": fixture,
            "channels": {
                key: {"state": c.state.value, "simulated_output_on": switch.state(key) is PowerState.ON,
                      "demands": manager.demand_count(key)}
                for key, c in controllers.items()
            },
        })
    return {"simulated": True, "hardware_verified": False, "execution_authorized": False,
            "enabled_in_input": config.enabled, "events": rows}


def main():
    import argparse
    import json
    from pathlib import Path
    import sys
    from .telemetry_summary import _unique_pairs, _invalid_constant
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    parser.add_argument("events")
    args = parser.parse_args()
    try:
        p = Path(args.events)
        if p.is_symlink() or not p.is_file():
            raise ValueError("regular events file required")
        with p.open("rb") as stream:
            raw = stream.read(262145)
        if len(raw) > 262144:
            raise ValueError("events file too large")
        events = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                            parse_constant=_invalid_constant)
        print(json.dumps(simulate(args.config, events), allow_nan=False))
    except (OSError, ValueError, PowerError, RecursionError):
        print("Invalid or unsupported power simulation input.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
