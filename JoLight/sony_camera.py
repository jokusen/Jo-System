"""Original JoLight Sony network discovery; explicit invocation only.

Uses the existing finite Sony client for a separately requested manual API check.
Discovery reports candidates, not authenticated device identities.
"""
from __future__ import annotations
from dataclasses import dataclass
import http.client
import ipaddress
import json
import math
import os
import re
import select
import socket
import subprocess
import time
from urllib.parse import urlparse
import xml.etree.ElementTree as ET
from .sony_liveview import SonyCameraError
from .sony_camera_client import SonyClient

SSDP_ADDR = "239.255.255.250"
SSDP_PORT = 1900
SSDP_ST = "urn:schemas-sony-com:service:ScalarWebAPI:1"
_LOCAL = tuple(ipaddress.IPv4Network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))

@dataclass(frozen=True)
class NetworkInterface:
    name: str
    ipv4: str


@dataclass(frozen=True)
class SonyDiscoveryResult:
    endpoint: str
    interface_ip: str | None = None
    interface_name: str | None = None
    method: str = "ssdp"

    @property
    def summary(self) -> str:
        iface = self.interface_name or "Netzwerkadapter"
        if self.interface_ip:
            return f"{iface} ({self.interface_ip})"
        return iface


def _is_usable_ipv4(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return ip.version == 4 and any(ip in net for net in _LOCAL)


def _parse_windows_ipconfig(text: str) -> list[NetworkInterface]:
    """Parse IPv4 adapter addresses from English or German ``ipconfig`` output."""
    result: list[NetworkInterface] = []
    current = "Windows-Adapter"
    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        lower = stripped.lower()
        if stripped.endswith(":") and "adapter" in lower and not re.search(r"\d+\.\d+\.\d+\.\d+", stripped):
            current = stripped[:-1].strip() or current
            continue
        match = re.search(r"(?:ipv4[^:]*|ipv4-adresse[^:]*)\s*:\s*(\d{1,3}(?:\.\d{1,3}){3})", stripped, re.I)
        if match:
            ip = match.group(1)
            if _is_usable_ipv4(ip):
                result.append(NetworkInterface(current, ip))
    return _dedupe_interfaces(result)


def _dedupe_interfaces(items: list[NetworkInterface]) -> list[NetworkInterface]:
    seen: set[str] = set()
    out: list[NetworkInterface] = []
    for item in items:
        if item.ipv4 in seen or not _is_usable_ipv4(item.ipv4):
            continue
        seen.add(item.ipv4)
        out.append(item)
    return out


def _valid_timeout(timeout: float) -> float:
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0 < timeout <= 10:
        raise ValueError("invalid discovery timeout")
    return float(timeout)


def list_local_ipv4_interfaces() -> list[NetworkInterface]:
    """Local interface inventory, without contacting any external resolver."""
    items: list[NetworkInterface] = []
    try:
        if os.name == "nt":
            proc = subprocess.run(["ipconfig"],capture_output=True,text=True,errors="replace",
                                  timeout=3.0,check=False)
            if proc.returncode==0:
                items.extend(_parse_windows_ipconfig(proc.stdout))
        else:
            proc = subprocess.run(["ip","-j","address","show"],capture_output=True,text=True,
                                  timeout=3.0,check=False)
            if proc.returncode==0:
                for interface in json.loads(proc.stdout):
                    for address in interface.get("addr_info",()):
                        if address.get("family")=="inet":
                            items.append(NetworkInterface(interface.get("ifname","local"),address.get("local","")))
    except (OSError,ValueError,TypeError,AttributeError,subprocess.TimeoutExpired):
        pass
    return _dedupe_interfaces(items)


def _interfaces(interface_ips=None):
    if interface_ips is None:
        return list_local_ipv4_interfaces()
    return _dedupe_interfaces([NetworkInterface("selected",value) for value in interface_ips
                               if isinstance(value,str)])


def _peer_http(url: str, peer: str):
    """Only direct local HTTP to the observed IPv4 sender."""
    if not isinstance(url,str) or len(url)>2048 or any(ord(c)<=32 or ord(c)>126 for c in url) or "\\" in url:
        raise SonyCameraError("invalid discovery URL")
    try:
        parsed=urlparse(url)
        port=parsed.port if parsed.port is not None else 80
    except ValueError as exc:
        raise SonyCameraError("invalid discovery route") from exc
    if (parsed.scheme!="http" or parsed.hostname!=peer or not _is_usable_ipv4(peer)
            or parsed.username is not None or parsed.password is not None or parsed.fragment
            or not 1<=port<=65535 or parsed.netloc.endswith(":")):
        raise SonyCameraError("discovery route must match local sender")
    return port, (parsed.path or "/")+("?" + parsed.query if parsed.query else "")


def _service_endpoint(data: bytes, peer: str) -> str | None:
    if not 0 < len(data) <= 65536 or b"<!doctype" in data.lower() or b"<!entity" in data.lower() or b"\x00" in data:
        return None
    try:
        root=ET.fromstring(data)
        candidates=[]
        for service in root.iter():
            if service.tag.split("}")[-1]!="X_ScalarWebAPI_Service":
                continue
            fields={}
            for child in service:
                key=child.tag.split("}")[-1]
                if key in fields:
                    return None
                fields[key]=(child.text or "").strip()
            if fields.get("X_ScalarWebAPI_ServiceType","").lower()=="camera":
                action=fields.get("X_ScalarWebAPI_ActionList_URL","").rstrip("/")
                if not action.endswith("/camera"):
                    action+="/camera"
                port,path=_peer_http(action,peer)
                if path=="/sony/camera" and action not in candidates:
                    candidates.append(action)
        return candidates[0] if len(candidates)==1 else None
    except (SonyCameraError,ET.ParseError,ValueError,RecursionError):
        return None


def _camera_service_from_definition(location: str, timeout: float=1.5, source_ip: str | None=None,
                                    *, peer: str) -> str | None:
    try:
        port,path=_peer_http(location,peer)
        conn=http.client.HTTPConnection(peer,port,timeout=timeout,
                                        source_address=(source_ip,0) if source_ip else None)
        try:
            conn.request("GET",path,headers={"Connection":"close"})
            response=conn.getresponse()
            deadline=time.monotonic()+timeout
            raw=bytearray()
            if response.status!=200:
                return None
            while len(raw)<=65536 and time.monotonic()<deadline:
                chunk=response.read1(min(4096,65537-len(raw)))
                if not chunk:
                    return _service_endpoint(bytes(raw),peer)
                raw.extend(chunk)
            return None
        finally:
            conn.close()
    except (SonyCameraError,OSError,http.client.HTTPException,ValueError):
        return None


def _ssdp_message() -> bytes:
    return "\r\n".join((
        "M-SEARCH * HTTP/1.1",
        f"HOST: {SSDP_ADDR}:{SSDP_PORT}",
        'MAN: "ssdp:discover"',
        "MX: 1",
        f"ST: {SSDP_ST}",
        "USER-AGENT: JoLightAI",
        "",
        "",
    )).encode("utf-8")


def _location_from_ssdp(data: bytes) -> str | None:
    try:
        lines=data.decode("ascii").splitlines()
    except UnicodeError:
        return None
    if not lines or not re.fullmatch(r"HTTP/1\.[01] 200(?: .*)?",lines[0]):
        return None
    locations=[line.split(":",1)[1].strip() for line in lines[1:]
               if line.lower().startswith("location:")]
    return locations[0] if len(locations)==1 and locations[0] else None


def discover_sony_camera_details(
    timeout: float = 1.2,
    interface_ip: str | None = None,
) -> SonyDiscoveryResult | None:
    """Find a Sony Camera Remote API and remember the adapter used to reach it.

    If ``interface_ip`` is supplied, discovery and later camera traffic can be
    pinned to that local IPv4 address.  Without it JoLight sends SSDP on every
    usable local IPv4 interface, which is what enables simultaneous LAN + Sony
    Wi-Fi operation on Windows.
    """
    timeout = _valid_timeout(timeout)
    interfaces = list_local_ipv4_interfaces()
    if interface_ip:
        selected = [x for x in interfaces if x.ipv4 == interface_ip]
        if not selected and _is_usable_ipv4(interface_ip):
            selected = [NetworkInterface("Manuell gewählter Adapter", interface_ip)]
        interfaces = selected
    if not interfaces:
        return None

    message = _ssdp_message()
    sockets: list[tuple[socket.socket, NetworkInterface]] = []
    try:
        for interface in interfaces:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface.ipv4))
                sock.bind((interface.ipv4, 0))
                sock.setblocking(False)
                sock.sendto(message, (SSDP_ADDR, SSDP_PORT))
                sockets.append((sock, interface))
            except OSError:
                sock.close()

        by_socket = {sock: interface for sock, interface in sockets}
        deadline = time.monotonic() + max(0.25, float(timeout))
        seen_locations: set[tuple[str, str]] = set()
        while sockets and time.monotonic() < deadline:
            wait = max(0.01, min(0.15, deadline - time.monotonic()))
            ready, _, _ = select.select([sock for sock, _ in sockets], [], [], wait)
            for sock in ready:
                interface = by_socket[sock]
                try:
                    data, addr = sock.recvfrom(8192)
                except OSError:
                    continue
                peer = addr[0]
                if not _is_usable_ipv4(peer):
                    continue
                location = _location_from_ssdp(data)
                if not location:
                    continue
                key = (location, interface.ipv4)
                if key in seen_locations:
                    continue
                seen_locations.add(key)
                endpoint = _camera_service_from_definition(location, timeout=min(0.8,max(.05,deadline-time.monotonic())), source_ip=interface.ipv4, peer=peer)
                if endpoint:
                    return SonyDiscoveryResult(endpoint, interface.ipv4, interface.name, "ssdp")
    finally:
        for sock, _interface in sockets:
            try:
                sock.close()
            except Exception:
                pass

    return None


def discover_sony_camera(timeout: float = 1.2, interface_ip: str | None = None) -> str | None:
    """Backward-compatible endpoint-only discovery helper."""
    result = discover_sony_camera_details(timeout=timeout, interface_ip=interface_ip)
    return result.endpoint if result else None


def manual_endpoint_candidates(value: str) -> list[str]:
    value=(value or "").strip()
    if not value:
        return []
    if "://" in value:
        parsed=urlparse(value)
        peer=parsed.hostname or ""
        url=value.rstrip("/")
        if url.endswith("/sony"):
            url+="/camera"
        elif not url.endswith("/sony/camera"):
            url+="/sony/camera"
        _,path=_peer_http(url,peer)
        if path!="/sony/camera":
            raise SonyCameraError("explicit Sony camera endpoint required")
        return [url]
    if not _is_usable_ipv4(value):
        raise SonyCameraError("explicit local IPv4 required")
    return [f"http://{value}:8080/sony/camera",f"http://{value}:10000/sony/camera"]


def resolve_manual_endpoint(value: str, interface_ip: str | None=None) -> str:
    for endpoint in manual_endpoint_candidates(value):
        try:
            SonyClient(endpoint,source_ip=interface_ip,timeout=.6).available_apis()
            return endpoint
        except (SonyCameraError,ValueError):
            continue
    raise SonyCameraError("Sony read-only API check did not confirm an endpoint")

# Original desktop UI import contract. Discovery remains a separate explicit
# operation; starting live view requires a selected endpoint.
from .sony_preview import SonyWifiCapture, open_sony_wifi_camera
