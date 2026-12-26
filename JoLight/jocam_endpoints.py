"""JoCam stable device-ID to endpoint registry, independent of camera access.

Only explicitly supplied local copies are read or edited. No DNS, network,
device discovery, credential storage, Wi-Fi provisioning or camera commands.
Use a trusted private directory with one writer.
"""
from __future__ import annotations

from dataclasses import dataclass
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from types import MappingProxyType
from typing import Mapping
from urllib.parse import urlsplit, urlunsplit

_SCHEMA = "jocam-endpoints-v1"
MAX_BYTES = 262144
MAX_DEVICES = 256


@dataclass(frozen=True, slots=True)
class EndpointRegistrySnapshot:
    endpoints: Mapping[str, str]
    errors: Mapping[str, str]
    present: bool = True


def _frozen(values: dict[str, str]) -> Mapping[str, str]:
    return MappingProxyType(dict(values))


def _device_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value):
        raise ValueError("invalid device ID")
    if value == "__registry__":
        raise ValueError("reserved device ID")
    return value


def _normalize_url(value: object) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 1024:
        raise ValueError("network_url is required")
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in value) or any(ch in value for ch in "?#\\%"):
        raise ValueError("ambiguous URL syntax")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        host = parsed.hostname
    except ValueError as exc:
        raise ValueError("invalid network_url") from exc
    scheme = parsed.scheme.casefold()
    if scheme not in {"http", "https"} or not host:
        raise ValueError("network_url must use http/https with a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("network_url must not contain credentials")
    if port == 0 or parsed.netloc.endswith(":"):
        raise ValueError("invalid port")
    host = host.casefold()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(re.fullmatch(
                r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")):
            raise ValueError("invalid host")
        # Reject ambiguous dotted decimal and numeric host encodings.
        if all(re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", label) for label in host.split(".")):
            raise ValueError("ambiguous numeric host")
        host_for_url = host
    else:
        host_for_url = f"[{address.compressed}]" if address.version == 6 else address.compressed
    default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    netloc = host_for_url if port is None or default_port else f"{host_for_url}:{port}"
    path = parsed.path.rstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9._~/-]*", path) or "//" in parsed.path or any(
            part in (".","..") for part in path.split("/")):
        raise ValueError("ambiguous URL path")
    return urlunsplit((scheme, netloc, path, "", ""))


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _identity(path: Path):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError("registry must be a regular unlinked file")
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


class EndpointRegistry:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> EndpointRegistrySnapshot:
        try:
            before = _identity(self.path)
            if before is None:
                return EndpointRegistrySnapshot(_frozen({}),_frozen({}),False)
            with self.path.open("rb") as stream:
                data = stream.read(MAX_BYTES+1)
            if len(data) > MAX_BYTES or _identity(self.path) != before:
                raise ValueError("registry changed or exceeded size limit")
            doc = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_pairs)
        except (OSError,ValueError,RecursionError):
            return EndpointRegistrySnapshot(_frozen({}),_frozen({"__registry__":"registry is unreadable or invalid"}))
        if not isinstance(doc,dict) or set(doc) != {"schema","endpoints"} or doc["schema"] != _SCHEMA:
            return EndpointRegistrySnapshot(_frozen({}),_frozen({"__registry__":"unsupported registry schema"}))
        raw_endpoints = doc["endpoints"]
        if not isinstance(raw_endpoints,dict) or len(raw_endpoints)>MAX_DEVICES:
            return EndpointRegistrySnapshot(_frozen({}),_frozen({"__registry__":"invalid endpoint collection"}))
        endpoints: dict[str,str] = {}
        errors: dict[str,str] = {}
        for raw_device_id,raw_entry in sorted(raw_endpoints.items()):
            try:
                device_id = _device_id(raw_device_id)
            except ValueError:
                errors["__registry__"] = "invalid device ID"
                continue
            if not isinstance(raw_entry,dict) or set(raw_entry) != {"network_url"}:
                errors[device_id] = "unknown or missing endpoint fields"
                continue
            try:
                endpoints[device_id] = _normalize_url(raw_entry["network_url"])
            except ValueError as exc:
                errors[device_id] = str(exc)
        return EndpointRegistrySnapshot(_frozen(endpoints),_frozen(errors))

    def set_endpoint(self, device_id: str, network_url: str | None) -> None:
        device_id = _device_id(device_id)
        normalized = None if network_url is None else _normalize_url(network_url)
        before = _identity(self.path)
        current = self.load()
        if current.errors or _identity(self.path) != before:
            raise ValueError("existing endpoint registry contains invalid entries or changed")
        endpoints = dict(current.endpoints)
        if normalized is None:
            endpoints.pop(device_id,None)
        else:
            endpoints[device_id] = normalized
        if len(endpoints)>MAX_DEVICES:
            raise ValueError("too many endpoints")
        doc = {"schema":_SCHEMA,"endpoints":{
            key:{"network_url":endpoints[key]} for key in sorted(endpoints)}}
        payload = (json.dumps(doc,ensure_ascii=False,indent=2,sort_keys=True)+"\n").encode("utf-8")
        if len(payload)>MAX_BYTES:
            raise ValueError("registry exceeds size limit")
        # Explicit single-writer private directory. Exclusive random temp
        # avoids clobbering unrelated or crash-left .tmp files.
        fd,name = tempfile.mkstemp(prefix=".jocam-endpoints-",dir=self.path.parent)
        temp=Path(name)
        try:
            with os.fdopen(fd,"wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if _identity(self.path) != before:
                raise ValueError("registry changed during update")
            os.replace(temp,self.path)
        finally:
            temp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry",type=Path)
    args=parser.parse_args(argv)
    snapshot=EndpointRegistry(args.registry).load()
    print(json.dumps({"present":snapshot.present,"valid_entries":len(snapshot.endpoints),
                      "error_entries":len(snapshot.errors),"network_checked":False}))
    return 2 if snapshot.errors or not snapshot.present else 0


if __name__=="__main__":
    raise SystemExit(main())
