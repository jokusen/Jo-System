"""Existing ONVIF profile resolution and RTSP preview for a selected local camera.

Discovery remains separate. Only explicitly chosen private IPv4 endpoints are
used; SOAP replies cannot redirect credentials to a different host. No camera
recording, PTZ, credentials in diagnostics or automatic reconnect.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from ipaddress import IPv4Address, IPv4Network
import math
import secrets
import threading
import time
from urllib.parse import urlsplit, urlunsplit, quote
from xml.sax.saxutils import escape

from .onvif_metadata import (NetworkCameraError, NS, MAX_BYTES, parse_media_endpoint,
                             parse_media_profiles, parse_stream_uri)
from .camera_capture import local_camera_identity, LatestFrame, cv2

_LOCAL = tuple(IPv4Network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","127.0.0.0/8"))
_WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
_WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
_PASSWORD_DIGEST = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
_NONCE_ENCODING = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"


def _local_host(value):
    try:
        if type(value) is not str:
            raise ValueError
        addr=IPv4Address(value)
        if str(addr)!=value or not any(addr in net for net in _LOCAL):
            raise ValueError
        return str(addr)
    except ValueError:
        raise NetworkCameraError("explicit local IPv4 camera required") from None


def _route(value,schemes,*,userinfo=False):
    try:
        if (type(value) is not str or not 1<=len(value)<=2048
                or any(not 33<=ord(c)<=126 for c in value) or "\\" in value):
            raise ValueError
        p=urlsplit(value)
        _local_host(p.hostname)
        if (p.scheme.lower() not in schemes or p.fragment or p.netloc.endswith(":")
                or p.netloc.count("@")>1 or p.path.startswith("//")
                or (not userinfo and (p.username is not None or p.password is not None))
                or p.port==0):
            raise ValueError
        return p
    except (ValueError,TypeError):
        raise NetworkCameraError("invalid or non-local camera URL") from None


def normalize_rtsp_url(uri):
    if type(uri) is not str or not uri or uri!=uri.strip():
        raise NetworkCameraError("explicit RTSP address required")
    value=uri if "://" in uri else "rtsp://"+uri
    _route(value,{"rtsp"},userinfo=True)
    return value


def sanitize_rtsp_url(uri):
    """For diagnostics, omit userinfo and also the path/query (may be tokens)."""
    try:
        p=_route(normalize_rtsp_url(uri),{"rtsp"},userinfo=True)
        return f"rtsp://{p.hostname}"+(f":{p.port}" if p.port is not None else "")
    except NetworkCameraError:
        return "invalid RTSP address"


def _credentials(username,password):
    if (type(username) is not str or type(password) is not str
            or len(username)>256 or len(password)>256 or (password and not username)
            or any(ord(c)<32 or ord(c)==127 for c in username+password)):
        raise NetworkCameraError("invalid camera credentials")


def with_rtsp_credentials(uri,username="",password=""):
    _credentials(username,password)
    uri=normalize_rtsp_url(uri)
    p=_route(uri,{"rtsp"},userinfo=True)
    if not username:
        return uri
    userinfo=quote(username,safe="")+(":"+quote(password,safe="") if password else "")
    netloc=userinfo+"@"+p.hostname+(f":{p.port}" if p.port is not None else "")
    return normalize_rtsp_url(urlunsplit(("rtsp",netloc,p.path,p.query,"")))


def common_rtsp_candidates(host,username="",password=""):
    """Original explicit manual fallbacks; never attempted automatically."""
    host=_local_host(host)
    variants=(("Reolink Substream","/Preview_01_sub"),("Reolink Mainstream","/Preview_01_main"),
              ("Tapo/Generic Stream 2","/stream2"),("Tapo/Generic Stream 1","/stream1"),("RTSP Root","/"))
    return [(label,with_rtsp_credentials(f"rtsp://{host}:554{path}",username,password))
            for label,path in variants]


@dataclass(frozen=True)
class OnvifProfile:
    token: str = field(repr=False)
    name: str = field(repr=False)
    rtsp_uri: str = field(repr=False)

    @property
    def label(self):
        return f"{self.name or self.token} – {sanitize_rtsp_url(self.rtsp_uri)}"


def _soap_envelope(body,username,password):
    _credentials(username,password)
    header=""
    if username:
        # ONVIF WS-Security UsernameToken digest. Never log the SOAP body.
        nonce=secrets.token_bytes(16)
        created=datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
        digest=base64.b64encode(hashlib.sha1(nonce+created.encode()+password.encode()).digest()).decode()
        header=(f'<s:Header><wsse:Security s:mustUnderstand="true"><wsse:UsernameToken>'
                f'<wsse:Username>{escape(username)}</wsse:Username>'
                f'<wsse:Password Type="{_PASSWORD_DIGEST}">{digest}</wsse:Password>'
                f'<wsse:Nonce EncodingType="{_NONCE_ENCODING}">{base64.b64encode(nonce).decode()}</wsse:Nonce>'
                f'<wsu:Created>{created}</wsu:Created></wsse:UsernameToken></wsse:Security></s:Header>')
    return (f'<s:Envelope xmlns:s="{NS["s"]}" xmlns:tds="{NS["tds"]}" '
            f'xmlns:trt="{NS["trt"]}" xmlns:tt="{NS["tt"]}" xmlns:wsse="{_WSSE}" xmlns:wsu="{_WSU}">'
            f'{header}<s:Body>{body}</s:Body></s:Envelope>').encode("utf-8")


def _same_endpoint(url,expected,schemes):
    p=_route(url,schemes)
    if p.hostname!=_local_host(expected):
        raise NetworkCameraError("ONVIF endpoint differs from selected camera")
    return p


def _soap_request(url,body,username,password,timeout,expected_host):
    p=_same_endpoint(url,expected_host,{"http","https"})
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=10:
        raise ValueError("invalid ONVIF timeout")
    payload=_soap_envelope(body,username,password)
    conn_type=HTTPSConnection if p.scheme.lower()=="https" else HTTPConnection
    conn=conn_type(p.hostname,p.port,timeout=timeout)
    try:
        conn.request("POST",(p.path or "/")+("?" + p.query if p.query else ""),
                     body=payload,headers={"Content-Type":"application/soap+xml; charset=utf-8",
                                           "Connection":"close"})
        with conn.getresponse() as response:
            if response.status!=200 or (response.length is not None and response.length>MAX_BYTES):
                raise NetworkCameraError("ONVIF response rejected")
            data=bytearray(); deadline=time.monotonic()+timeout
            while True:
                if time.monotonic()>=deadline:
                    raise NetworkCameraError("ONVIF response deadline exceeded")
                chunk=response.read1(min(65536,MAX_BYTES+1-len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data)>MAX_BYTES:
                    raise NetworkCameraError("ONVIF response too large")
            if response.length not in (0,None):
                raise NetworkCameraError("ONVIF response truncated")
            return bytes(data)
    except (OSError,HTTPException,ValueError):
        raise NetworkCameraError("ONVIF request failed") from None
    finally:
        conn.close()


def resolve_onvif_profiles(device,username="",password="",timeout=4.0):
    """Original Device/Media/profile flow; reject foreign advertised URLs."""
    _credentials(username,password)
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=10:
        raise ValueError("invalid ONVIF timeout")
    device_url=device.device_service
    host=_local_host(device.host)
    _same_endpoint(device_url,host,{"http","https"})
    deadline=time.monotonic()+min(40.0,timeout*10)
    def request(url,body):
        remaining=deadline-time.monotonic()
        if remaining<=0:
            raise NetworkCameraError("ONVIF profile lookup deadline exceeded")
        return _soap_request(url,body,username,password,min(timeout,remaining),host)

    media_url=parse_media_endpoint(request(device_url,
        "<tds:GetCapabilities><tds:Category>Media</tds:Category></tds:GetCapabilities>"))
    if media_url is None:
        raise NetworkCameraError("no explicit ONVIF Media endpoint; choose manual RTSP")
    _same_endpoint(media_url,host,{"http","https"})
    items=parse_media_profiles(request(media_url,"<trt:GetProfiles/>"))
    if not 1<=len(items)<=32:
        raise NetworkCameraError("no bounded ONVIF profiles")
    out=[]
    for profile in items:
        body=("<trt:GetStreamUri><trt:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream>"
              "<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport></trt:StreamSetup>"
              f"<trt:ProfileToken>{escape(profile.token)}</trt:ProfileToken></trt:GetStreamUri>")
        uri=parse_stream_uri(request(media_url,body))
        _same_endpoint(uri,host,{"rtsp"})
        out.append(OnvifProfile(profile.token,profile.name,with_rtsp_credentials(uri,username,password)))
    return out


class NetworkCameraCapture:
    """Original RTSP latest-frame worker; one explicit bounded backend open."""
    startup_timeout_s=8.5
    failure_limit=90

    def __init__(self,rtsp_url,label="Netzwerkkamera",transport="tcp"):
        self._uri=normalize_rtsp_url(rtsp_url)
        if transport not in ("tcp","auto"):
            raise ValueError("explicit UDP backend override is not supported")
        if cv2 is None:
            raise NetworkCameraError("OpenCV is required for RTSP preview")
        self.network_summary="RTSP • "+sanitize_rtsp_url(self._uri)
        route=_route(self._uri,{"rtsp"},userinfo=True)
        self.camera_identity=local_camera_identity("rtsp",(route.hostname,route.port or 554,route.path,route.query))
        self.last_error=None
        self._cleanup_confirmed=True
        self._frames=LatestFrame(max_age=2.0)
        self._stop=threading.Event()
        self._thread=threading.Thread(target=self._worker,name="JoLight-RTSP",daemon=True)
        self._thread.start()

    def _worker(self):
        cap=None
        try:
            if self._stop.is_set():
                return
            # Explicit FFmpeg backend with mandatory open/read timeouts. Never
            # retry with an unbounded backend or alter global FFmpeg settings.
            params=[cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,5000,cv2.CAP_PROP_READ_TIMEOUT_MSEC,3000]
            cap=cv2.VideoCapture(self._uri,cv2.CAP_FFMPEG,params)
            self._cleanup_confirmed=cap is None
            if cap is None or not cap.isOpened():
                raise NetworkCameraError("RTSP open failed")
            try:cap.set(cv2.CAP_PROP_BUFFERSIZE,1)
            except Exception:pass
            while not self._stop.is_set():
                ok,frame=cap.read()
                if not ok or frame is None:
                    raise NetworkCameraError("RTSP preview interrupted")
                if not self._stop.is_set():
                    self._frames.publish(frame)
        except Exception:
            # Native backend exceptions may include the URL; do not retain them.
            self.last_error="RTSP preview failed; inspect or reopen"
        finally:
            if cap is not None:
                try:cap.release()
                except Exception:self.last_error="RTSP cleanup unconfirmed"
                else:self._cleanup_confirmed=True
            self._frames.close()
            self._stop.set()

    @property
    def frame_id(self):
        return self._frames.frame_id

    def wait_ready(self,timeout=7.0):
        return self._frames.wait_ready(timeout)

    def read(self):
        return self._frames.read()

    def read_fresh(self,*,after_frame_id=None,timeout=3.0):
        return self._frames.read_fresh(after_frame_id=after_frame_id,timeout=timeout)

    def isOpened(self):
        return not self._stop.is_set() and self._thread.is_alive()

    def release(self):
        self._stop.set()
        self._frames.close()
        if self._thread is not threading.current_thread():
            self._thread.join(timeout=5.5)
            if self._thread.is_alive():
                self.last_error="RTSP pending request is closing"
        return not self._thread.is_alive() and self._cleanup_confirmed


def open_rtsp_camera(rtsp_url,label="Netzwerkkamera",transport="tcp",timeout=7.0):
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=10:
        raise ValueError("invalid RTSP preview wait")
    cap=NetworkCameraCapture(rtsp_url,label,transport)
    if not cap.wait_ready(timeout):
        cap.release()
        raise NetworkCameraError("RTSP did not provide a valid preview")
    return cap
