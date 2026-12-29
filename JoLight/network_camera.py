"""Original ONVIF WS-Discovery adapter; uses the public bounded parser.

A discovery reply is only a local candidate. Credentials, RTSP opening, and subsequent SOAP requests require separate explicit calls.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import socket
import time
import uuid
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from .sony_camera import _interfaces, _is_usable_ipv4, _valid_timeout
from .onvif_metadata import OnvifDevice as _ParsedDevice, NetworkCameraError, parse_probe_response, NS

WS_DISCOVERY_ADDR = "239.255.255.250"
WS_DISCOVERY_PORT = 3702


@dataclass(frozen=True)
class OnvifDevice(_ParsedDevice):
    interface_ip: str | None = field(default=None,repr=False)

    @property
    def label(self) -> str:
        suffix=f" via {self.interface_ip}" if self.interface_ip else ""
        return f"ONVIF {self.friendly_name} @ {self.host}{suffix}"


def _probe_message(msg_id: str | None=None) -> bytes:
    msg_id = msg_id or f"uuid:{uuid.uuid4()}"
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="{NS['s']}" xmlns:a="{NS['wsadis']}" xmlns:d="{NS['d']}" xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
  <s:Header>
    <a:MessageID>{msg_id}</a:MessageID>
    <a:To s:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</a:To>
    <a:Action s:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</a:Action>
  </s:Header>
  <s:Body>
    <d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe>
  </s:Body>
</s:Envelope>'''
    return xml.encode("utf-8")


def _parse_probe_response(data: bytes, interface_ip: str | None=None, *, peer: str,
                          expected_message_id: str | None=None) -> list[OnvifDevice]:
    if not _is_usable_ipv4(peer):
        return []
    try:
        # The public parser rejects malformed, oversized and entity-bearing XML.
        devices=parse_probe_response(data)
        root=ET.fromstring(data)
        if expected_message_id is not None:
            headers=root.findall("{"+NS["s"]+"}Header")
            if len(headers)!=1:
                return []
            relation=[(node.text or "").strip() for node in headers[0]
                      if node.tag in ("{"+NS["a"]+"}RelatesTo","{"+NS["wsadis"]+"}RelatesTo")]
            if relation!=[expected_message_id]:
                return []
        rows=[]
        for device in devices:
            # Never follow an advertised host differing from the packet sender.
            # A device may announce several interfaces; keep only the local peer address.
            addresses=tuple(url for url in device.xaddrs if urlsplit(url).hostname==peer)
            if addresses:
                rows.append(OnvifDevice(addresses,device.scopes,device.endpoint_reference,interface_ip))
        return rows
    except (NetworkCameraError,ValueError,TypeError,ET.ParseError,RecursionError):
        return []


def discover_onvif_devices(timeout: float=1.4, interface_ips: list[str] | None=None) -> list[OnvifDevice]:
    """Original multi-adapter WS-Discovery; no wildcard fallback."""
    timeout=_valid_timeout(timeout)
    found={}
    for iface in _interfaces(interface_ips):
        msg_id=f"uuid:{uuid.uuid4()}"
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM,socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_TTL,1)
            sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton(iface.ipv4))
            sock.settimeout(timeout)
            sock.bind((iface.ipv4,0))
            sock.sendto(_probe_message(msg_id),(WS_DISCOVERY_ADDR,WS_DISCOVERY_PORT))
            deadline=time.monotonic()+timeout
            while (remaining:=deadline-time.monotonic())>0:
                sock.settimeout(remaining)
                try:
                    data,addr=sock.recvfrom(65535)
                except socket.timeout:
                    break
                for device in _parse_probe_response(data,iface.ipv4,peer=addr[0],expected_message_id=msg_id):
                    found[(device.interface_ip,tuple(sorted(device.xaddrs)))]=device
        except OSError:
            continue
        finally:
            sock.close()
    return list(found.values())

# Original UI entry points; explicit profile resolution and preview only.
from .network_capture import (OnvifProfile, resolve_onvif_profiles,
    with_rtsp_credentials, normalize_rtsp_url, sanitize_rtsp_url,
    common_rtsp_candidates, NetworkCameraCapture, open_rtsp_camera)
