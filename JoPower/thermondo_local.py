"""Existing ThermondoSmartLocalSource: explicitly configured local GET reader.

The v2 point field mapping remains in thermondo_snapshot. No discovery,
control, shared cloud account, device settings, or automatic retries.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
import os
import re
import sys
import time

from .shelly_local import _address
from .telemetry_record import PowerSourceDescriptor, PowerDomain
from .telemetry_summary import _unique_pairs, _invalid_constant
from .thermondo_snapshot import point_record

_MAX_RESPONSE = 256 * 1024
# Conservative reader freshness policy, not a provider timing specification.
_MAX_POINT_AGE_S = 120
_KEY_ENV = "JOPOWER_THERMONDO_API_KEY"


def _validate_key(value):
    if value is not None and (type(value) is not str
            or not 1 <= len(value) <= 4096
            or any(not 33 <= ord(c) <= 126 for c in value)):
        raise ValueError("invalid explicit HEMS API key")
    return value


def validate_source(source):
    if (not isinstance(source, PowerSourceDescriptor)
            or not source.read_only or source.backend != "thermondo_local"
            or source.domain != PowerDomain.HEMS or source.channel_id != "site"):
        raise ValueError("read-only site-level HEMS source required")


class ThermondoSmartLocalSource:
    """Read-only client for the existing Thermondo smart local v2 API.

    Construction is side-effect free. The local HTTP address is explicitly
    trusted by the caller; neither server identity nor sample time is verified.
    A supplied API key is transmitted only to that address via X-API-Key.
    """

    def __init__(self, base_url: str, *, source: PowerSourceDescriptor,
                 api_key: str | None = None, timeout_s: float = 3.0):
        validate_source(source)
        if type(base_url) is not str or not re.fullmatch(
                r"http://[0-9.]+(?::[0-9]{1,5})?/?", base_url):
            raise ValueError("explicit local HTTP origin required")
        self._host, self._port = _address(base_url.removeprefix("http://").rstrip("/"))
        if type(timeout_s) not in (int,float) or not 0 < timeout_s <= 10:
            raise ValueError("invalid socket timeout")
        self._source = source
        self._api_key = _validate_key(api_key)
        self._timeout_s = timeout_s

    @property
    def source(self):
        return self._source

    def _get(self, path: str):
        if path not in ("/v2/point", "/v2/devices"):
            raise ValueError("unsupported HEMS read path")
        headers={"Accept":"application/json","Connection":"close"}
        if self._api_key is not None:
            headers["X-API-Key"]=self._api_key
        # Direct literal local connection. No proxy, redirects, DNS fallback,
        # ambient credential discovery or exception text from the server.
        conn=HTTPConnection(self._host,self._port,timeout=self._timeout_s)
        try:
            conn.request("GET",path,headers=headers)
            with conn.getresponse() as response:
                if response.status != 200:
                    raise OSError("HEMS response unsuccessful")
                if response.length is not None and response.length > _MAX_RESPONSE:
                    raise ValueError("HEMS response too large")
                raw=response.read(_MAX_RESPONSE+1)
                if response.length not in (0,None):
                    raise OSError("incomplete HEMS response")
        except HTTPException as exc:
            raise OSError("HEMS connection failed") from exc
        finally:
            conn.close()
        if len(raw)>_MAX_RESPONSE:
            raise ValueError("HEMS response too large")
        try:
            value=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        except (UnicodeError, RecursionError) as exc:
            raise ValueError("invalid HEMS response") from exc
        return value

    def read_devices(self):
        """Return the private device inventory, with no identity attestation."""
        result=self._get("/v2/devices")
        if not isinstance(result,(dict,list)) or isinstance(result,dict) and "error" in result:
            raise ValueError("invalid HEMS devices response")
        return result

    def read(self):
        payload=self._get("/v2/point")
        record=point_record(self.source,payload,
                            observed_at_utc=datetime.now(timezone.utc).isoformat(),
                            monotonic_s=time.monotonic())
        stale=record.extra["reported_age_seconds"]>_MAX_POINT_AGE_S
        return replace(record,
                       quality="stale_provider_timestamp" if stale else record.quality,
                       extra={**record.extra,"capture_only":False,
                              "device_authenticated":False,
                              "provider_freshness_limit_s":_MAX_POINT_AGE_S})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url",required=True)
    parser.add_argument("--source-id",required=True)
    parser.add_argument("--device-id",required=True)
    parser.add_argument("--timeout-s",type=float,default=3)
    parser.add_argument("--api-key-env",action="store_true",
                        help=f"Read explicitly supplied {_KEY_ENV} for this one origin")
    parser.add_argument("--devices",action="store_true",help="Private inventory instead of point")
    args=parser.parse_args()
    try:
        key=os.environ.get(_KEY_ENV) if args.api_key_env else None
        if args.api_key_env and not key:
            raise ValueError("explicit API key missing")
        source=PowerSourceDescriptor(args.source_id,PowerDomain.HEMS,"thermondo_local",
                                     args.device_id,"site")
        client=ThermondoSmartLocalSource(args.base_url,source=source,api_key=key,
                                        timeout_s=args.timeout_s)
        value=client.read_devices() if args.devices else client.read().to_dict()
        print(json.dumps(value,ensure_ascii=False,allow_nan=False))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        print("Local HEMS read failed; check trusted origin, API key and response.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
