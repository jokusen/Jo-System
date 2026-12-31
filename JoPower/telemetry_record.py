"""JoPower source descriptors, telemetry records and local single-writer recorder."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib, json, os
from pathlib import Path
from typing import Any, Mapping

# Conservative reader policy, not a provider timing specification.
HEMS_MAX_POINT_AGE_S = 120


class PowerDomain(str, Enum):
    JOLAB_POWER = "JOLAB_POWER"
    HOUSE_MAIN = "HOUSE_MAIN"
    AUXILIARY = "AUXILIARY_UNASSIGNED"
    EV_CHARGING = "EV_CHARGING"
    HEMS = "HEMS"
    PV = "PV"


def _required_text(value: object, name: str) -> str:
    if not isinstance(value,str) or not value.strip() or len(value)>256:
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _json_copy(value: Any) -> Any:
    try:
        return json.loads(
            json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("value must be finite JSON data") from exc


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _sha256_json(value: Any) -> str:
    return _sha256_bytes(_canonical(value).encode("utf-8"))


@dataclass(frozen=True, slots=True)
class PowerSourceDescriptor:
    source_id: str
    domain: PowerDomain | str
    backend: str
    device_id: str
    channel_id: str
    read_only: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_id", _required_text(self.source_id, "source_id"))
        object.__setattr__(self, "domain", PowerDomain(self.domain))
        object.__setattr__(self, "backend", _required_text(self.backend, "backend"))
        object.__setattr__(self, "device_id", _required_text(self.device_id, "device_id"))
        object.__setattr__(self, "channel_id", _required_text(self.channel_id, "channel_id"))
        if not isinstance(self.read_only, bool):
            raise ValueError("read_only must be boolean")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "domain": self.domain.value,
            "backend": self.backend,
            "device_id": self.device_id,
            "channel_id": self.channel_id,
            "read_only": self.read_only,
        }

    @property
    def fingerprint(self) -> str:
        return _sha256_json(self.to_dict())


@dataclass(frozen=True, slots=True)
class PowerTelemetryRecord:
    source: PowerSourceDescriptor
    observed_at_utc: str
    monotonic_s: float
    metrics: Mapping[str, Any]
    online: bool
    quality: str
    event: str | None = None
    phase: str | None = None
    run_id: str | None = None
    fixture_id: str | None = None
    source_reference: str | None = None
    software_fingerprint: str = ""
    config_fingerprint: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.source,PowerSourceDescriptor):
            raise ValueError("invalid source")
        _stamp(self.observed_at_utc)
        if _number(self.monotonic_s,0,1e15) is None:
            raise ValueError("invalid monotonic timestamp")
        if not isinstance(self.metrics,Mapping) or not isinstance(self.extra,Mapping):
            raise ValueError("metrics and extra must be mappings")
        for value in (self.event,self.phase,self.run_id,self.fixture_id,self.source_reference):
            if value is not None and (not isinstance(value,str) or len(value)>4096):
                raise ValueError("invalid optional record reference")
        for value in (self.software_fingerprint,self.config_fingerprint):
            if not isinstance(value,str) or len(value)>4096:
                raise ValueError("invalid fingerprint")
        if not isinstance(self.online, bool):
            raise ValueError("online must be boolean")
        _required_text(self.quality, "quality")
        if len(self.quality)>128:
            raise ValueError("invalid quality")
        _json_copy(dict(self.metrics))
        _json_copy(dict(self.extra))

    def to_dict(self, *, include_id: bool = True) -> dict[str, Any]:
        result = {
            "schema": "jolight.power-telemetry/v1",
            "source": self.source.to_dict(),
            "observed_at_utc": self.observed_at_utc,
            "monotonic_s": float(self.monotonic_s),
            "metrics": _json_copy(dict(self.metrics)),
            "online": self.online,
            "quality": self.quality,
            "event": self.event,
            "phase": self.phase,
            "run_id": self.run_id,
            "fixture_id": self.fixture_id,
            "source_reference": self.source_reference,
            "software_fingerprint": self.software_fingerprint,
            "config_fingerprint": self.config_fingerprint,
            "extra": _json_copy(dict(self.extra)),
        }
        result["record_id"] = _sha256_json(result)
        validate_record(result)
        if not include_id:
            del result["record_id"]
        return result


MAX_BYTES = 16 * 1024 * 1024
MAX_LINE = 128 * 1024
MAX_ROWS = 100_000

def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        return None
    return float(value)


def _stamp(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("invalid timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("missing timezone")
    return parsed.astimezone(timezone.utc)


def validate_record(row):
    if not isinstance(row, dict) or row.get("schema") != "jolight.power-telemetry/v1":
        raise ValueError("invalid telemetry schema")
    source = row.get("source")
    if not isinstance(source, dict) or set(source) != {
        "source_id","domain","backend","device_id","channel_id","read_only"
    }:
        raise ValueError("incomplete source descriptor")
    if (any(not isinstance(source[k], str) or not source[k].strip() or len(source[k]) > 256
            for k in ("source_id","domain","backend","device_id","channel_id"))
            or type(source["read_only"]) is not bool
            or source["domain"] not in {d.value for d in PowerDomain}):
        raise ValueError("invalid source descriptor")
    record_id = row.get("record_id")
    if not isinstance(record_id, str) or len(record_id) != 71:
        raise ValueError("missing or invalid record identity")
    body = {k:v for k,v in row.items() if k != "record_id"}
    if record_id != _sha256_json(body):
        raise ValueError("record hash mismatch")
    if (not isinstance(row.get("metrics"), dict) or type(row.get("online")) is not bool
            or not isinstance(row.get("quality"), str) or not row["quality"].strip()
            or len(row["quality"]) > 128):
        raise ValueError("invalid observation fields")
    if _number(row.get("monotonic_s"), 0, 1e15) is None:
        raise ValueError("invalid monotonic timestamp")
    return _stamp(row.get("observed_at_utc"))


class PowerTelemetryRecorder:
    """Single writer for one explicitly new local JSONL file.

    Use a private, trusted directory and the context manager. No automatic
    directory creation, reopen, resume, rotation, networking or hardware I/O.
    """
    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self._handle = None
        self._source = None
        self._previous = None
        self._rows = 0
        self._bytes = 0
        self._closed = False

    def __enter__(self):
        if self._closed:
            raise ValueError("recorder already closed")
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def close(self):
        self._closed = True
        if self._handle is not None:
            handle, self._handle = self._handle, None
            handle.close()

    def append(self, record: PowerTelemetryRecord) -> Path:
        if self._closed:
            raise ValueError("recorder already closed")
        if not isinstance(record,PowerTelemetryRecord):
            raise ValueError("invalid telemetry record")
        row = record.to_dict()
        stamp = validate_record(row)
        if self._previous is not None and stamp<=self._previous:
            raise ValueError("timestamp not strictly increasing")
        if self._source is not None and row["source"]!=self._source:
            raise ValueError("mixed source descriptors")
        encoded = (_canonical(row)+"\n").encode("utf-8")
        if len(encoded)>MAX_LINE or self._bytes+len(encoded)>MAX_BYTES or self._rows>=MAX_ROWS:
            raise ValueError("telemetry output limit exceeded")
        if self._handle is None:
            fd = os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_BINARY",0),0o600)
            try:
                self._handle = os.fdopen(fd,"wb")
            except BaseException:
                os.close(fd)
                self._closed = True
                raise
        try:
            if self._handle.write(encoded)!=len(encoded):
                raise OSError("incomplete telemetry write")
            self._handle.flush()
            os.fsync(self._handle.fileno())
        except BaseException:
            # Leave any incomplete artifact for diagnosis; never retry the
            # same record or advertise a successful append.
            self.close()
            raise
        self._source = row["source"]
        self._previous = stamp
        self._rows += 1
        self._bytes += len(encoded)
        return self.path
