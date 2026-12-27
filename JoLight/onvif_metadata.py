"""Offline parser of explicitly supplied, private ONVIF SOAP XML responses.

Extracts the discovery, Media capability, profile and RTSP URI parsing from
JoLight's existing network camera adapter. No requests, discovery packets,
authentication, DNS, camera commands or connection to extracted addresses.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import stat
import sys
from urllib.parse import urlsplit, unquote
import xml.etree.ElementTree as ET

NS={"s":"http://www.w3.org/2003/05/soap-envelope",
    "a":"http://www.w3.org/2005/08/addressing",
    "wsadis":"http://schemas.xmlsoap.org/ws/2004/08/addressing",
    "d":"http://schemas.xmlsoap.org/ws/2005/04/discovery",
    "tds":"http://www.onvif.org/ver10/device/wsdl",
    "trt":"http://www.onvif.org/ver10/media/wsdl",
    "tt":"http://www.onvif.org/ver10/schema"}
MAX_BYTES=256*1024
MAX_RECORDS=256


class NetworkCameraError(RuntimeError):
    pass


@dataclass(frozen=True)
class OnvifDevice:
    xaddrs: tuple[str,...] = field(repr=False)
    scopes: tuple[str,...] = field(default=(),repr=False)
    endpoint_reference: str | None = field(default=None,repr=False)

    @property
    def device_service(self) -> str:
        if not self.xaddrs:
            raise NetworkCameraError("ONVIF-Gerät hat keine XAddr")
        return self.xaddrs[0]

    @property
    def host(self) -> str:
        return urlsplit(self.device_service).hostname or "unbekannt"

    @property
    def friendly_name(self) -> str:
        for key in ("name/","hardware/"):
            for scope in self.scopes:
                prefix="onvif://www.onvif.org/"+key
                if scope.lower().startswith(prefix):
                    name=unquote(scope[len(prefix):]).replace("_"," ")
                    if name:
                        return name
        return "ONVIF-Kamera"


@dataclass(frozen=True)
class MediaProfile:
    token: str = field(repr=False)
    name: str = field(repr=False)


def _tag(key: str) -> str:
    prefix,name=key.split(":",1)
    return "{"+NS[prefix]+"}"+name


def _find(parent: ET.Element, key: str, *, required: bool = True) -> ET.Element | None:
    nodes=parent.findall(_tag(key))
    if len(nodes)>1 or (required and not nodes):
        raise NetworkCameraError("Fehlendes oder mehrdeutiges ONVIF-Feld")
    return nodes[0] if nodes else None


def _text(node: ET.Element | None, limit: int = 4096, *, allow_empty: bool = False) -> str | None:
    if node is None:
        return None
    if len(node):
        raise NetworkCameraError("Ungültiges ONVIF-Textfeld")
    value=(node.text or "").strip()
    if (not value and not allow_empty) or len(value)>limit or any(ord(c)<32 and c not in "\t\r\n" for c in value):
        raise NetworkCameraError("Ungültiges ONVIF-Textfeld")
    return value


def _body(data: bytes, response: str) -> ET.Element:
    if not isinstance(data,bytes) or not 1<=len(data)<=MAX_BYTES:
        raise NetworkCameraError("Ungültige ONVIF-XML-Größe")
    try:
        text=data.decode("utf-8-sig")
        if "\x00" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)",text,re.I):
            raise ValueError("DTD not allowed")
        root=ET.fromstring(text)
    except (ValueError,ET.ParseError,RecursionError) as exc:
        raise NetworkCameraError("Ungültiges ONVIF-XML") from exc
    if root.tag!=_tag("s:Envelope"):
        raise NetworkCameraError("Keine unterstützte SOAP-Hülle")
    body=_find(root,"s:Body")
    if len(body)!=1 or body[0].tag!=_tag(response):
        raise NetworkCameraError("Unerwartete ONVIF-Antwort oder SOAP-Fehler")
    return body[0]


def _url(value: str, schemes: set[str]) -> str:
    try:
        if len(value)>2048 or any(ord(c)<33 or ord(c)>126 for c in value) or "\\" in value:
            raise ValueError("invalid URL")
        parsed=urlsplit(value)
        if (parsed.scheme.lower() not in schemes or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.fragment or parsed.port==0 or parsed.netloc.endswith(":")):
            raise ValueError("invalid URL")
        # Accessing port also rejects malformed or out-of-range values.
        _=parsed.port
    except ValueError as exc:
        raise NetworkCameraError("Ungültige oder nicht unterstützte ONVIF-Adresse") from exc
    return value


def parse_probe_response(data: bytes) -> list[OnvifDevice]:
    root=_body(data,"d:ProbeMatches")
    matches=root.findall(_tag("d:ProbeMatch"))
    if len(matches)>MAX_RECORDS or len(matches)!=len(root):
        raise NetworkCameraError("Ungültige Discovery-Sammlung")
    devices=[]
    for match in matches:
        raw=_text(_find(match,"d:XAddrs"))
        addresses=tuple(_url(x,{"http","https"}) for x in raw.split())
        if len(addresses)>32 or len(set(addresses))!=len(addresses):
            raise NetworkCameraError("Mehrdeutige Discovery-Adressen")
        scopes=tuple((_text(_find(match,"d:Scopes",required=False),allow_empty=True) or "").split())
        # WS-Discovery 2005/04 uses WS-Addressing 2004/08. Retain the
        # original adapter's 2005/08 compatibility, without mixing them.
        refs=[(prefix,ref) for prefix in ("wsadis","a")
              if (ref:=_find(match,prefix+":EndpointReference",required=False)) is not None]
        if len(refs)>1:
            raise NetworkCameraError("Mehrdeutige EndpointReference")
        endpoint=None
        if refs:
            prefix,ref=refs[0]
            other="a" if prefix=="wsadis" else "wsadis"
            if ref.findall(_tag(other+":Address")):
                raise NetworkCameraError("Mehrdeutige EndpointReference")
            endpoint=_text(_find(ref,prefix+":Address"),512)
        devices.append(OnvifDevice(addresses,scopes,endpoint))
    return devices


def parse_media_endpoint(data: bytes) -> str | None:
    """Only explicit Media XAddr; never guess or use another capability."""
    root=_body(data,"tds:GetCapabilitiesResponse")
    capabilities=_find(root,"tds:Capabilities")
    media=_find(capabilities,"tt:Media",required=False)
    if media is None:
        return None
    addr=_text(_find(media,"tt:XAddr"))
    return _url(addr,{"http","https"})


def parse_media_profiles(data: bytes) -> list[MediaProfile]:
    root=_body(data,"trt:GetProfilesResponse")
    nodes=root.findall(_tag("trt:Profiles"))
    if len(nodes)>MAX_RECORDS or len(nodes)!=len(root):
        raise NetworkCameraError("Ungültige Media-Profil-Sammlung")
    profiles=[]
    tokens=set()
    for node in nodes:
        token=node.attrib.get("token","")
        if not token or len(token)>256 or token!=token.strip() or token in tokens:
            raise NetworkCameraError("Fehlender oder mehrfacher Profil-Token")
        tokens.add(token)
        name=_text(_find(node,"tt:Name",required=False),512,allow_empty=True) or token
        profiles.append(MediaProfile(token,name))
    return profiles


def parse_stream_uri(data: bytes) -> str:
    root=_body(data,"trt:GetStreamUriResponse")
    media=_find(root,"trt:MediaUri")
    return _url(_text(_find(media,"tt:Uri")),{"rtsp"})


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind",choices=("discovery","capabilities","profiles","stream"))
    parser.add_argument("capture",type=Path)
    args=parser.parse_args(argv)
    try:
        if not stat.S_ISREG(args.capture.lstat().st_mode):
            raise NetworkCameraError("Keine reguläre XML-Datei")
        with args.capture.open("rb") as stream:
            raw=stream.read(MAX_BYTES+1)
        if args.kind=="discovery":
            records=len(parse_probe_response(raw))
        elif args.kind=="capabilities":
            records=int(parse_media_endpoint(raw) is not None)
        elif args.kind=="profiles":
            records=len(parse_media_profiles(raw))
        else:
            parse_stream_uri(raw)
            records=1
        print(json.dumps({"kind":args.kind,"records":records,"network_checked":False,
                          "device_identity_verified":False,"stream_decoded":False}))
        return 0 if records else 2
    except (OSError,ValueError,NetworkCameraError):
        print("Gespeicherte ONVIF-Antwort ungültig.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
