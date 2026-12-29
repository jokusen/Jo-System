#!/usr/bin/env python3
"""JoHome: bounded inventory of one's own Linux network, without root.

Default: read local kernel address, route and neighbour tables only.
Optional: explicitly selected attached private /24 networks (one ICMP echo
per host), or a short mDNS browse. No port scans, HTTP, Modbus or device
configuration. Non-response is not evidence that a device is offline.
Reports contain private network metadata and must stay local.
"""
import argparse
import concurrent.futures
import datetime as dt
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Generic RFC1918 ranges, not a saved site configuration.
PRIVATE_RANGES = tuple(ipaddress.ip_network(s) for s in
                       ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def validate_subnets(networks):
    if len(networks) > 2:
        raise ValueError("At most two explicitly selected /24 subnets are supported")
    result = []
    for value in networks:
        if not isinstance(value, str):
            raise ValueError("Subnet must be a canonical IPv4 CIDR")
        net = ipaddress.ip_network(value, strict=True)
        if (net.version != 4 or net.prefixlen != 24 or str(net) != value
                or not any(net.subnet_of(private) for private in PRIVATE_RANGES)
                or net in result):
            raise ValueError("Use distinct canonical RFC1918 /24 subnets")
        result.append(net)
    return result


def command(argv, seconds=5):
    """Kommando mit hartem Timeout; keine Shell und keine Seiteneffekte."""
    if not shutil.which(argv[0]):
        return {"error": "Programm nicht installiert: " + argv[0]}
    try:
        p = subprocess.run(argv, capture_output=True, text=True,
                           timeout=seconds, check=False)
        return {"returncode": p.returncode,
                "truncated": len(p.stdout) > 200000,
                "stdout": p.stdout[:200000],
                "stderr": p.stderr[:2000]}
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        return {"error": type(exc).__name__ + ": " + str(exc)[:300]}


def ip_json(args):
    r = command(["ip", "-j", *args])
    if r.get("returncode") == 0 and not r.get("truncated"):
        try:
            rows = json.loads(r["stdout"])
            if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
                return rows, None
        except ValueError:
            pass
    return [], r.get("error") or r.get("stderr") or "Invalid or incomplete ip JSON"


def attached_allowed_subnets(addresses, requested):
    """Match only explicitly requested subnets on unique active local interfaces."""
    allowed = validate_subnets(requested)
    candidates = {str(net): set() for net in allowed}
    for iface in addresses:
        name = iface.get("ifname")
        if (iface.get("operstate") not in ("UP", "UNKNOWN")
                or not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", name)
                or name.startswith("-")):
            continue
        infos = iface.get("addr_info")
        if not isinstance(infos, list):
            continue
        for info in infos:
            if not isinstance(info, dict) or info.get("family") != "inet":
                continue
            try:
                ip = ipaddress.IPv4Address(info["local"])
                plen = info["prefixlen"]
            except (ValueError, KeyError, TypeError):
                continue
            for net in allowed:
                if ip in net and type(plen) is int and plen == net.prefixlen:
                    candidates[str(net)].add(name)
    return {net: next(iter(names)) for net, names in sorted(candidates.items())
            if len(names) == 1}


def ping_one(ip, iface):
    # Exactly one ICMP echo, bound to the selected local interface.
    try:
        p = subprocess.run(["ping", "-n", "-c", "1", "-W", "1", "-I", iface, ip],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=2, check=False)
        return ip, (True if p.returncode == 0 else False if p.returncode == 1 else None)
    except (OSError, subprocess.TimeoutExpired):
        return ip, None


def scan_known_subnets(networks):
    validate_subnets(list(networks))
    if not shutil.which("ping"):
        return [], "ping is not installed"
    targets = [(str(ip), iface) for n, iface in networks.items()
               for ip in ipaddress.ip_network(n).hosts()]
    # At most 16 concurrent echoes, no retries or broadcast.
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda target: ping_one(*target), targets))
    found = [ip for ip, ok in results if ok is True]
    errors = sum(ok is None for _, ok in results)
    return sorted(found, key=ipaddress.ip_address), (
        f"{errors} ICMP attempts failed to execute or timed out" if errors else None)


def mdns_browse():
    # Explicit local mDNS browse may send discovery queries; no port probing.
    if not shutil.which("avahi-browse"):
        return {"info": "avahi-browse nicht installiert"}
    r = command(["avahi-browse", "-a", "-t", "-p"], seconds=8)
    if r.get("returncode") == 0:
        lines = r["stdout"].splitlines()
        result = {"lines": lines[:500]}
        if r.get("truncated") or len(lines) > 500:
            result["info"] = "mDNS browse output truncated"
        return result
    return {"info": r.get("error") or r.get("stderr") or "mDNS nicht verfügbar"}


def collect_inventory(requested, browse_mdns):
    validate_subnets(requested)
    addresses, e_addr = ip_json(["address", "show"])
    routes, e_routes = ip_json(["route", "show"])
    neighbours_before, e_before = ip_json(["neigh", "show"])
    networks = attached_allowed_subnets(addresses, requested)
    discovered = []
    error_scan = None
    scan_attempted = False
    scan_complete = False
    if requested:
        if e_addr or set(networks) != set(requested):
            error_scan = "Requested subnets are not all uniquely attached; no ICMP probes performed"
        else:
            scan_attempted = True
            discovered, error_scan = scan_known_subnets(networks)
            scan_complete = error_scan is None
    neighbours_after, e_after = ip_json(["neigh", "show"])
    now = dt.datetime.now().astimezone()
    mdns = mdns_browse() if browse_mdns else {"status": "not_requested"}
    return {
        "schema": "johome-network-readonly-v1",
        "timestamp": now.isoformat(timespec="seconds"),
        "hostname": os.uname().nodename,
        "mode": "bounded_icmp" if scan_attempted else (
            "mdns_browse" if browse_mdns else "passive_only"),
        "requested_subnets": list(requested),
        "scope": sorted(networks),
        "safety": {
            "root_required": False, "no_portscan": True,
            "no_http_or_modbus": True, "no_configuration_changes": True,
            "icmp_at_most_one_per_host": True,
            "icmp_scan_attempted": scan_attempted,
            "icmp_scan_complete": scan_complete,
            "mdns_requested": browse_mdns,
            "nonresponse_means_offline": False
        },
        "interfaces": addresses, "routes": routes,
        "neighbors_before": neighbours_before, "neighbors_after": neighbours_after,
        "mdns": mdns, "icmp_responses": discovered,
        "errors": {k: v for k, v in {
            "addresses": e_addr, "routes": e_routes, "neighbors_before": e_before,
            "neighbors_after": e_after, "scan": error_scan,
            "mdns": mdns.get("info") if browse_mdns else None}.items() if v},
    }


def write_report(dest, report):
    # Preserve the original exclusive private report; no directory creation.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(dest, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scan-subnet", action="append", default=[],
                        help="Explicit RFC1918 /24 in your own network; optional, at most two")
    parser.add_argument("--mdns", action="store_true",
                        help="Explicitly request a short local mDNS browse")
    parser.add_argument("--out", type=Path, required=True,
                        help="New private local JSON file (existing parent directory)")
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        print("Start as a regular user, not root.", file=sys.stderr)
        return 2
    try:
        validate_subnets(args.scan_subnet)
        # Fail before collecting if an existing path (including a broken symlink)
        # would prevent storage. Exclusive creation provides the final race check.
        if os.path.lexists(args.out) or not args.out.parent.is_dir():
            raise ValueError("Report path must be new, in an existing directory")
        report = collect_inventory(args.scan_subnet, args.mdns)
        write_report(args.out, report)
    except (OSError, ValueError):
        print("Invalid scope or report destination; no report saved.", file=sys.stderr)
        return 2
    print("Private local inventory saved. A missing ICMP reply does not prove offline.")
    if report["errors"]:
        print("One or more requested observations are incomplete; see private report.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
