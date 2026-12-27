"""JoCam role registry and serialized stock evaluation diagnostics.

Only explicitly supplied trusted private copies. No camera access or operation.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

from .jocam_endpoints import _device_id, _identity, _unique_pairs

LEFT, RIGHT = "kicam_left", "kicam_right"
ROLES = (LEFT, RIGHT)
MODE = "serialized_stock_sscma"
MAX_REPORT_BYTES = 16 * 1024 * 1024
MAX_PAIRS = 1000


def _invalid_constant(_):
    raise ValueError("Invalid JSON constant")


def _read(path: Path, limit: int):
    before = _identity(path)
    if before is None:
        raise ValueError("Missing file")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit or _identity(path) != before:
        raise ValueError("File changed or exceeded size limit")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                      parse_constant=_invalid_constant)


def _role(value):
    if not isinstance(value, str) or value not in ROLES:
        raise ValueError("Invalid KiCam role")
    return value


class RoleRegistry:
    """Original one-to-one role assignment; use only a private copy, one writer."""
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict[str, str]:
        if _identity(self.path) is None:
            return {}
        doc = _read(self.path, 65536)
        if not isinstance(doc, dict) or set(doc) != {"schema", "roles"} or doc["schema"] != "jocam-roles-v1":
            raise ValueError("Invalid role registry schema")
        roles = doc["roles"]
        if not isinstance(roles, dict) or len(roles) > len(ROLES):
            raise ValueError("Invalid role registry entries")
        parsed = {_device_id(key): _role(value) for key, value in roles.items()}
        if len(set(parsed.values())) != len(parsed):
            raise ValueError("Duplicate role assignment")
        return parsed

    def assign(self, device_id: str, role: str) -> None:
        device_id, role = _device_id(device_id), _role(role)
        before = _identity(self.path)
        roles = {key: value for key, value in self.load().items() if value != role and key != device_id}
        roles[device_id] = role
        if _identity(self.path) != before:
            raise ValueError("Role registry changed")
        doc = {"schema": "jocam-roles-v1", "roles": roles}
        payload = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
        fd, name = tempfile.mkstemp(prefix=".jocam-roles-", dir=self.path.parent)
        temp = Path(name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if _identity(self.path) != before:
                raise ValueError("Role registry changed during update")
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)

    def role_for(self, device_id: str) -> str | None:
        return self.load().get(_device_id(device_id))


def _obj(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid evaluation object")
    return value


def _array(value, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError("Invalid evaluation list")
    return value


def _count(value, maximum=2**63-1):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("Invalid evaluation integer")
    return value


def _same_number(value, expected):
    if type(value) not in (int, float) or not -1e20 <= value <= 1e20 or not math.isclose(value, expected, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError("Inconsistent reported value")


def _false_fields(row):
    if row.get("hardware_synchronized") is not False or row.get("overlapping_invoke") is not False:
        raise ValueError("Unsupported timing declaration")


def _roles_by_id(raw):
    devices = {}
    seen_roles = set()
    for item in _array(raw, 256):
        item = _obj(item)
        identity = _device_id(item.get("device_id"))
        role = item.get("role")
        if role is not None and (not isinstance(role, str) or role not in (*ROLES, "calcam")):
            raise ValueError("Invalid declared device role")
        if identity in devices or (role is not None and role in seen_roles):
            raise ValueError("Duplicate device or role")
        seen_roles.add(role)
        devices[identity] = role
    if not set(ROLES) <= seen_roles:
        raise ValueError("Missing left/right camera")
    return devices


def _statistics(rows, roles, minimum):
    received = set()
    total_logical = total_attempts = total_timeouts = total_recovered = total_opportunities = 0
    for item in _array(rows, 256):
        item = _obj(item)
        identity = _device_id(item.get("device_id"))
        if identity not in roles or identity in received or "role" not in item or item["role"] != roles[identity]:
            raise ValueError("Unknown or duplicate counter device")
        received.add(identity)
        attempts, timeouts, logical, successes, recovered, unrecovered, opportunities = (
            _count(item.get(key)) for key in ("invoke_attempts_total","invoke_timeouts_total","logical_invokes_total",
                                             "successful_invokes","recovered_invokes","unrecovered_invokes",
                                             "recovery_opportunities"))
        if successes + unrecovered != logical or recovered > successes or opportunities != recovered + unrecovered:
            raise ValueError("Inconsistent logical INVOKE counters")
        if not logical <= attempts <= 3 * logical or timeouts > attempts - successes or recovered > timeouts:
            raise ValueError("Inconsistent attempt counters")
        _same_number(item.get("recovery_rate"), recovered / opportunities if opportunities else 0)
        bounds=minimum[identity]
        if any(actual < bound for actual, bound in zip(
                (logical, attempts, timeouts, successes, recovered, unrecovered), bounds)):
            raise ValueError("Counters below recorded pair activity")
        total_logical += logical
        total_attempts += attempts
        total_timeouts += timeouts
        total_recovered += recovered
        total_opportunities += opportunities
    if received != set(roles):
        raise ValueError("Missing device counters")
    return {"cumulative_invokes":total_logical,"cumulative_attempts":total_attempts,
            "cumulative_timeouts":total_timeouts,"cumulative_recovered":total_recovered,
            "cumulative_recovery_opportunities":total_opportunities,
            "cumulative_recovery_rate":total_recovered / total_opportunities if total_opportunities else None}


def summarize_evaluation(raw: Any) -> dict:
    """Recompute pair status and request/receive skew from saved host timestamps."""
    doc = _obj(raw)
    if doc.get("schema") != "jocam-stock-evaluation-v2" or doc.get("hardware_action") != "NONE":
        raise ValueError("Unsupported evaluation")
    timing = _obj(doc.get("timing"))
    _false_fields(timing)
    if timing.get("not_hardware_synchronized") is not True:
        raise ValueError("Unsupported synchronization declaration")
    roles = _roles_by_id(doc.get("devices"))
    minimum = {identity: [0]*6 for identity in roles}
    by_role = {role: identity for identity, role in roles.items() if role in ROLES}
    previous_receive = None
    pairs = _array(doc.get("pairs"), MAX_PAIRS)
    if not pairs:
        raise ValueError("Empty evaluation")
    success = 0
    request_skews, receive_skews = [], []
    for index, row in enumerate(pairs, 1):
        row = _obj(row)
        if _count(row.get("pair_id")) != index or row.get("acquisition_mode") != MODE:
            raise ValueError("Inconsistent pair identity")
        _false_fields(row)
        order = list(ROLES if index % 2 else ROLES[::-1])
        if row.get("order") != order:
            raise ValueError("Inconsistent pair order")
        frames = {}
        for item in _array(row.get("frames"), 2):
            item = _obj(item)
            role = _role(item.get("role"))
            identity = _device_id(item.get("device_id"))
            if roles.get(identity) != role or role in frames:
                raise ValueError("Inconsistent frame role or identity")
            request = _count(item.get("request_monotonic_ns"))
            receive = _count(item.get("receive_monotonic_ns"))
            attempts = _count(item.get("attempts"), 3)
            timeouts = _count(item.get("timeout_count"), 3)
            if receive < request or attempts == 0 or timeouts != attempts - 1 or item.get("recovered") is not (timeouts > 0):
                raise ValueError("Invalid frame timing or recovery metadata")
            frames[role] = (request, receive)
            minimum[identity] = [a+b for a,b in zip(minimum[identity],
                                 (1, attempts, timeouts, 1, int(timeouts > 0), 0))]
        errors = _obj(row.get("errors"))
        if set(errors) != set(ROLES) - set(frames) or any(not isinstance(value, dict) for value in errors.values()):
            raise ValueError("Pair error coverage does not match frames")
        for role, error in errors.items():
            timeout_flag = error.get("camera_timeout", False)
            if type(timeout_flag) is not bool:
                raise ValueError("Invalid pair error timeout flag")
            attempts = _count(error.get("attempts", 1), 3)
            timeouts = _count(error.get("timeout_count", int(timeout_flag)), 3)
            if attempts == 0 or timeouts > attempts or (timeout_flag and timeouts == 0):
                raise ValueError("Invalid pair error counts")
            identity = by_role[role]
            minimum[identity] = [a+b for a,b in zip(minimum[identity],
                                 (1, attempts, timeouts, 0, 0, 1))]
        for role in order:
            if role in frames:
                request, receive = frames[role]
                if previous_receive is not None and request < previous_receive:
                    raise ValueError("Recorded pair intervals overlap or run backward")
                previous_receive = receive
        complete = set(frames) == set(ROLES)
        if row.get("pair_success") is not complete:
            raise ValueError("Inconsistent pair success")
        if complete:
            first, second = (frames[role] for role in order)
            if first[1] > second[0]:
                raise ValueError("Recorded pair intervals overlap or are out of order")
            req = abs(first[0] - second[0]) / 1e6
            recv = abs(first[1] - second[1]) / 1e6
            _same_number(row.get("request_skew_ms"), req)
            _same_number(row.get("receive_skew_ms"), recv)
            request_skews.append(req)
            receive_skews.append(recv)
            success += 1
        elif row.get("request_skew_ms") is not None or row.get("receive_skew_ms") is not None:
            raise ValueError("Incomplete pair cannot have pair skew")
    counters = _statistics(doc.get("device_statistics"), roles, minimum)
    stats = _obj(doc.get("statistics"))
    failed = len(pairs) - success
    if stats.get("acquisition_mode") != MODE or _count(stats.get("successful_pairs")) != success or _count(stats.get("failed_pairs")) != failed:
        raise ValueError("Inconsistent pair totals")
    _same_number(stats.get("pair_success_rate"), success / len(pairs))
    return {"schema":"jocam-evaluation-summary-v1","successful_pairs":success,"failed_pairs":failed,
            "pair_success_rate":success / len(pairs),
            "max_request_skew_ms":max(request_skews, default=None),
            "max_receive_skew_ms":max(receive_skews, default=None),
            "reported_devices":len(roles), **counters,
            "hardware_sync_verified":False,"physical_identity_verified":False,
            "hardware_control":False,"image_content_verified":False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("roles", "evaluation"))
    parser.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.kind == "roles":
            roles = RoleRegistry(args.file).load()
            present = _identity(args.file) is not None
            result = {"present":present,"assigned_roles":len(roles),"both_roles_assigned":len(roles)==2,
                      "physical_identity_verified":False}
            status = 0 if present else 2
        else:
            result = summarize_evaluation(_read(args.file, MAX_REPORT_BYTES))
            status = 0
        print(json.dumps(result, allow_nan=False, sort_keys=True))
        return status
    except (OSError, ValueError, RecursionError):
        print("Invalid or unavailable JoCam record", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
