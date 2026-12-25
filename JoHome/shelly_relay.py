"""One read-only capture of existing Shelly BLE CloudRelay advertisements.

Based on JoHome's local BLE reader. No registration, discovery scan, relay
configuration, cloud call, device action, cache, service or persistent data.
"""
from __future__ import annotations

import argparse
import http.client
import json
from pathlib import Path
import stat
import time

# Reuse the local IPv4 validation of the published Shelly meter reader.
from JoPower.shelly_local import _address
from .shelly_inventory import inventory_snapshot, _valid_relay_page, _unique_pairs

MAX_RESPONSE = 64000


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def _gateway_read(endpoint):
    host,port = endpoint
    # Fixed local GET; no proxy, redirects, ambient credentials or other RPC.
    conn = http.client.HTTPConnection(host,port,timeout=2)
    try:
        conn.request("GET","/rpc/BLE.CloudRelay.ListInfos",
                     headers={"Accept":"application/json","Connection":"close"})
        with conn.getresponse() as response:
            if response.status != 200:
                raise OSError("relay HTTP status")
            if response.length is not None and response.length > MAX_RESPONSE:
                raise ValueError("oversize")
            raw = response.read(MAX_RESPONSE+1)
            if response.length not in (0,None):
                raise OSError("incomplete response")
    except http.client.HTTPException as exc:
        raise OSError("relay HTTP unavailable") from exc
    finally:
        conn.close()
    if len(raw)>MAX_RESPONSE:
        raise ValueError("oversize")
    try:
        data = json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_pairs,
                          parse_constant=_invalid_constant)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("invalid response") from exc
    if not isinstance(data,dict):
        raise ValueError("response type")
    return data


def _validate_config(config):
    if (not isinstance(config,dict) or set(config)!={"version","gateways","sensors"}
            or type(config["version"]) is not int or config["version"] != 1
            or not isinstance(config["gateways"],list)
            or not 1<=len(config["gateways"])<=5):
        raise ValueError("config schema")
    endpoints = [_address(value) for value in config["gateways"]]
    if len(set(endpoints)) != len(endpoints):
        raise ValueError("duplicate gateway")
    # Validate the existing sensor-slot schema before any network call.
    inventory_snapshot([None],config["sensors"],now=0)
    return endpoints


def capture(config):
    """Capture each configured gateway once and return the shared inventory.

    Partial or malformed pages are not treated as empty valid responses.
    At most five explicitly selected gateways; no automatic retry. Observation
    timestamps use the caller host clock; LAN data/clock/identity are untrusted.
    """
    endpoints = _validate_config(config)
    start = int(time.time())
    pages, results = [], []
    for endpoint in endpoints:
        try:
            data = _gateway_read(endpoint)
        except OSError:
            data, result = None,"transport_unavailable"
        except (ValueError,TypeError):
            data, result = None,"invalid_response"
        else:
            result = "valid" if _valid_relay_page(data,int(time.time())) else "invalid_page"
            if result != "valid":
                data = None
        pages.append(data)
        results.append(result)
    now = int(time.time())
    # A backwards host-clock step invalidates this multi-gateway capture.
    for index,data in enumerate(pages):
        if results[index]=="valid" and (now < start or not _valid_relay_page(data,now)):
            pages[index],results[index] = None,"invalid_page"
    report = inventory_snapshot(pages,config["sensors"],now=now)
    if 0 < report["gateways_valid"] < len(endpoints):
        report["state"] = "partial"
    report.update({"source":"shelly_local_ble_relay",
                   "gateway_results":results,
                   "capture_started_at":start,
                   "gateway_receipt_time_basis":"approximate_untrusted_lan",
                   "control_enabled":False})
    return report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config",type=Path)
    args=parser.parse_args(argv)
    try:
        if args.config.is_symlink() or not stat.S_ISREG(args.config.stat().st_mode):
            raise ValueError("config type")
        with args.config.open("rb") as stream:
            raw=stream.read(4097)
        if len(raw)>4096:
            raise ValueError("config size")
        config=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_pairs,
                          parse_constant=_invalid_constant)
        result=capture(config)
    except (OSError,ValueError,TypeError,RecursionError):
        print(json.dumps({"state":"input_unavailable","devices":[],"control_enabled":False}))
        return 2
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    return 0 if result["gateways_valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
