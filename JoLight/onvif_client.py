"""Existing ONVIF Media resolver with explicit local read-only SOAP operations.

No discovery, arbitrary SOAP, stream opening, saved credentials or configuration.
Passwords are only used in standard WS-Security UsernameToken digests.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from ipaddress import IPv4Address, IPv4Network
import math
import os
import ssl
import time
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from .jocam_endpoints import _normalize_url
from .onvif_metadata import (
    MAX_BYTES, NS, NetworkCameraError, parse_media_endpoint,
    parse_media_profiles, parse_stream_uri,
)

_LOCAL = tuple(IPv4Network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
_WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
_WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
_PASSWORD_TYPE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
_NONCE_TYPE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"
MAX_PROFILES = 32


@dataclass(frozen=True)
class OnvifProfileResult:
    token: str = field(repr=False)
    name: str = field(repr=False)
    rtsp_uri: str | None = field(repr=False)
    status: str

    @property
    def stream_verified(self):
        return False


def _endpoint(value):
    parsed = urlsplit(_normalize_url(value))
    host = IPv4Address(parsed.hostname)
    if not any(host in network for network in _LOCAL):
        raise ValueError("explicit local ONVIF IPv4 endpoint required")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    # Registry normalization validates the original path but removes its
    # trailing slash for base-URL joins. A SOAP service is an exact resource.
    path = urlsplit(value).path
    if not path:
        raise ValueError("explicit ONVIF service path required")
    return (parsed.scheme, str(host), port), path


def _credential_text(value):
    if (not isinstance(value, str) or len(value) > 1024
            or any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff or ord(c) in (0xfffe, 0xffff)
                   for c in value)):
        raise ValueError("invalid credential text")
    return value


def _wsse_security(username, password):
    if not username:
        return ""
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Standard ONVIF UsernameToken digest, not a general password hash.
    digest = hashlib.sha1(nonce + created.encode("utf-8") + password.encode("utf-8")).digest()
    return (
        f'<wsse:Security s:mustUnderstand="true" xmlns:wsse="{_WSSE}" xmlns:wsu="{_WSU}">'
        f'<wsse:UsernameToken><wsse:Username>{escape(username)}</wsse:Username>'
        f'<wsse:Password Type="{_PASSWORD_TYPE}">{base64.b64encode(digest).decode()}</wsse:Password>'
        f'<wsse:Nonce EncodingType="{_NONCE_TYPE}">{base64.b64encode(nonce).decode()}</wsse:Nonce>'
        f'<wsu:Created>{created}</wsu:Created></wsse:UsernameToken></wsse:Security>'
    )


def _soap_envelope(body, username, password):
    security = _wsse_security(username, password)
    attrs = " ".join(f'xmlns:{key}="{NS[key]}"' for key in ("s", "tds", "trt", "tt"))
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<s:Envelope {attrs}><s:Header>{security}</s:Header>'
            f'<s:Body>{body}</s:Body></s:Envelope>').encode("utf-8")


class OnvifClient:
    """GetCapabilities, GetProfiles, GetStreamUri only (Media v1)."""
    def __init__(self, device_url: str, *, username: str = "", password: str = "",
                 allow_plain_http_credentials: bool = False, media_url: str | None = None,
                 timeout: float = 4.0):
        self._origin, self._device_path = _endpoint(device_url)
        self._allowed_media = _endpoint(media_url) if media_url is not None else None
        self._username = _credential_text(username)
        self._password = _credential_text(password)
        if password and not username:
            raise ValueError("password requires username")
        if type(allow_plain_http_credentials) is not bool:
            raise ValueError("expected explicit plain HTTP choice")
        if username and self._origin[0] == "http" and not allow_plain_http_credentials:
            raise ValueError("plain HTTP credentials require explicit opt-in")
        if self._allowed_media is not None:
            media_origin, _ = self._allowed_media
            if media_origin[:2] != self._origin[:2]:
                raise ValueError("Media must use the same host and scheme")
        if type(timeout) not in (int, float) or not 0 < timeout <= 10 or not math.isfinite(timeout):
            raise ValueError("invalid timeout")
        self._timeout = timeout

    def _post_soap(self, origin, path, operation, *, token=None):
        # The operation controls the entire body; no caller-provided SOAP XML.
        if operation == "GetCapabilities":
            body = "<tds:GetCapabilities><tds:Category>Media</tds:Category></tds:GetCapabilities>"
            action = NS["tds"] + "/GetCapabilities"
        elif operation == "GetProfiles":
            body = "<trt:GetProfiles/>"
            action = NS["trt"] + "/GetProfiles"
        elif operation == "GetStreamUri" and isinstance(token, str):
            body = (
                "<trt:GetStreamUri><trt:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream>"
                "<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>"
                f"</trt:StreamSetup><trt:ProfileToken>{escape(token)}</trt:ProfileToken></trt:GetStreamUri>"
            )
            action = NS["trt"] + "/GetStreamUri"
        else:
            raise ValueError("unsupported ONVIF operation")
        payload = _soap_envelope(body, self._username, self._password)
        scheme, host, port = origin
        if scheme == "https":
            conn = HTTPSConnection(host, port, timeout=self._timeout, context=ssl.create_default_context())
        else:
            conn = HTTPConnection(host, port, timeout=self._timeout)
        try:
            conn.request("POST", path, body=payload,
                         headers={"Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"',
                                  "Connection": "close"})
            with conn.getresponse() as response:
                if response.status in (401, 403):
                    raise NetworkCameraError("ONVIF authentication rejected")
                if not 200 <= response.status < 300:
                    raise NetworkCameraError("ONVIF HTTP response unsuccessful")
                if response.length is not None and response.length > MAX_BYTES:
                    raise NetworkCameraError("ONVIF response too large")
                out = bytearray()
                deadline = time.monotonic() + self._timeout
                while True:
                    if time.monotonic() >= deadline:
                        raise NetworkCameraError("ONVIF read deadline exceeded")
                    chunk = response.read1(min(65536, MAX_BYTES + 1 - len(out)))
                    if not chunk:
                        if response.length not in (0, None):
                            raise NetworkCameraError("incomplete ONVIF response")
                        break
                    out.extend(chunk)
                    if len(out) > MAX_BYTES:
                        raise NetworkCameraError("ONVIF response too large")
        except (OSError, HTTPException) as exc:
            raise NetworkCameraError("ONVIF connection failed") from exc
        finally:
            conn.close()
        return bytes(out)

    def resolve(self) -> list[OnvifProfileResult]:
        caps = self._post_soap(self._origin, self._device_path, "GetCapabilities")
        media_url = parse_media_endpoint(caps)
        if media_url is None:
            raise NetworkCameraError("ONVIF Media endpoint missing")
        try:
            media = _endpoint(media_url)
        except ValueError as exc:
            raise NetworkCameraError("ONVIF Media endpoint invalid") from exc
        if media[0] != self._origin and media != self._allowed_media:
            raise NetworkCameraError("ONVIF Media origin differs from selected device")
        if self._allowed_media is not None and media != self._allowed_media:
            raise NetworkCameraError("ONVIF Media endpoint differs from explicit selection")
        profiles = parse_media_profiles(self._post_soap(*media, "GetProfiles"))
        if not profiles or len(profiles) > MAX_PROFILES:
            raise NetworkCameraError("ONVIF profile count outside supported range")
        result = []
        for profile in profiles:
            try:
                raw = self._post_soap(*media, "GetStreamUri", token=profile.token)
                uri = parse_stream_uri(raw)
                if IPv4Address(urlsplit(uri).hostname) != IPv4Address(self._origin[1]):
                    raise ValueError("stream host differs from selected device")
            except (NetworkCameraError, ValueError):
                uri = None
            result.append(OnvifProfileResult(profile.token, profile.name, uri,
                                            "uri_reported" if uri else "stream_unavailable"))
        return result
