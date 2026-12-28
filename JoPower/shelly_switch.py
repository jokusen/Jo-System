"""Existing JoPower Shelly switch/meter adapter, explicitly scoped local operation.

Not connected to the public lifecycle simulator or any service. No network
activity during construction, discovery or automatic switching.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
import re
import threading
import time
from typing import Callable, Protocol, Sequence

from .lifecycle_simulation import PowerError, PowerUnavailableError, PowerState, PowerChannel, NullPowerSwitch
from .shelly_local import _ReadOnlyTransport, _address, _MAX_RESPONSE
from .telemetry_record import _number
from .telemetry_summary import _unique_pairs, _invalid_constant


class PowerIdentityError(PowerError):
    """Unexpected identity or component; no subsequent request is authorized."""


class PowerReportedFault(PowerError):
    """The device reported a fault; no further confirmation is attempted."""


def _scope(device_id, switch_ids, allow_switching):
    if (type(device_id) is not str or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,127}",device_id)
            or type(allow_switching) is not bool):
        raise ValueError("exact device ID and boolean switching flag required")
    if not isinstance(switch_ids,(list,tuple)):
        raise ValueError("explicit switch IDs required")
    ids=tuple(switch_ids)
    if not ids or any(type(i) is not int or not 0<=i<=255 for i in ids) or len(set(ids))!=len(ids):
        raise ValueError("unique nonnegative integer switch IDs required")
    return device_id,ids


def _check_status(result, component):
    if (not isinstance(result,dict) or "error" in result or type(result.get("id")) is not int
            or result["id"]!=component):
        raise PowerIdentityError("switch component or response mismatch")
    faults=result.get("errors",[])
    if not isinstance(faults,list) or faults:
        raise PowerReportedFault("switch reports an error")


def _check_set(result):
    if not isinstance(result,dict) or "error" in result or type(result.get("was_on")) is not bool:
        raise PowerError("switch command not acknowledged")


@dataclass(frozen=True)
class PowerMeasurement:
    channel_id: str
    monotonic_s: float
    observed_at_utc: str
    voltage_v: float | None = None
    current_a: float | None = None
    active_power_w: float | None = None
    apparent_power_va: float | None = None
    power_factor: float | None = None
    energy_wh: float | None = None
    temperature_c: float | None = None
    simulated: bool = False


class PowerSwitch(Protocol):
    """Abstract switching backend. Implementations must use stable channel IDs."""

    def channels(self) -> Sequence[PowerChannel]: ...

    def state(self, channel_id: str) -> PowerState: ...

    def set_power(self, channel_id: str, enabled: bool) -> PowerState: ...


class PowerMeter(Protocol):
    """Abstract metering backend using the same stable channel-ID namespace."""

    def channels(self) -> Sequence[PowerChannel]: ...

    def read(self, channel_id: str) -> PowerMeasurement: ...


class NullPowerMeter:
    """Deterministic zero-valued test meter; performs no network or hardware I/O."""

    def __init__(self, channel_ids: Sequence[str] = ()) -> None:
        self._channels = tuple(PowerChannel(str(channel_id), str(channel_id)) for channel_id in channel_ids)
        self._ids = {channel.channel_id for channel in self._channels}

    def channels(self) -> Sequence[PowerChannel]:
        return self._channels

    def read(self, channel_id: str) -> PowerMeasurement:
        if channel_id not in self._ids:
            raise PowerUnavailableError(f"unknown NullPowerMeter channel: {channel_id}")
        return PowerMeasurement(
            channel_id=channel_id,
            monotonic_s=time.monotonic(),
            observed_at_utc=datetime.now(timezone.utc).isoformat(),
            voltage_v=0.0,
            current_a=0.0,
            active_power_w=0.0,
            apparent_power_va=0.0,
            power_factor=None,
            energy_wh=0.0,
            temperature_c=None,
            simulated=True,
        )


def require_real_jopower(enabled: bool) -> None:
    """Keep global automatic JoPower control disabled; the scoped adapter is separate."""

    if enabled:
        raise PowerUnavailableError(
            "Global automatic JoPower control remains unavailable; use Null backends for simulation."
        )

class ShellyRpcTransport(Protocol):
    """Minimal injected transport used by Shelly Gen2+/Gen3 power backends."""

    def call(
        self,
        method: str,
        params: dict[str, object] | None = None,
    ) -> dict[str, object]: ...


class HttpShellyRpcTransport:
    """Bound to one explicitly trusted local Shelly and exact switch IDs.

    Reads use the existing direct transport. POST is confined to Switch.Set,
    requires a separate constructor opt-in, a matching identity and a clean
    pre-read. No redirect, proxy, credentials, DNS, restart or command retry.
    HTTP identity is self-reported, not cryptographic device authentication.
    """

    def __init__(self, base_url: str, *, device_id: str, switch_ids=(0,),
                 allow_switching: bool=False, timeout_s: float=2.0):
        self._device_id,self._switch_ids=_scope(device_id,switch_ids,allow_switching)
        if type(base_url) is not str or not re.fullmatch(r"http://[0-9.]+(?::[0-9]{1,5})?/?",base_url):
            raise ValueError("explicit local HTTP origin required")
        self._host,self._port=_address(base_url.removeprefix("http://").rstrip("/"))
        self._reader=_ReadOnlyTransport(f"{self._host}:{self._port}",timeout_s)
        self._timeout_s=timeout_s
        self._allow_switching=allow_switching
        self._lock=threading.Lock()

    @property
    def device_id(self): return self._device_id
    @property
    def switch_ids(self): return self._switch_ids
    @property
    def allow_switching(self): return self._allow_switching

    def _identity(self):
        info=self._reader.call("Shelly.GetDeviceInfo")
        if info.get("id")!=self.device_id or type(info.get("gen")) is not int or info["gen"]<2:
            raise PowerIdentityError("Shelly device identity mismatch")

    def _status(self,component):
        status=self._reader.call("Switch.GetStatus",component)
        _check_status(status,component)
        return status

    def _post(self,params):
        conn=HTTPConnection(self._host,self._port,timeout=self._timeout_s)
        try:
            conn.request("POST","/rpc/Switch.Set",body=json.dumps(params,separators=(",",":")).encode(),
                         headers={"Content-Type":"application/json","Accept":"application/json","Connection":"close"})
            with conn.getresponse() as response:
                if response.status!=200:
                    raise PowerUnavailableError("Shelly switch command unsuccessful; state unknown")
                if response.length is not None and response.length>_MAX_RESPONSE:
                    raise PowerError("Shelly response too large")
                raw=response.read(_MAX_RESPONSE+1)
                if response.length not in (0,None):
                    raise PowerError("incomplete switch response")
        finally:
            conn.close()
        if len(raw)>_MAX_RESPONSE:
            raise PowerError("Shelly response too large")
        result=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        _check_set(result)
        return result

    def call(self,method,params=None):
        if method not in ("Switch.GetStatus","Switch.Set") or type(params) is not dict:
            raise ValueError("unsupported RPC method")
        params=dict(params)
        component=params.get("id")
        if type(component) is not int or component not in self.switch_ids:
            raise ValueError("component is outside explicit scope")
        if method=="Switch.GetStatus":
            if set(params)!={"id"}:
                raise ValueError("invalid read parameters")
        else:
            if not self.allow_switching:
                raise PowerUnavailableError("Shelly switching is not armed for this transport")
            if set(params)!={"id","on","tag"} or type(params["on"]) is not bool or params["tag"]!="jolight":
                raise ValueError("invalid switch command")
        with self._lock:
            try:
                self._identity()
                before=self._status(component)
                self._identity()
                if method=="Switch.GetStatus":
                    return before
                if type(before.get("output")) is not bool:
                    raise PowerError("switch state is unknown")
                result=self._post(params)
                self._identity()
                return result
            except (OSError,HTTPException,ValueError,TypeError,UnicodeError,RecursionError) as exc:
                raise PowerUnavailableError("Shelly RPC unavailable; switch state not confirmed") from exc


class ShellyGen2PlusPower:
    """Shelly Gen2+/Gen3 switch+meter backend.

    Construction performs no network I/O. Real switching is disabled unless
    allow_switching is explicitly set by a higher-level approved local
    control path. Unit tests should inject a fake transport.
    """

    def __init__(
        self,
        transport: ShellyRpcTransport,
        *,
        device_id: str,
        switch_ids: Sequence[int] = (0,),
        allow_switching: bool = False,
        confirmation_attempts: int = 3,
        confirmation_delay_s: float = 0.1,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        normalized_device, normalized_ids = _scope(device_id, switch_ids, allow_switching)
        if type(confirmation_attempts) is not int or not 1 <= confirmation_attempts <= 5:
            raise ValueError("confirmation_attempts must be between 1 and 5")
        if type(confirmation_delay_s) not in (int,float) or not 0 <= confirmation_delay_s <= 2:
            raise ValueError("confirmation_delay_s must be between 0 and 2")
        if isinstance(transport,HttpShellyRpcTransport):
            if (transport.device_id != normalized_device or transport.switch_ids != normalized_ids
                    or allow_switching and not transport.allow_switching):
                raise ValueError("transport and backend scope mismatch")
        self._transport = transport
        self._command_lock = threading.Lock()
        self._device_id = normalized_device
        self._allow_switching = allow_switching
        self._confirmation_attempts = int(confirmation_attempts)
        self._confirmation_delay_s = float(confirmation_delay_s)
        self._sleeper = sleeper
        self._channels = tuple(
            PowerChannel(
                channel_id=self._channel_id(switch_id),
                name=f"{normalized_device} switch {switch_id}",
            )
            for switch_id in normalized_ids
        )
        self._switch_ids = {
            channel.channel_id: switch_id
            for channel, switch_id in zip(self._channels, normalized_ids)
        }

    def _channel_id(self, switch_id: int) -> str:
        return f"shelly:{self._device_id}:switch:{switch_id}"

    def channels(self) -> Sequence[PowerChannel]:
        return self._channels

    def _switch_id(self, channel_id: str) -> int:
        try:
            return self._switch_ids[channel_id]
        except KeyError as exc:
            raise PowerUnavailableError(
                f"unknown Shelly power channel: {channel_id}"
            ) from exc

    def _status(self, channel_id: str) -> dict[str, object]:
        switch_id = self._switch_id(channel_id)
        result = self._transport.call("Switch.GetStatus", {"id": switch_id})
        _check_status(result, switch_id)
        return result

    def state(self, channel_id: str) -> PowerState:
        if channel_id not in self._switch_ids:
            return PowerState.UNKNOWN
        status = self._status(channel_id)
        output = status.get("output")
        if output is True:
            return PowerState.ON
        if output is False:
            return PowerState.OFF
        return PowerState.UNKNOWN

    def read(self, channel_id: str) -> PowerMeasurement:
        status = self._status(channel_id)
        aenergy = status.get("aenergy")
        aenergy_obj = aenergy if isinstance(aenergy, dict) else {}
        temperature = status.get("temperature")
        temperature_obj = temperature if isinstance(temperature, dict) else {}
        return PowerMeasurement(
            channel_id=channel_id,
            monotonic_s=time.monotonic(),
            observed_at_utc=datetime.now(timezone.utc).isoformat(),
            voltage_v=_number(status.get("voltage"),0,1e9),
            current_a=_number(status.get("current"),0,1e9),
            active_power_w=_number(status.get("apower"),-1e9,1e9),
            apparent_power_va=None,
            power_factor=None,
            energy_wh=_number(aenergy_obj.get("total"),0,1e15),
            temperature_c=_number(temperature_obj.get("tC"),-273.15,1000),
            simulated=False,
        )

    def set_power(self, channel_id: str, enabled: bool) -> PowerState:
        # Keep the command and its readback together within this backend.
        with self._command_lock:
            return self._set_power_locked(channel_id,enabled)

    def _set_power_locked(self, channel_id: str, enabled: bool) -> PowerState:
        switch_id = self._switch_id(channel_id)
        if not self._allow_switching:
            raise PowerUnavailableError(
                "Shelly switching is not armed for this backend"
            )

        if type(enabled) is not bool:
            raise ValueError("explicit boolean switch state required")
        desired = enabled
        result = self._transport.call(
            "Switch.Set",
            {"id": switch_id, "on": desired, "tag": "jolight"},
        )
        _check_set(result)

        expected = PowerState.ON if desired else PowerState.OFF
        confirmed = PowerState.UNKNOWN
        last_error: PowerError | None = None
        for attempt in range(1, self._confirmation_attempts + 1):
            try:
                confirmed = self.state(channel_id)
                last_error = None
            except (PowerIdentityError,PowerReportedFault):
                raise
            except PowerError as exc:
                last_error = exc
                confirmed = PowerState.UNKNOWN

            if confirmed is expected:
                return confirmed

            if attempt < self._confirmation_attempts and self._confirmation_delay_s:
                self._sleeper(self._confirmation_delay_s)

        if last_error is not None:
            raise PowerError(
                f"Shelly output confirmation failed after "
                f"{self._confirmation_attempts} confirmation attempts"
            ) from last_error

        raise PowerError(
            f"Shelly output did not confirm requested state after "
            f"{self._confirmation_attempts} confirmation attempts: "
            f"expected {expected.value}, got {confirmed.value}"
        )

