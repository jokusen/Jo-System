"""Original Spotify PKCE / personal player-control client, with private custody.

This standalone personal-use API does not download, decode, synchronize or
stream music, run a browser token server, or activate lighting/event output.
Nothing contacts Spotify, opens a browser or writes files on import.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
from http.client import HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
from urllib.parse import urlsplit, urlencode, parse_qs
import webbrowser

SPOTIFY_ACCOUNTS = "https://accounts.spotify.com"
SPOTIFY_API = "https://api.spotify.com/v1"
DEFAULT_REDIRECT = "http://127.0.0.1:43821/callback"
SCOPES = ("user-read-playback-state", "user-modify-playback-state")
MAX_REPLY = 1024 * 1024


class SpotifyError(RuntimeError):
    """Fixed diagnostic without remote response, credentials or URL."""


def _unique(items):
    result={}
    for key,value in items:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key]=value
    return result


def _client_id(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9]{1,128}",value):
        raise ValueError("invalid Spotify client ID")
    return value


def _redirect(value):
    if (type(value) is not str or not re.fullmatch(
            r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/callback",value)):
        raise ValueError("registered numeric loopback callback required")
    parsed=urlsplit(value)
    if not 1<=parsed.port<=65535:
        raise ValueError("invalid callback port")
    return parsed


def _token(value):
    if type(value) is not str or not 1<=len(value)<=8192 or any(not 33<=ord(c)<=126 for c in value):
        raise SpotifyError("invalid Spotify token")
    return value


def _device(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",value):
        raise ValueError("invalid device ID")
    return value


def _player_route(path,method,data):
    if type(path) is not str or type(method) is not str:
        raise ValueError("unsupported Spotify route")
    if method=="GET" and path in ("/me/player","/me/player/devices"):
        if data is None:return
    if method=="PUT":
        if path in ("/me/player/play","/me/player/pause") and data is None:return
        if data is None and re.fullmatch(r"/me/player/play\?device_id=[A-Za-z0-9_-]{1,128}",path):return
        if data is None and re.fullmatch(r"/me/player/seek\?position_ms=[0-9]{1,10}",path):
            if int(path.split("=")[1])<=2147483647:return
        if path=="/me/player" and type(data) is dict and set(data)=={"device_ids","play"}:
            if type(data["play"]) is bool and type(data["device_ids"]) is list and len(data["device_ids"])==1:
                _device(data["device_ids"][0]);return
    if method=="POST" and path in ("/me/player/next","/me/player/previous") and data is None:return
    raise ValueError("unsupported Spotify personal player route")


def _json_request(url,method="GET",headers=None,data=None,timeout=12):
    """Direct HTTPS only; never follows redirects or returns raw errors."""
    if url==SPOTIFY_ACCOUNTS+"/api/token" and method=="POST" and type(data) is bytes:
        host,path="accounts.spotify.com","/api/token"
    elif type(url) is str and url.startswith(SPOTIFY_API+"/"):
        host,path="api.spotify.com",url[len("https://api.spotify.com"):]
        _player_route(path[len("/v1"):],method,data)
    else:
        raise ValueError("unsupported Spotify endpoint")
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=15:
        raise ValueError("invalid Spotify timeout")
    headers=dict(headers or {})
    body=data
    if isinstance(data,dict):
        body=json.dumps(data).encode()
        headers["Content-Type"]="application/json"
    connection=HTTPSConnection(host,443,timeout=timeout)
    try:
        connection.request(method,path,body=body,headers=headers)
        with connection.getresponse() as response:
            if response.status==204:return None
            if response.status!=200:
                raise SpotifyError(f"Spotify HTTP {response.status}")
            if response.length is not None and response.length>MAX_REPLY:
                raise SpotifyError("Spotify reply too large")
            raw=bytearray(); deadline=time.monotonic()+timeout
            while True:
                if time.monotonic()>=deadline:
                    raise SpotifyError("Spotify response deadline exceeded")
                chunk=response.read1(min(65536,MAX_REPLY+1-len(raw)))
                if not chunk:break
                raw.extend(chunk)
                if len(raw)>MAX_REPLY:raise SpotifyError("Spotify reply too large")
            if response.length not in (0,None):
                raise SpotifyError("Spotify response truncated")
        if not raw:return None
        return json.loads(raw.decode("utf-8"),object_pairs_hook=_unique)
    except (OSError,HTTPException,ValueError,RecursionError):
        raise SpotifyError("Spotify request unsuccessful") from None
    finally:
        connection.close()


class _PrivateFiles:
    """Optional POSIX private directory; memory-only is the portable default."""
    def __init__(self,root):
        self.root=Path(root) if root is not None else None
        self.identity=None
        if self.root is not None:
            with self._directory() as fd:
                s=os.fstat(fd)
                self.identity=(s.st_dev,s.st_ino)

    @contextmanager
    def _directory(self):
        if os.name!="posix":
            raise SpotifyError("persistent token storage requires an explicitly protected POSIX directory")
        try:
            fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        except OSError:
            raise SpotifyError("private Spotify directory required") from None
        try:
            s=os.fstat(fd)
            if (not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077
                    or self.identity is not None and (s.st_dev,s.st_ino)!=self.identity):
                raise SpotifyError("private Spotify directory must be owned, restricted and unchanged")
            yield fd
        finally:
            os.close(fd)

    def read(self,name):
        if self.root is None:return None
        with self._directory() as directory:
            try:fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
            except FileNotFoundError:return None
            except OSError:raise SpotifyError("unsafe Spotify state file") from None
            with os.fdopen(fd,"rb") as stream:
                s=os.fstat(stream.fileno())
                if (not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or
                        s.st_mode&0o077 or s.st_size>MAX_REPLY):
                    raise SpotifyError("unsafe Spotify state file")
                raw=stream.read(MAX_REPLY+1)
        try:
            if len(raw)>MAX_REPLY:raise ValueError
            result=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique)
            if type(result) is not dict:raise ValueError
            return result
        except (ValueError,RecursionError):
            raise SpotifyError("invalid private Spotify state") from None

    def write(self,name,data):
        if self.root is None:return
        # Refuse pre-existing unsafe files rather than following them.
        self.read(name)
        with self._directory() as directory:
            tmp=".spotify-"+secrets.token_hex(16)
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
            try:
                with os.fdopen(fd,"w",encoding="utf-8") as file:
                    json.dump(data,file,allow_nan=False)
                    file.flush();os.fsync(file.fileno())
                os.replace(tmp,name,src_dir_fd=directory,dst_dir_fd=directory)
                os.fsync(directory)
            finally:
                try:os.unlink(tmp,dir_fd=directory)
                except FileNotFoundError:pass


class SpotifyClient:
    """PKCE and remote control of the user's own official Spotify player.

    Private root is explicit and optional; no tokens in base_dir. On Windows,
    the default in-memory session avoids silently storing plaintext tokens
    without a verified OS-private credential directory.
    """
    def __init__(self,base_dir,event_callback=None,*,private_root=None,clock=time.time):
        self.base_dir=base_dir
        self.event_callback=event_callback
        self._files=_PrivateFiles(private_root)
        self._clock=clock
        self._lock=threading.RLock()
        self.settings=self._files.read("spotify_settings.json") or {
            "client_id":"","redirect_uri":DEFAULT_REDIRECT,"scopes":list(SCOPES)}
        self.tokens=self._files.read("spotify_tokens.json") or {}
        self._pending=None
        self._auth_server=None
        self._server_thread=None
        self._poll_stop=threading.Event()
        self._poll_thread=None
        self._state=None
        _redirect(self.redirect_uri)
        if self.client_id:_client_id(self.client_id)

    def _emit(self,typ,payload):
        if self.event_callback:
            try:self.event_callback(typ,payload)
            except Exception:pass

    @property
    def client_id(self):
        return self.settings.get("client_id","")

    @property
    def redirect_uri(self):
        return self.settings.get("redirect_uri",DEFAULT_REDIRECT)

    def save_client_id(self,client_id):
        if client_id!="":_client_id(client_id)
        with self._lock:
            changed=client_id!=self.client_id
            settings={**self.settings,"client_id":client_id}
            self._files.write("spotify_settings.json",settings)
            self.settings=settings
            if changed:
                self._pending=None
                self.tokens={}
                # The previous persisted token remains bound to the previous
                # Client ID even if the following explicit reset fails.
                self._files.write("spotify_tokens.json",{})

    def is_configured(self):
        try:return bool(_client_id(self.client_id))
        except ValueError:return False

    def _has_token(self):
        if self.tokens.get("client_id")!=self.client_id:return False
        try:
            _token(self.tokens.get("access_token"))
            value=self.tokens.get("expires_at")
            return type(value) in (int,float) and math.isfinite(value) and self._clock()<value
        except SpotifyError:return False

    def is_connected(self):
        """Local unexpired-token indicator only; never a hidden API request."""
        with self._lock:return self._has_token()

    def prepare_login(self):
        with self._lock:
            client=_client_id(self.client_id)
            uri=self.redirect_uri;_redirect(uri)
            scopes=self.settings.get("scopes",list(SCOPES))
            if (type(scopes) is not list or not scopes or any(type(x) is not str or x not in SCOPES for x in scopes)
                    or len(scopes)!=len(set(scopes))):
                raise ValueError("unsupported Spotify personal scopes")
            verifier=secrets.token_urlsafe(64)
            state=secrets.token_urlsafe(24)
            challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
            self._pending=(client,uri,state,verifier,time.monotonic()+300)
            return SPOTIFY_ACCOUNTS+"/authorize?"+urlencode({"client_id":client,"response_type":"code",
                "redirect_uri":uri,"scope":" ".join(scopes),"code_challenge_method":"S256",
                "code_challenge":challenge,"state":state})

    def complete_callback(self,query):
        """Verify and consume exactly one callback before exchanging its code."""
        if type(query) is not str or not 1<=len(query)<=8192:
            raise SpotifyError("invalid callback")
        try:
            fields=parse_qs(query,strict_parsing=True,max_num_fields=4,keep_blank_values=True)
        except ValueError:raise SpotifyError("invalid callback") from None
        if set(fields) not in ({"state","code"},{"state","error"}) or any(len(x)!=1 for x in fields.values()):
            raise SpotifyError("invalid callback")
        with self._lock:
            pending=self._pending
            if pending is None:
                raise SpotifyError("no open Spotify authorization")
            client,uri,state,verifier,expires=pending
            candidate=fields["state"][0]
            if (not candidate.isascii() or not secrets.compare_digest(candidate,state)
                    or time.monotonic()>=expires or client!=self.client_id or uri!=self.redirect_uri):
                raise SpotifyError("Spotify authorization state invalid")
            self._pending=None
            if "error" in fields:raise SpotifyError("Spotify authorization declined")
            code=fields["code"][0]
            if not code or len(code)>4096:raise SpotifyError("invalid authorization code")
            body=urlencode({"client_id":client,"grant_type":"authorization_code","code":code,
                            "redirect_uri":uri,"code_verifier":verifier}).encode()
            token=_json_request(SPOTIFY_ACCOUNTS+"/api/token","POST",
                                {"Content-Type":"application/x-www-form-urlencoded"},body)
            self._store_token_response(token,retain_refresh=False)

    def begin_login(self):
        with self._lock:
            if self._auth_server is not None:
                raise SpotifyError("Spotify authorization already open")
            url=self.prepare_login()
            port=_redirect(self.redirect_uri).port
            client=self

            class Handler(BaseHTTPRequestHandler):
                def log_message(self,*args):pass

                def do_GET(self):
                    try:parsed=urlsplit(self.path)
                    except ValueError:
                        self.send_error(404);return
                    if (self.headers.get_all("Host") != [f"127.0.0.1:{port}"] or self.headers.get("Host")!=f"127.0.0.1:{port}" or
                            parsed.scheme or parsed.netloc or parsed.path!="/callback" or parsed.fragment):
                        self.send_error(404);return
                    try:
                        client.complete_callback(parsed.query)
                        ok=True
                    except (SpotifyError,ValueError):
                        ok=False
                    body=(b"Spotify authorization confirmed. Close this window."
                          if ok else b"Spotify authorization not confirmed.")
                    self.send_response(200 if ok else 400)
                    self.send_header("Content-Type","text/plain; charset=utf-8")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Referrer-Policy","no-referrer")
                    self.send_header("Content-Length",str(len(body)))
                    self.end_headers();self.wfile.write(body)
                    client._emit("connected" if ok else "error", True if ok else "Spotify authorization not confirmed")

            try:server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
            except OSError:
                self._pending=None
                raise SpotifyError("Spotify loopback callback port unavailable") from None
            server.timeout=.25
            self._auth_server=server
            def listen():
                try:
                    while True:
                        with self._lock:
                            active=self._pending is not None and time.monotonic()<self._pending[-1]
                        if not active:break
                        server.handle_request()
                finally:
                    server.server_close()
                    with self._lock:
                        if self._auth_server is server:
                            self._auth_server=None
                            self._pending=None
            self._server_thread=threading.Thread(target=listen,daemon=True,name="Spotify-PKCE")
            self._server_thread.start()
        try:opened=webbrowser.open(url)
        except Exception:opened=False
        if not opened:
            self.stop()
            raise SpotifyError("browser could not open Spotify authorization")
        self._emit("status","Spotify authorization opened")
        return url

    def _store_token_response(self,token,*,retain_refresh=True):
        with self._lock:
            if type(token) is not dict:raise SpotifyError("invalid Spotify token reply")
            access=_token(token.get("access_token"))
            ttl=token.get("expires_in")
            if type(ttl) is not int or not 1<=ttl<=86400:raise SpotifyError("invalid token expiry")
            client=_client_id(self.client_id)
            prior=self.tokens if retain_refresh and self.tokens.get("client_id")==client else {}
            refresh=token.get("refresh_token",prior.get("refresh_token"))
            if refresh is not None:_token(refresh)
            scope=token.get("scope",prior.get("scope",""))
            if type(scope) is not str or len(scope)>4096:raise SpotifyError("invalid token scope")
            stored={"client_id":client,"access_token":access,"expires_at":self._clock()+max(0,ttl-60),"scope":scope}
            if refresh is not None:stored["refresh_token"]=refresh
            self._files.write("spotify_tokens.json",stored)
            self.tokens=stored

    def refresh(self):
        with self._lock:
            if self.tokens.get("client_id")!=self.client_id:
                raise SpotifyError("Spotify authorization required")
            refresh=_token(self.tokens.get("refresh_token"))
            body=urlencode({"client_id":_client_id(self.client_id),"grant_type":"refresh_token",
                            "refresh_token":refresh}).encode()
            token=_json_request(SPOTIFY_ACCOUNTS+"/api/token","POST",
                                {"Content-Type":"application/x-www-form-urlencoded"},body)
            self._store_token_response(token)

    def get_access_token(self):
        with self._lock:
            if self._has_token():return self.tokens["access_token"]
            if self.tokens.get("client_id")==self.client_id and self.tokens.get("refresh_token"):
                self.refresh()
                if self._has_token():return self.tokens["access_token"]
            return None

    def api(self,path,method="GET",data=None):
        _player_route(path,method,data)
        # Bind the explicit action to one token and client configuration.
        # A concurrent client switch cannot complete ahead of this request.
        with self._lock:
            needed=SCOPES[0] if method=="GET" else SCOPES[1]
            scopes=self.settings.get("scopes",list(SCOPES))
            if type(scopes) is not list or needed not in scopes:
                raise SpotifyError("player operation outside configured scopes")
            token=self.get_access_token()
            actual=self.tokens.get("scope","")
            if type(actual) is str and actual and needed not in actual.split():
                raise SpotifyError("player operation outside granted scopes")
            if not token:raise SpotifyError("Spotify authorization required")
            return _json_request(SPOTIFY_API+path,method,{"Authorization":f"Bearer {token}"},data)

    def playback_state(self):return self.api("/me/player")
    def devices(self):
        result=self.api("/me/player/devices") or {}
        if type(result) is not dict or type(result.get("devices",[])) is not list:
            raise SpotifyError("invalid Spotify devices reply")
        return result.get("devices",[])
    def play(self,device_id=None):
        suffix="?device_id="+_device(device_id) if device_id is not None else ""
        return self.api("/me/player/play"+suffix,"PUT")
    def pause(self):return self.api("/me/player/pause","PUT")
    def next_track(self):return self.api("/me/player/next","POST")
    def previous_track(self):return self.api("/me/player/previous","POST")
    def seek(self,position_ms):
        if type(position_ms) is not int or not 0<=position_ms<=2147483647:
            raise ValueError("invalid seek position")
        return self.api(f"/me/player/seek?position_ms={position_ms}","PUT")
    def transfer(self,device_id,play=False):
        if type(play) is not bool:raise ValueError("invalid play flag")
        return self.api("/me/player","PUT",{"device_ids":[_device(device_id)],"play":play})

    def start_polling(self,interval=1.5):
        """Explicit personal playback-status polling; stop on provider error."""
        if type(interval) not in (int,float) or not math.isfinite(interval) or interval<1.5:
            raise ValueError("invalid Spotify polling interval")
        with self._lock:
            if self._poll_thread and self._poll_thread.is_alive():return
            self._poll_stop.clear()
            def loop():
                while not self._poll_stop.wait(interval):
                    try:state=self.playback_state()
                    except (SpotifyError,ValueError):
                        self._emit("error","Spotify playback status unavailable")
                        break
                    if self._poll_stop.is_set():break
                    self._state=state
                    self._emit("playback",state)
            self._poll_thread=threading.Thread(target=loop,daemon=True,name="Spotify-status")
            self._poll_thread.start()

    def stop(self):
        self._poll_stop.set()
        with self._lock:self._pending=None
        for worker in (self._server_thread,self._poll_thread):
            if worker and worker is not threading.current_thread():worker.join(timeout=1)

    def start_web_player(self):
        raise SpotifyError("use the official Spotify personal player; no local token/streaming server")
