"""Original JoLight mobile monitoring state and token-protected GET-only dashboard.

Explicit local server, no camera opening, hardware controls, automatic startup,
cloud access or wildcard bind. Images require two independent caller opt-ins.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import tempfile
import threading
import time
from typing import Any

from .mobile_monitor_report import TEXT_KEYS, COUNT_KEYS, project_snapshot

_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,100}")
_MAX_FRAME = 2 * 1024 * 1024
_PRIVATE_LAN = tuple(ipaddress.IPv4Network(x) for x in
                     ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _valid_token(value: Any) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise ValueError("Invalid mobile monitor token")
    return value


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result: raise ValueError("Duplicate monitor configuration key")
        result[key]=value
    return result


def load_or_create_monitor_token(path: str | os.PathLike[str]) -> str:
    """Keep the original V1 private token format at one explicitly chosen path."""
    target = Path(path)
    if not target.parent.is_dir() or target.is_symlink():
        raise ValueError("Choose an existing private directory and regular token file")
    def read_token():
        if target.is_symlink() or not target.is_file():
            raise ValueError("Invalid monitor token file")
        with target.open("rb") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or (os.name == "posix" and mode & 0o077):
                raise ValueError("Monitor token file must be private")
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError("Invalid monitor token file")
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
            if (not isinstance(data, dict) or set(data) != {"version","port","token"}
                    or type(data["version"]) is not int or data["version"] != 1
                    or type(data["port"]) is not int or data["port"] != 8765):
                raise ValueError
            return _valid_token(data["token"])
        except (ValueError, KeyError, UnicodeError):
            raise ValueError("Invalid monitor token file; not replaced") from None
    if target.exists():
        return read_token()
    token = secrets.token_urlsafe(24)
    fd, temporary = tempfile.mkstemp(prefix=".monitor-", dir=target.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            json.dump({"version":1,"port":8765,"token":token},stream)
            stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(temporary,target)
        except FileExistsError:
            return read_token()
        return token
    finally:
        os.unlink(temporary)


class MobileMonitorState:
    """Thread-safe projection of a caller-supplied run; no source is polled."""
    def __init__(self, *, allow_frames: bool=False, frame_max_age: float=15,
                 clock=time.time, frame_clock=time.monotonic):
        if type(allow_frames) is not bool or type(frame_max_age) not in (int,float) or not 0 < frame_max_age <= 120:
            raise ValueError("Invalid frame sharing settings")
        self._lock=threading.Lock()
        self._clock=clock
        self._frame_clock=frame_clock
        self._allow_frames=allow_frames
        self._frame_max_age=float(frame_max_age)
        self._values={key:None for key in (*TEXT_KEYS,*COUNT_KEYS,"running","progress_percent","updated_at")}
        self._values["status"]="Noch kein Langzeittest gestartet"
        self._jpeg=b""
        self._frame_time=None

    def update(self, **values: Any) -> None:
        if set(values)-set((*TEXT_KEYS,*COUNT_KEYS,"running","progress_percent")):
            raise ValueError("Unknown mobile monitor field")
        for key,value in values.items():
            if value is None: continue
            if key in TEXT_KEYS:
                valid=isinstance(value,str) and len(value)<=4096
            elif key in COUNT_KEYS:
                valid=type(value) is int and 0<=value<=10**12
            elif key=="running":
                valid=type(value) is bool
            else:
                valid=type(value) in (int,float) and math.isfinite(value) and 0<=value<=100
            if not valid: raise ValueError("Invalid mobile monitor field")
        with self._lock:
            self._values.update(values)
            self._values["updated_at"]=self._clock()

    def _frame_unlocked(self) -> bytes:
        if not self._allow_frames or self._frame_time is None:
            return b""
        age=self._frame_clock()-self._frame_time
        return self._jpeg if 0<=age<self._frame_max_age else b""

    def snapshot(self) -> dict[str,Any]:
        with self._lock:
            result=dict(self._values)
            result["frame_available"]=bool(self._frame_unlocked())
        return result

    def update_frame(self,jpeg:bytes) -> None:
        if type(jpeg) is not bytes:
            self.update_frame(b"")
            raise ValueError("Expected bytes")
        if jpeg and not self._allow_frames:
            raise PermissionError("Camera image sharing has not been enabled")
        if jpeg and (len(jpeg)>_MAX_FRAME or len(jpeg)<4 or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")):
            self.update_frame(b"")
            raise ValueError("Invalid or oversized JPEG candidate")
        with self._lock:
            self._jpeg=jpeg
            self._frame_time=self._frame_clock() if jpeg else None

    def frame(self) -> bytes:
        with self._lock: return self._frame_unlocked()


def _dashboard_html() -> bytes:
    return """<!doctype html>
<html lang=\"de\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">
<title>JoLight Testmonitor</title><style>
:root{color-scheme:dark}body{font-family:system-ui,sans-serif;margin:0;background:#111;color:#eee}main{max-width:820px;margin:auto;padding:14px}
h1{font-size:1.35rem;margin:.2rem 0 .3rem}.sub{color:#aaa;margin-bottom:12px}.card{background:#1d1d1d;border:1px solid #333;border-radius:12px;padding:12px;margin:10px 0}
img[hidden]{display:none}img{display:block;width:100%;height:auto;max-height:54vh;object-fit:contain;background:#050505;border-radius:9px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.metric{background:#282828;border-radius:8px;padding:9px}.metric b{display:block;font-size:1.15rem}.label{color:#aaa;font-size:.82rem}
.bar{height:10px;background:#333;border-radius:8px;overflow:hidden}.bar i{display:block;height:100%;width:0;background:#25c985}.error{color:#ff9e9e;white-space:pre-wrap}
@media(min-width:620px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}}</style></head>
<body><main><h1>JoLight Testmonitor</h1><div class=\"sub\">Nur Lesen · private lokale Ansicht</div>
<div class=\"card\"><img id=\"frame\" alt=\"Aktuelles Kamerabild\" hidden></div>
<div class=\"card\"><strong id=\"status\">Verbinde ...</strong><p id=\"fixture\"></p><div class=\"bar\"><i id=\"bar\"></i></div><p id=\"remaining\" class=\"sub\"></p></div>
<div class=\"grid\"><div class=\"metric\"><b id=\"cycle\">0</b><span class=\"label\">Zyklus</span></div><div class=\"metric\"><b id=\"runs\">0</b><span class=\"label\">L&auml;ufe</span></div><div class=\"metric\"><b id=\"quality\">0</b><span class=\"label\">Qualit&auml;t</span></div><div class=\"metric\"><b id=\"diagnostic\">0</b><span class=\"label\">Diagnosen</span></div></div>
<div class=\"card\"><div class=\"label\">Hue-Grundlicht</div><div id=\"hue\">-</div><p id=\"error\" class=\"error\"></p></div>
<script>
const q=id=>document.getElementById(id);let n=0;
const shown=v=>v===null||v===undefined?'Nicht gemeldet':v;
function hideFrame(){const f=q('frame');f.hidden=true;f.removeAttribute('src')}
async function refresh(){try{const r=await fetch('api/status',{cache:'no-store'});if(!r.ok)throw Error(r.status);const s=await r.json();q('status').textContent=shown(s.status)+' | '+shown(s.freshness);q('fixture').textContent=shown(s.mode)+' | '+shown(s.fixture);q('remaining').textContent=shown(s.remaining);q('cycle').textContent=shown(s.cycle);q('runs').textContent=shown(s.completed_runs);q('quality').textContent=shown(s.accepted_runs);q('diagnostic').textContent=shown(s.diagnostic_runs);q('hue').textContent=shown(s.hue);q('error').textContent=s.last_error?'Letzter Fehler: '+s.last_error:'';q('bar').style.width=s.progress_percent===null?'0%':Math.max(0,Math.min(100,s.progress_percent))+'%';if(s.frame_available===true){q('frame').hidden=false;q('frame').src='frame.jpg?n='+(++n)}else hideFrame()}catch(e){q('status').textContent='JoLight nicht erreichbar';hideFrame()}finally{setTimeout(refresh,1500)}}
q('frame').addEventListener('error',hideFrame);refresh();
</script></main></body></html>""".encode("utf-8")


class _Server(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    request_queue_size=16
    def __init__(self,*args):
        self._slots=threading.BoundedSemaphore(16)
        super().__init__(*args)
    def handle_error(self,request,address):
        # Never log token-bearing request paths or private status.
        return
    def get_request(self):
        request,address=super().get_request()
        request.settimeout(5)
        return request,address
    def process_request(self,request,address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request); return
        try: super().process_request(request,address)
        except BaseException:
            self._slots.release()
            raise
    def process_request_thread(self,request,address):
        try: super().process_request_thread(request,address)
        finally: self._slots.release()


class MobileMonitorServer:
    """Explicit local GET-only dashboard. Never opens a camera or control route."""
    def __init__(self,state:MobileMonitorState|None=None,*,host:str="127.0.0.1",
                 port:int=8765,token:str="",allow_lan:bool=False,share_frames:bool=False):
        if type(allow_lan) is not bool or type(share_frames) is not bool or type(port) is not int or not 0<=port<=65535:
            raise ValueError("Invalid mobile monitor configuration")
        try: addr=ipaddress.IPv4Address(host)
        except (ValueError, TypeError): raise ValueError("Explicit local IPv4 bind required") from None
        if not addr.is_loopback and not (allow_lan and any(addr in subnet for subnet in _PRIVATE_LAN)):
            raise ValueError("Local-only bind; LAN access must be explicitly enabled")
        if state is not None and type(state) is not MobileMonitorState:
            raise ValueError("Expected a MobileMonitorState")
        self.state=state if state is not None else MobileMonitorState()
        self._host=str(addr); self._port=port
        self._token=secrets.token_urlsafe(24) if token == "" else _valid_token(token)
        self._share_frames=share_frames
        self._httpd=None
        self._thread=None
        self._lifecycle=threading.RLock()

    @property
    def host(self)->str: return self._host

    @property
    def port(self)->int: return self._port

    @property
    def token(self)->str: return self._token

    @property
    def running(self)->bool:
        with self._lifecycle: return self._thread is not None and self._thread.is_alive()

    @property
    def bound_port(self)->int:
        with self._lifecycle: return int(self._httpd.server_address[1]) if self._httpd is not None else self.port

    def url(self)->str:
        return f"http://{self.host}:{self.bound_port}/{self.token}/"

    def stable_url(self)->str:
        # The explicit address is never replaced with an unverified hostname.
        return self.url()

    def start(self)->str:
        with self._lifecycle:
            if self._httpd is not None:
                if not self.running: raise RuntimeError("Monitor stopped unexpectedly; stop before restart")
                return self.url()
            state=self.state; token=self.token; bind_host=self.host
            share_frames=self._share_frames

            class Handler(BaseHTTPRequestHandler):
                server_version="JoLightMonitor"
                sys_version=""
                def log_message(self,*_args): return
                def _send(self,status,content_type,body):
                    self.send_response(status)
                    self.send_header("Content-Type",content_type)
                    self.send_header("Content-Length",str(len(body)))
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Referrer-Policy","no-referrer")
                    self.send_header("X-Content-Type-Options","nosniff")
                    self.send_header("X-Frame-Options","DENY")
                    self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
                    self.send_header("Connection","close")
                    self.end_headers()
                    if self.command!="HEAD":
                        try: self.wfile.write(body)
                        except (BrokenPipeError,ConnectionResetError,socket.timeout): pass
                def _missing(self):
                    self._send(404,"text/plain; charset=utf-8",b"Nicht gefunden")
                def _no_write(self):
                    self._send(405,"text/plain; charset=utf-8",b"Nur-Lese-Monitor")
                do_POST=do_PUT=do_PATCH=do_DELETE=do_OPTIONS=do_HEAD=_no_write
                def do_GET(self):
                    port=self.server.server_address[1]
                    allowed={f"{bind_host}:{port}"}
                    if port==80: allowed.add(bind_host)
                    if self.headers.get("Host") not in allowed:
                        self._missing(); return
                    path,sep,query=self.path.partition("?")
                    parts=path.split("/")
                    if len(parts)<3 or not parts[1].isascii() or not hmac.compare_digest(parts[1],token):
                        self._missing(); return
                    route="/".join(parts[2:])
                    if route=="" and not sep:
                        self._send(200,"text/html; charset=utf-8",_dashboard_html()); return
                    if route=="api/status" and not sep:
                        raw=state.snapshot()
                        if not share_frames: raw["frame_available"]=False
                        report=project_snapshot(raw,as_of=state._clock())
                        body=json.dumps(report,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
                        self._send(200,"application/json; charset=utf-8",body); return
                    if route=="frame.jpg" and share_frames and (not sep or re.fullmatch(r"n=[0-9]{1,12}",query)):
                        body=state.frame()
                        if body: self._send(200,"image/jpeg",body)
                        else: self._send(503,"text/plain; charset=utf-8",b"Kein aktuelles Kamerabild")
                        return
                    self._missing()

            self._httpd=_Server((bind_host,self.port),Handler)
            self._thread=threading.Thread(target=self._httpd.serve_forever,name="JoLightMobileMonitor",daemon=True)
            try: self._thread.start()
            except BaseException:
                self._httpd.server_close(); self._httpd=None; self._thread=None
                raise
            return self.url()

    def stop(self)->None:
        with self._lifecycle:
            server=self._httpd; thread=self._thread
            if server is None: return
            server.shutdown(); server.server_close()
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2)
            self._httpd=None; self._thread=None
