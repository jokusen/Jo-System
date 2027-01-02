"""One read-only local Shelly Gen2+ meter capture using existing JoPower records.

Adapted from HttpShellyRpcTransport, ShellySwitchMeterSource and ShellyEMSource.
No discovery, control, cloud, credentials, timers or automatic retries.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address, IPv4Network
import json
import re
import time

from .shelly_snapshot import switch_record, em_record
from .telemetry_record import PowerSourceDescriptor
from .telemetry_summary import _unique_pairs, _invalid_constant

_LOCAL = tuple(IPv4Network(net) for net in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
_MAX_RESPONSE = 65536
_DEVICE_READS = {"Shelly.GetDeviceInfo", "Shelly.ListMethods", "Shelly.GetStatus", "Cloud.GetConfig", "Schedule.List"}
_METHODS = _DEVICE_READS | {"Switch.GetStatus", "Switch.GetConfig", "EM.GetStatus", "EMData.GetStatus"}


def _address(address):
    if not isinstance(address,str) or not re.fullmatch(r"[0-9.]+(?::[0-9]{1,5})?",address):
        raise ValueError("explicit local IPv4 address required")
    host, sep, port = address.partition(":")
    host = IPv4Address(host)
    port = int(port) if sep else 80
    if not any(host in network for network in _LOCAL) or not 1 <= port <= 65535:
        raise ValueError("local address or port not allowed")
    return str(host),port


class _ReadOnlyTransport:
    def __init__(self,address,timeout_s):
        self.host,self.port = _address(address)
        if type(timeout_s) not in (int,float) or not 0 < timeout_s <= 10:
            raise ValueError("invalid socket timeout")
        self.timeout_s = timeout_s

    def call(self,method,component=None):
        if method not in _METHODS:
            raise ValueError("RPC method not allowed")
        if method in _DEVICE_READS:
            if component is not None:
                raise ValueError("unexpected component")
            path = "/rpc/" + method
        else:
            if type(component) is not int or not 0 <= component <= 255:
                raise ValueError("invalid component")
            path = f"/rpc/{method}?id={component}"
        # Direct literal IPv4 connection, no proxy, DNS resolution of arbitrary
        # names, redirect following, or ambient credentials.
        conn = HTTPConnection(self.host,self.port,timeout=self.timeout_s)
        try:
            conn.request("GET",path,headers={"Accept":"application/json","Connection":"close"})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise OSError("Shelly RPC unsuccessful")
                if response.length is not None and response.length > _MAX_RESPONSE:
                    raise ValueError("Shelly response too large")
                raw = response.read(_MAX_RESPONSE+1)
                if response.length not in (0,None):
                    raise OSError("incomplete Shelly response")
        except HTTPException as exc:
            raise OSError("Shelly RPC transport failed") from exc
        finally:
            conn.close()
        if len(raw) > _MAX_RESPONSE:
            raise ValueError("Shelly response too large")
        try:
            result = json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        except (UnicodeError, RecursionError) as exc:
            raise ValueError("invalid RPC response") from exc
        if not isinstance(result,dict) or "error" in result:
            raise ValueError("invalid RPC response")
        return result


def _identity(transport,source):
    info = transport.call("Shelly.GetDeviceInfo")
    if info.get("id") != source.device_id or type(info.get("gen")) is not int or info["gen"] < 2:
        raise ValueError("Shelly device identity or generation mismatch")


def _now():
    return datetime.now(timezone.utc).isoformat()


def read_meter(address,source,*,timeout_s=2.0):
    """Return one normalized record; raises on transport/identity failure.

    The expected device ID is the configured Shelly.GetDeviceInfo id, not an
    IP address or friendly display name. Identity is checked before and after
    the capture; plain HTTP is not cryptographic device authentication.
    Socket timeout applies to individual blocking operations.
    """
    if not isinstance(source,PowerSourceDescriptor) or not source.read_only:
        raise ValueError("read-only source required")
    prefix = {"shelly_switch":"switch","shelly_em":"em"}.get(source.backend)
    match = re.fullmatch(r"(switch|em):(0|[1-9][0-9]{0,2})",source.channel_id)
    if prefix is None or match is None or match[1] != prefix or int(match[2])>255:
        raise ValueError("invalid source component")
    component = int(match[2])
    transport = _ReadOnlyTransport(address,timeout_s)
    _identity(transport,source)
    if prefix == "switch":
        status = transport.call("Switch.GetStatus",component)
        timing = {"observed_at_utc":_now(),"monotonic_s":time.monotonic()}
        record = switch_record(source,status,**timing)
    else:
        status = transport.call("EM.GetStatus",component)
        timing = {"observed_at_utc":_now(),"monotonic_s":time.monotonic()}
        energy = transport.call("EMData.GetStatus",component)
        record = em_record(source,status,energy,energy_observed_at_utc=_now(),**timing)
    _identity(transport,source)
    return replace(record,extra={**record.extra,"capture_only":False,
                                 "device_id_reported_match":True,
                                 "device_authenticated":False})


def main():
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address",required=True)
    parser.add_argument("--device-id",required=True)
    parser.add_argument("--source-id",required=True)
    parser.add_argument("--domain",required=True)
    parser.add_argument("--backend",choices=("shelly_switch","shelly_em"),required=True)
    parser.add_argument("--channel",required=True)
    args = parser.parse_args()
    try:
        source = PowerSourceDescriptor(args.source_id,args.domain,args.backend,
                                       args.device_id,args.channel,True)
        print(json.dumps(read_meter(args.address,source).to_dict(),allow_nan=False))
    except (OSError,ValueError,TypeError,OverflowError):
        print("Local Shelly read failed: check device, source, permissions and response.",file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
