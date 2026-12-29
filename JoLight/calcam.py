"""Original CalCam UDP discovery alongside the public HTTP/MJPEG transports.

No camera opening or control command is part of discovery; explicit preview and control helpers are separately exported.
"""
from __future__ import annotations
from dataclasses import dataclass
import json
import socket
import time
from .sony_camera import _interfaces, _is_usable_ipv4, _valid_timeout
from .jocam_protocol import _unique_pairs, _invalid_constant

DISCOVERY_PORT = 38741
DISCOVERY_REQUEST = b"JOLIGHT_CALCAM_DISCOVER_V1"

from .calcam_http import CalCamError


@dataclass(frozen=True)
class CalCamDevice:
    host: str
    name: str = "JoLight CalCam"
    model: str = "XIAO-ESP32S3-Sense-OV3660"
    fw: str = "unknown"
    interface_ip: str | None = None

    @property
    def label(self) -> str:
        suffix=f" via {self.interface_ip}" if self.interface_ip else ""
        return f"CalCam {self.name} @ {self.host}{suffix}"


def _parse_discovery_reply(data: bytes, peer: str, interface_ip: str) -> CalCamDevice | None:
    if not _is_usable_ipv4(peer) or not 1<=len(data)<=4096:
        return None
    try:
        doc=json.loads(data.decode("utf-8"),object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if not isinstance(doc,dict) or doc.get("protocol")!="jolight-calcam-v1":
            return None
        if doc.get("ip",peer)!=peer:
            return None
        def name(key,default):
            value=doc.get(key,default)
            if not isinstance(value,str) or not 1<=len(value)<=128 or not value.isprintable():
                raise ValueError("invalid discovery metadata")
            return value
        return CalCamDevice(peer,name("name","JoLight CalCam"),name("model","ESP32-S3-CalCam"),
                            name("fw","unknown"),interface_ip)
    except (ValueError,TypeError,RecursionError):
        return None


def discover_calcams(timeout: float=.8, port: int=DISCOVERY_PORT, *, interface_ips=None) -> list[CalCamDevice]:
    """Original adapter-bound broadcast; no guessed directed broadcast or routes."""
    timeout=_valid_timeout(timeout)
    if type(port) is not int or not 1<=port<=65535:
        raise ValueError("invalid discovery port")
    found={}
    for iface in _interfaces(interface_ips):
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
            sock.settimeout(timeout)
            sock.bind((iface.ipv4,0))
            sock.sendto(DISCOVERY_REQUEST,("255.255.255.255",port))
            deadline=time.monotonic()+timeout
            while (remaining:=deadline-time.monotonic())>0:
                sock.settimeout(remaining)
                try:
                    data,(peer,_)=sock.recvfrom(4097)
                except socket.timeout:
                    break
                device=_parse_discovery_reply(data,peer,iface.ipv4)
                if device is not None:
                    found[(device.interface_ip,device.host)]=device
        except OSError:
            # One failed adapter does not hide candidates on another adapter.
            continue
        finally:
            sock.close()
    return sorted(found.values(),key=lambda x:(x.host,x.interface_ip or ""))


from .calcam_capture import (CalCamStream,open_calcam_camera,calcam_status,
    set_calcam_control,lock_calcam_measurement,unlock_calcam_auto)
