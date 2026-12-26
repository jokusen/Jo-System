"""Read-only preview of the existing JoPower fixture-to-power configuration."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import re
from pathlib import Path
from urllib.parse import urlsplit

from .shelly_local import _address
from .telemetry_summary import _unique_pairs, _invalid_constant


class JoPowerConfigError(ValueError):
    """Raised when a JoPower configuration is unsafe or inconsistent."""


@dataclass(frozen=True, slots=True)
class JoPowerDeviceConfig:
    device_id: str
    backend: str
    base_url: str
    switch_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class JoPowerChannelConfig:
    channel_id: str
    name: str
    device_id: str
    switch_id: int
    boot_s: float
    cooldown_s: float
    automatic_switching: bool
    fixtures: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class JoPowerConfig:
    format_version: int
    enabled: bool
    automatic_power_control: bool
    automatic_reenable_after_outage: bool
    devices: tuple[JoPowerDeviceConfig, ...]
    channels: tuple[JoPowerChannelConfig, ...]


def _object(value: object, field: str, keys: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != keys:
        raise JoPowerConfigError(f"{field} must contain exactly the expected fields")
    return value


def _list(value: object, field: str) -> list[object]:
    if not isinstance(value, list) or len(value) > 256:
        raise JoPowerConfigError(f"{field} must be a list")
    return value


def _nonempty_string(value: object, field: str) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > 256
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise JoPowerConfigError(f"{field} must be a non-empty string")
    return value.strip()


def _bool(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise JoPowerConfigError(f"{field} must be boolean")
    return value


def _nonnegative_float(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise JoPowerConfigError(f"{field} must be numeric")
    try:
        number = float(value)
    except OverflowError as exc:
        raise JoPowerConfigError(f"{field} must be finite") from exc
    if not math.isfinite(number) or number < 0:
        raise JoPowerConfigError(f"{field} must be non-negative")
    return number


def _origin(url: str) -> tuple[str, str, int]:
    # Validate a complete origin only. DNS names are retained as configuration
    # metadata; the public direct reader itself requires literal local IPv4.
    try:
        if any(c.isspace() or c in "\\%?#" for c in url):
            raise ValueError()
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port
        if parsed.username is not None or parsed.password is not None:
            raise JoPowerConfigError("device URL must not contain credentials")
        if (parsed.scheme not in {"http", "https"} or not host
                or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.?", host.lower())
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in host.lower().rstrip(".").split("."))
                or parsed.path not in ("", "/") or parsed.netloc.endswith(":")
                or (port is not None and not 1 <= port <= 65535)):
            raise ValueError()
        return parsed.scheme, host.lower().rstrip("."), port if port is not None else (443 if parsed.scheme == "https" else 80)
    except JoPowerConfigError:
        raise
    except ValueError as exc:
        raise JoPowerConfigError("invalid device origin URL") from exc


def _load_device(raw: object, index: int) -> JoPowerDeviceConfig:
    item = _object(raw, f"devices[{index}]", {"device_id", "backend", "base_url", "switch_ids"})
    device_id = _nonempty_string(item.get("device_id"), f"devices[{index}].device_id").lower()
    backend = _nonempty_string(item.get("backend"), f"devices[{index}].backend")
    if backend != "shelly_gen2plus_http":
        raise JoPowerConfigError(
            f"devices[{index}].backend is unsupported: {backend}"
        )
    base_url = _nonempty_string(item.get("base_url"), f"devices[{index}].base_url")
    _origin(base_url)
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", device_id):
        raise JoPowerConfigError("invalid device_id")

    switch_values = _list(item.get("switch_ids"), f"devices[{index}].switch_ids")
    switch_ids: list[int] = []
    for switch_index, value in enumerate(switch_values):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
            raise JoPowerConfigError(
                f"devices[{index}].switch_ids[{switch_index}] must be a non-negative integer"
            )
        switch_ids.append(value)
    if not switch_ids:
        raise JoPowerConfigError(f"devices[{index}].switch_ids must not be empty")
    if len(set(switch_ids)) != len(switch_ids):
        raise JoPowerConfigError(f"devices[{index}].switch_ids contains duplicates")

    return JoPowerDeviceConfig(
        device_id=device_id,
        backend=backend,
        base_url=base_url.rstrip("/"),
        switch_ids=tuple(switch_ids),
    )


def _load_channel(
    raw: object,
    index: int,
    devices: dict[str, JoPowerDeviceConfig],
    *,
    automatic_power_control: bool,
) -> JoPowerChannelConfig:
    item = _object(raw, f"channels[{index}]", {"channel_id", "name", "device_id", "switch_id", "boot_s", "cooldown_s", "automatic_switching", "fixtures"})
    device_id = _nonempty_string(
        item.get("device_id"), f"channels[{index}].device_id"
    ).lower()
    device = devices.get(device_id)
    if device is None:
        raise JoPowerConfigError(
            f"channels[{index}].device_id references unknown device"
        )

    switch_id = item.get("switch_id")
    if isinstance(switch_id, bool) or not isinstance(switch_id, int) or not 0 <= switch_id <= 255:
        raise JoPowerConfigError(
            f"channels[{index}].switch_id must be a non-negative integer"
        )
    if switch_id not in device.switch_ids:
        raise JoPowerConfigError(
            f"channels[{index}].switch_id is not exposed by its device"
        )

    expected_channel_id = f"shelly:{device_id}:switch:{switch_id}"
    channel_id = _nonempty_string(
        item.get("channel_id"), f"channels[{index}].channel_id"
    )
    if channel_id != expected_channel_id:
        raise JoPowerConfigError(
            f"channels[{index}].channel_id must be {expected_channel_id}"
        )

    automatic_switching = _bool(
        item.get("automatic_switching"), f"channels[{index}].automatic_switching"
    )
    if automatic_switching and not automatic_power_control:
        raise JoPowerConfigError(
            "channel automatic_switching requires automatic_power_control"
        )

    fixtures_raw = _list(item.get("fixtures"), f"channels[{index}].fixtures")
    fixtures = tuple(
        _nonempty_string(value, f"channels[{index}].fixtures")
        for value in fixtures_raw
    )
    if len(set(fixtures)) != len(fixtures):
        raise JoPowerConfigError(
            f"channels[{index}].fixtures contains duplicate fixture ids"
        )

    return JoPowerChannelConfig(
        channel_id=channel_id,
        name=_nonempty_string(item.get("name"), f"channels[{index}].name"),
        device_id=device_id,
        switch_id=switch_id,
        boot_s=_nonnegative_float(item.get("boot_s"), f"channels[{index}].boot_s"),
        cooldown_s=_nonnegative_float(
            item.get("cooldown_s"), f"channels[{index}].cooldown_s"
        ),
        automatic_switching=automatic_switching,
        fixtures=fixtures,
    )


def load_jopower_config(path: str | Path) -> JoPowerConfig:
    # Explicit trusted local file only; no automatic configuration search.
    try:
        p = Path(path)
        if p.is_symlink() or not p.is_file():
            raise ValueError("regular file required")
        with p.open("rb") as stream:
            data = stream.read(262145)
        if len(data) > 262144:
            raise ValueError("configuration too large")
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_pairs,
                         parse_constant=_invalid_constant)
    except (OSError, ValueError, RecursionError) as exc:
        raise JoPowerConfigError("cannot read JoPower configuration") from exc

    root = _object(raw, "root", {"format_version", "enabled", "automatic_power_control",
                                  "automatic_reenable_after_outage", "devices", "channels"})
    version = root.get("format_version")
    if type(version) is not int or version != 1:
        raise JoPowerConfigError(f"unsupported format_version: {version!r}")

    enabled = _bool(root.get("enabled"), "enabled")
    automatic_power_control = _bool(
        root.get("automatic_power_control"), "automatic_power_control"
    )
    automatic_reenable_after_outage = _bool(
        root.get("automatic_reenable_after_outage"),
        "automatic_reenable_after_outage",
    )
    if automatic_reenable_after_outage:
        raise JoPowerConfigError(
            "automatic reenable after outage is intentionally disabled"
        )
    if automatic_power_control:
        raise JoPowerConfigError(
            "automatic_power_control not allowed in read-only preview"
        )

    device_items = _list(root.get("devices"), "devices")
    devices_list = tuple(
        _load_device(value, index)
        for index, value in enumerate(device_items)
    )
    devices: dict[str, JoPowerDeviceConfig] = {}
    endpoints = set()
    for device in devices_list:
        endpoint = _origin(device.base_url)
        if endpoint in endpoints:
            raise JoPowerConfigError("duplicate configured endpoint")
        endpoints.add(endpoint)
        if device.device_id in devices:
            raise JoPowerConfigError(
                f"duplicate device_id: {device.device_id}"
            )
        devices[device.device_id] = device

    channel_items = _list(root.get("channels"), "channels")
    channels_list = tuple(
        _load_channel(
            value,
            index,
            devices,
            automatic_power_control=automatic_power_control,
        )
        for index, value in enumerate(channel_items)
    )

    seen_channels: set[str] = set()
    fixture_channels: dict[str, str] = {}
    for channel in channels_list:
        if channel.channel_id in seen_channels:
            raise JoPowerConfigError(
                f"duplicate channel_id: {channel.channel_id}"
            )
        seen_channels.add(channel.channel_id)
        for fixture_id in channel.fixtures:
            existing = fixture_channels.get(fixture_id)
            if existing is not None:
                raise JoPowerConfigError(
                    f"fixture {fixture_id!r} is assigned to more than one power channel"
                )
            fixture_channels[fixture_id] = channel.channel_id

    return JoPowerConfig(
        format_version=1,
        enabled=enabled,
        automatic_power_control=automatic_power_control,
        automatic_reenable_after_outage=False,
        devices=devices_list,
        channels=channels_list,
    )


def preview(path: str | Path) -> dict:
    """Summarize a configuration without exposing identifiers or authorizing I/O."""
    cfg = load_jopower_config(path)
    compatible = set()
    for device in cfg.devices:
        scheme, host, port = _origin(device.base_url)
        if scheme == "http":
            try:
                _address(f"{host}:{port}")
            except ValueError:
                continue
            compatible.add(device.device_id)
    return {
        "format_version": cfg.format_version,
        "enabled_in_input": cfg.enabled,
        "devices": len(cfg.devices),
        "configured_channels": len(cfg.channels),
        "fixture_assignments": sum(len(ch.fixtures) for ch in cfg.channels),
        "unassigned_switches": sum(len(d.switch_ids) for d in cfg.devices) - len(cfg.channels),
        "channels_with_supported_address": sum(ch.device_id in compatible for ch in cfg.channels),
        "execution_authorized": False,
        "device_identity_verified": False,
    }


def main():
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    args = parser.parse_args()
    try:
        print(json.dumps(preview(args.config), allow_nan=False))
    except JoPowerConfigError:
        print("Invalid or unsupported read-only JoPower configuration.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
