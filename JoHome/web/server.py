# SPDX-License-Identifier: EUPL-1.2
#!/usr/bin/env python3
"""JoHome: local phone dashboard, with explicit protected Shelly registry admission.

Loopback-only HTTP/optional HTTPS service. No LAN or remote deployment.
Private operational adapters are not included in this portable source.
This program additionally requires a locally created JoHome password.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import getpass
import hashlib
import hmac
import json
import os
import secrets
import ssl
import stat
import threading
import time
import urllib.error
import urllib.request
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl

from JoHome.energy_view import overview_snapshot
from JoHome.jodata_status import overview as jodata_overview
from JoHome.temperature_history import WINDOWS, temperature_history
from JoHome.web.climate import ClimateSource
from JoHome.shelly_management import capture as capture_shelly_devices, capture_settings as capture_shelly_settings
from JoHome.shelly_discovery import discover as discover_shelly_devices, manual_probe as probe_shelly_device
from JoHome.shelly_enrollment import preview as preview_shelly_enrollment, register as register_shelly_device
from JoHome.shelly_firmware_action import FirmwareActions,AttemptLedger
from JoHome.shelly_led_settings import LedActions
from JoHome.shelly_name import NameActions
from JoHome.shelly_switch_action import SwitchActions
from JoHome.shelly_role import RoleActions, read_meter_config, dependency_conflict
from JoHome.shelly_inventory import _unique_pairs
from JoHome.shelly_relay import _invalid_constant

BASE = Path(__file__).resolve().parent
STATIC = BASE / "static"
CONFIG = None
JOENERGY_TOKEN = None
JOENERGY = "http://127.0.0.1:8766"
TLS_CERT = None
TLS_KEY = None
REPORTS_ROOT = None
RELAY_CONFIG = None
SHELLY_DEVICE_CONFIG = None
SHELLY_POWER_SOURCES_CONFIG = None
SHELLY_DEVICE_LOCK = threading.Lock()
CLIMATE_SOURCE = ClimateSource()
HISTORY_DB = None
ROOM_HISTORY_SOURCE = "cloud"
HEATING_KEY = None
HEATING_UNIT = None
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/temperature-charts.js": ("temperature-charts.js", "text/javascript; charset=utf-8"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
}
API_MAP = {
    "/api/overview": "/api/status",
    "/api/solar": "/api/solar",
    "/api/heating": "/api/heating",
    "/api/system": "/api/pc-status",
}
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; manifest-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
}
TIMEOUT_SECONDS = 12
MAX_SESSIONS = 128
# Up to 256 Unicode code points can require 3072 bytes when JSON uses
# escaped surrogate pairs, plus the surrounding object.
MAX_LOGIN_BODY = 4096


def _read_private(path, maximum):
    if path is None:
        raise RuntimeError("Private Datei nicht eingerichtet.")
    try:
        # Open once and check the same file descriptor before reading.
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            st = os.fstat(stream.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
                raise RuntimeError("Private Datei benötigt Eigentümerzugriff (0600).")
            data = stream.read(maximum + 1)
        if len(data) > maximum:
            raise RuntimeError("Private Datei zu groß.")
        return data
    except OSError:
        raise RuntimeError("Private Datei nicht verfügbar.") from None


def read_config():
    if CONFIG is None or not CONFIG.exists():
        return None
    try:
        cfg = json.loads(_read_private(CONFIG, 4096))
        if (not isinstance(cfg, dict) or set(cfg) != {"version", "salt", "hash"}
                or type(cfg["version"]) is not int or cfg["version"] != 1
                or len(bytes.fromhex(cfg["salt"])) != 16
                or len(bytes.fromhex(cfg["hash"])) != 64):
            raise ValueError("configuration")
        return cfg
    except (ValueError, TypeError, KeyError):
        raise RuntimeError("JoHome-Konfiguration ungültig.") from None


def create_config():
    if CONFIG is None or CONFIG.exists() or CONFIG.is_symlink():
        raise RuntimeError("Konfigurationsdatei fehlt oder existiert bereits.")
    pw = getpass.getpass("Neues JoHome-Passwort (12–256 Zeichen): ")
    again = getpass.getpass("JoHome-Passwort wiederholen: ")
    if pw != again or not 12 <= len(pw) <= 256:
        raise RuntimeError("Passwörter stimmen nicht überein oder sind zu kurz/zu lang.")
    salt = secrets.token_bytes(16)
    hashed = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(CONFIG, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "salt": salt.hex(), "hash": hashed.hex()}, f)
        f.write("\n")
    print("JoHome-Passwort lokal eingerichtet; das Passwort wurde nicht gespeichert.")


def valid_password(cfg: dict, candidate: str) -> bool:
    if not isinstance(candidate, str) or not 1 <= len(candidate) <= 256:
        return False
    try:
        actual = hashlib.scrypt(candidate.encode("utf-8"), salt=bytes.fromhex(cfg["salt"]),
                                n=2**14, r=8, p=1)
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(actual, bytes.fromhex(cfg["hash"]))


def safe_num(value):
    if type(value) not in (int, float) or not -1e12 < value < 1e12:
        return None
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def joenergy_get(path):
    if path not in API_MAP.values():
        raise RuntimeError("JoEnergy-Endpunkt nicht zugelassen.")
    try:
        token = _read_private(JOENERGY_TOKEN, 4096).decode("ascii").strip()
        if not 32 <= len(token) <= 1024 or any(not 33 <= ord(c) <= 126 for c in token):
            raise ValueError("token")
        req = urllib.request.Request(JOENERGY + path,
                                     headers={"Authorization": "Bearer " + token},
                                     method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        with opener.open(req, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(800_001)
        if len(body) > 800_000:
            raise ValueError("response size")
        obj = json.loads(body, parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
        if not isinstance(obj, dict):
            raise ValueError("Antwortformat")
        return obj
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise RuntimeError("JoEnergy liefert zurzeit keine gültigen Daten.") from None


def parse_history_query(query, default_source):
    """Select an existing read-only archive view; no server setting changes."""
    if len(query)>128:
        raise ValueError("history query size")
    pairs=parse_qsl(query,keep_blank_values=True,strict_parsing=True,max_num_fields=2)
    params=dict(pairs)
    if len(params)!=len(pairs) or not params.keys()<={"range","source"}:
        raise ValueError("history query fields")
    window=params.get("range","24h")
    source=params.get("source",default_source)
    if window not in WINDOWS or source not in ("cloud","local"):
        raise ValueError("history query value")
    return window,source


def parse_shelly_selection(query):
    if len(query)>1200:raise ValueError("Shelly selection size")
    pairs=parse_qsl(query,keep_blank_values=True,strict_parsing=True,max_num_fields=2,errors="strict")
    params=dict(pairs)
    if len(pairs)!=2 or set(params)!={"slot","label"} or len(params)!=len(pairs):raise ValueError("Shelly selection fields")
    slot=params["slot"];label=params["label"]
    if slot not in tuple(str(i) for i in range(1,17)) or not 1<=len(label)<=80:raise ValueError("Shelly selection value")
    return int(slot),label


def parse_shelly_probe(query):
    if len(query)>80:raise ValueError("Shelly probe size")
    pairs=parse_qsl(query,keep_blank_values=True,strict_parsing=True,max_num_fields=1,errors="strict")
    if len(pairs)!=1 or pairs[0][0]!="address":raise ValueError("Shelly probe fields")
    addr=pairs[0][1]
    if not 7<=len(addr)<=15 or any(c not in "0123456789." for c in addr):raise ValueError("literal IPv4 required")
    return addr


def snapshot(route: str, selection=None) -> dict:
    if route == "/api/jodata":
        if REPORTS_ROOT is None:
            raise RuntimeError("JoData-Berichte nicht eingerichtet.")
        return jodata_overview(REPORTS_ROOT)
    if route in ("/api/shelly-devices", "/api/shelly-device-settings", "/api/shelly-discovery", "/api/shelly-device-probe"):
        if SHELLY_DEVICE_CONFIG is None or not SHELLY_DEVICE_LOCK.acquire(blocking=False):
            raise RuntimeError("Shelly-Geräte nicht eingerichtet oder Abfrage läuft.")
        try:
            cfg=json.loads(_read_private(SHELLY_DEVICE_CONFIG, 16*1024),
                           object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
            if route=="/api/shelly-device-settings":
                if selection is None:raise ValueError("Shelly selection required")
                return capture_shelly_settings(cfg,*selection)
            if route=="/api/shelly-discovery":return discover_shelly_devices(cfg)
            if route=="/api/shelly-device-probe":
                if selection is None:raise ValueError("Shelly address required")
                return probe_shelly_device(cfg,selection)
            return capture_shelly_devices(cfg)
        finally:
            SHELLY_DEVICE_LOCK.release()
    if route in ("/api/climate", "/api/shelly-sensors"):
        if RELAY_CONFIG is None:
            raise RuntimeError("Lokale Shelly-Quelle nicht eingerichtet.")
        try:
            return CLIMATE_SOURCE.snapshot(_read_private(RELAY_CONFIG, 16*1024))
        except (ValueError,TypeError,KeyError,OverflowError,RecursionError):
            raise RuntimeError("Lokale Shelly-Konfiguration oder Antwort ungültig.") from None
    # Private per-installation recovery and heating mappings remain
    # unavailable rather than showing invented or historical device states.
    if route not in API_MAP:
        raise RuntimeError("Datenquelle nicht eingerichtet.")
    data = joenergy_get(API_MAP[route])
    if route == "/api/overview":
        return overview_snapshot(data,now=datetime.now(timezone.utc))
    if route == "/api/solar":
        return {"generation_kwh": safe_num(data.get("generation_kwh")),
                "coverage_percent": safe_num(data.get("coverage_percent")),
                "sample_count": data.get("sample_count") if type(data.get("sample_count")) is int else 0,
                "complete": data.get("complete") is True}
    if route == "/api/heating":
        if HEATING_UNIT is None:
            raise RuntimeError("Heizungsregister-Zuordnung nicht eingerichtet.")
        source = data.get("source") or {}
        readings = []
        for row in data.get("registers") or []:
            if source.get("fresh") is True and row.get("unit") == HEATING_UNIT and row.get("fc") == 4 and row.get("fresh") is True:
                if row.get("label") in {"Vorlauf", "Rücklauf", "Warmwasserspeicher", "Außentemperatur"}:
                    value = safe_num(row.get("value"))
                    if value is not None:
                        readings.append({"label": row["label"], "value": value, "units": "°C"})
        meter = ((data.get("meter") or {}).get("active_power_w") or {})
        watts = safe_num(meter.get("value")) if meter.get("fresh") is True and source.get("fresh") is True else None
        return {"fresh": source.get("fresh") is True, "temperatures": readings,
                "electrical_power_w": watts}
    if route == "/api/system":
        mem = data.get("memory") or {}
        temperatures = data.get("temperatures") or {}
        return {"cpu_percent": safe_num(data.get("cpu_percent")),
                "memory_percent": safe_num(mem.get("used_percent")),
                "cpu_c": safe_num(temperatures.get("cpu_c")),
                "alerts": [str(x)[:120] for x in (data.get("alerts") or [])[:5]]}
    raise RuntimeError("Unbekannte Route.")


def current_shelly_dependency(row):
    relay=_read_private(RELAY_CONFIG,16*1024) if RELAY_CONFIG is not None else None
    meters=read_meter_config(SHELLY_POWER_SOURCES_CONFIG)
    return dependency_conflict(row,relay,meters)


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, handler, cfg, *, tls_context=None):
        if address[0] != "127.0.0.1":
            raise ValueError("Only IPv4 loopback is supported")
        self.cfg = cfg
        self.tls = tls_context is not None
        self.tls_context = tls_context
        self.sessions = {}
        self.enrollment_secret = secrets.token_bytes(32)
        self.firmware_actions = FirmwareActions()
        self.led_actions = LedActions()
        self.name_actions = NameActions()
        self.switch_actions = SwitchActions()
        self.role_actions = RoleActions()
        self.lock = threading.Lock()
        self.login_failures = []
        super().__init__(address, handler)

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(TIMEOUT_SECONDS)
        return sock, addr

    def process_request_thread(self, request, client_address):
        if self.tls_context is not None:
            try:
                request = self.tls_context.wrap_socket(request, server_side=True)
            except (OSError, ssl.SSLError):
                request.close()
                return
        super().process_request_thread(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "JoHome/0.1"

    def lan_request_allowed(self):
        # Even loopback must reject DNS rebinding and duplicate Host headers.
        hosts = self.headers.get_all("Host") or []
        allowed = {f"127.0.0.1:{self.server.server_port}",
                   f"localhost:{self.server.server_port}"}
        return len(hosts) == 1 and hosts[0].lower() in allowed

    def session_cookie_attrs(self):
        return "HttpOnly; Secure; SameSite=Strict"

    def log_message(self, fmt, *args):
        # Request paths or headers can include credentials. Do not log them.
        return

    def send_payload(self, code: int, body: bytes, mime="application/json; charset=utf-8",
                     cookies=None, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for name, value in HEADERS.items():
            self.send_header(name, value)
        if cookies:
            for cookie in cookies:
                self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, code, payload, cookies=None):
        self.send_payload(code, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                          cookies=cookies)

    def authorized(self) -> bool:
        raw = self.headers.get("Cookie", "")
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
            token = cookie.get("johome_session")
            value = token.value if token else ""
        except Exception:
            value = ""
        if not value:
            return False
        with self.server.lock:
            expiry = self.server.sessions.get(value, 0)
            return expiry > time.monotonic()

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.lan_request_allowed():
            self.send_json(403, {"error": "Heimnetz-Zugriff nicht erlaubt"})
            return
        try:
            url = urlsplit(self.path)
        except ValueError:
            self.send_json(400, {"error": "Ungültiger Pfad"})
            return
        if url.scheme or url.netloc or not self.path.startswith("/") or self.path.startswith("//"):
            self.send_json(400, {"error": "Ungültiger Pfad"})
            return
        path = url.path
        if path == "/api/me":
            self.send_json(200, {"authenticated": self.authorized()})
            return
        if path == "/api/temperature-history":
            if not self.authorized():
                self.send_json(401, {"error": "Anmeldung erforderlich"})
                return
            try:
                window, room_source = parse_history_query(url.query, ROOM_HISTORY_SOURCE)
            except ValueError:
                self.send_json(400, {"error": "Ungültiger Zeitraum oder Datenquelle"})
                return
            try:
                if HISTORY_DB is None or HEATING_KEY is None:
                    raise RuntimeError("Temperaturarchiv nicht eingerichtet.")
                result = temperature_history(window, db=HISTORY_DB, heating_key=HEATING_KEY, room_source=room_source)
            except (RuntimeError, ValueError, TypeError, AttributeError, OSError, RecursionError):
                self.send_json(503, {"error": "Temperaturarchiv derzeit nicht erreichbar"})
                return
            try:
                self.send_json(200, result)
            except (TypeError, ValueError, RecursionError):
                self.send_json(503, {"error": "Datenformat ungültig"})
            return
        if path in ("/api/shelly-devices", "/api/shelly-sensors", "/api/shelly-device-settings", "/api/shelly-discovery", "/api/shelly-device-probe"):
            if not self.authorized():
                self.send_json(401,{"error":"Anmeldung erforderlich"});return
            if self.command != "GET":
                self.send_json(405,{"error":"Nur lesender Abruf"});return
            try:
                if url.fragment:raise ValueError("Fragment")
                if path=="/api/shelly-device-settings":selection=parse_shelly_selection(url.query)
                elif path=="/api/shelly-device-probe":selection=parse_shelly_probe(url.query)
                else:
                    if url.query:raise ValueError("Unexpected query")
                    selection=None
            except (ValueError,UnicodeError):
                self.send_json(400,{"error":"Ungültige Geräteauswahl; nur beim direkten Test eine lokale IPv4, keine RPC-Methode erlaubt"});return
            try:
                self.send_json(200,snapshot(path,selection) if selection is not None else snapshot(path))
            except (RuntimeError, ValueError, TypeError, AttributeError, OSError, RecursionError):
                self.send_json(503,{"error":"Shelly-Geräte derzeit nicht verfügbar"})
            return
        if path in API_MAP or path in ("/api/recovery", "/api/pc-power", "/api/climate", "/api/heating-control", "/api/jodata"):
            if not self.authorized():
                self.send_json(401, {"error": "Anmeldung erforderlich"})
                return
            try:
                result = snapshot(path)
            except (RuntimeError, ValueError, TypeError, AttributeError, OSError, RecursionError):
                self.send_json(503, {"error": "Datenquelle derzeit nicht erreichbar"})
                return
            try:
                self.send_json(200, result)
            except (TypeError, ValueError, RecursionError):
                self.send_json(503, {"error": "Datenformat ungültig"})
            return
        if path in FILES:
            name, mime = FILES[path]
            content = (STATIC / name).read_bytes()
            cache = "public, max-age=3600" if path.endswith((".png", ".css", ".js")) else "no-store"
            self.send_payload(200, content, mime=mime, cache=cache)
            return
        self.send_json(404, {"error": "Nicht gefunden"})

    def shelly_enrollment(self,path):
        if not self.authorized():
            self.send_json(401,{"error":"Anmeldung erforderlich"});return
        if self.headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/json":
            self.send_json(415,{"error":"JSON erforderlich"});return
        try:
            lengths=self.headers.get_all("Content-Length") or []
            if len(lengths)!=1 or self.headers.get("Transfer-Encoding"):raise ValueError("length")
            size=int(lengths[0])
            if not 1<=size<=1024:raise ValueError("size")
            data=json.loads(self.rfile.read(size),object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
            preview=path=="/api/shelly-enrollment-preview"
            if type(data) is not dict or set(data)!=({"address"} if preview else {"address","label","proof"}):raise ValueError("fields")
        except (ValueError,TypeError,OSError,RecursionError):
            self.send_json(400,{"error":"Ungültige Geräteauswahl"});return
        if SHELLY_DEVICE_CONFIG is None or not SHELLY_DEVICE_LOCK.acquire(blocking=False):
            self.send_json(503,{"error":"Geräteverwaltung nicht verfügbar oder beschäftigt"});return
        try:
            read=lambda:_read_private(SHELLY_DEVICE_CONFIG,16*1024)
            raw=read()
            cookie=SimpleCookie();cookie.load(self.headers.get("Cookie",""))
            session=cookie["johome_session"].value
            key=hmac.digest(self.server.enrollment_secret,session.encode(),"sha256")
            if preview:result=preview_shelly_enrollment(raw,data["address"],key)
            else:
                # The predicate is evaluated only under the same lock used by
                # login/logout and session eviction, through registry replace.
                result=register_shelly_device(SHELLY_DEVICE_CONFIG,raw,data["address"],data["label"],data["proof"],key,read,self.server.lock,
                                              lambda:self.server.sessions.get(session,0)>time.monotonic())
        except (RuntimeError,ValueError,TypeError,KeyError,AttributeError,OSError,RecursionError):
            self.send_json(409,{"error":"Gerät nicht neu, Auswahl geändert oder Zuordnung nicht verfügbar. Erneut prüfen."});return
        finally:SHELLY_DEVICE_LOCK.release()
        self.send_json(200,result)

    def shelly_firmware_action(self,path):
        if not self.authorized():
            self.send_json(401,{"error":"Anmeldung erforderlich"});return
        if self.headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/json":
            self.send_json(415,{"error":"JSON erforderlich"});return
        try:
            lengths=self.headers.get_all("Content-Length") or []
            if len(lengths)!=1 or self.headers.get("Transfer-Encoding"):raise ValueError("length")
            size=int(lengths[0])
            if not 1<=size<=1024:raise ValueError("size")
            data=json.loads(self.rfile.read(size),object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
            check=path=="/api/shelly-firmware-check"
            if type(data) is not dict or set(data)!=({"slot","label"} if check else {"slot","label","proof","load_disconnected"}):
                raise ValueError("fields")
        except (ValueError,TypeError,OSError,RecursionError):
            self.send_json(400,{"error":"Ungültige Firmware-Auswahl"});return
        if SHELLY_DEVICE_CONFIG is None or not SHELLY_DEVICE_LOCK.acquire(blocking=False):
            self.send_json(503,{"error":"Geräteverwaltung nicht verfügbar oder beschäftigt"});return
        try:
            read=lambda:_read_private(SHELLY_DEVICE_CONFIG,16*1024)
            raw=read()
            cookie=SimpleCookie();cookie.load(self.headers.get("Cookie",""))
            session=cookie["johome_session"].value
            actions=self.server.firmware_actions;ledger=AttemptLedger(SHELLY_DEVICE_CONFIG)
            if check:result=actions.check(raw,data["slot"],data["label"],session,ledger,current_shelly_dependency)
            else:result=actions.update(raw,data["slot"],data["label"],data["proof"],data["load_disconnected"],session,read,self.server.lock,
                                       lambda:self.server.sessions.get(session,0)>time.monotonic(),ledger,current_shelly_dependency)
        except (RuntimeError,ValueError,TypeError,KeyError,AttributeError,OSError,RecursionError):
            self.send_json(409,{"error":"Firmware-Abfrage oder Freigabe nicht bestätigt. Kein automatischer Wiederholungsversuch."});return
        finally:SHELLY_DEVICE_LOCK.release()
        self.send_json(200,result)

    def shelly_led_action(self,path):
        if not self.authorized():
            self.send_json(401,{"error":"Anmeldung erforderlich"});return
        if self.headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/json":
            self.send_json(415,{"error":"JSON erforderlich"});return
        try:
            lengths=self.headers.get_all("Content-Length") or []
            if len(lengths)!=1 or self.headers.get("Transfer-Encoding"):raise ValueError("length")
            size=int(lengths[0])
            if not 1<=size<=1024:raise ValueError("size")
            data=json.loads(self.rfile.read(size),object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
            read_only=path=="/api/shelly-led-read"
            if type(data) is not dict or set(data)!=({"slot","label"} if read_only else {"slot","label","proof","mode","night_mode"}):
                raise ValueError("fields")
        except (ValueError,TypeError,OSError,RecursionError):
            self.send_json(400,{"error":"Ungültige LED-Auswahl"});return
        if SHELLY_DEVICE_CONFIG is None or not SHELLY_DEVICE_LOCK.acquire(blocking=False):
            self.send_json(503,{"error":"Geräteverwaltung nicht verfügbar oder beschäftigt"});return
        try:
            read=lambda:_read_private(SHELLY_DEVICE_CONFIG,16*1024)
            raw=read()
            cookie=SimpleCookie();cookie.load(self.headers.get("Cookie",""))
            session=cookie["johome_session"].value
            actions=self.server.led_actions
            if read_only:result=actions.read(raw,data["slot"],data["label"],session)
            else:result=actions.set(raw,data["slot"],data["label"],data["proof"],data["mode"],data["night_mode"],session,read,self.server.lock,
                                    lambda:self.server.sessions.get(session,0)>time.monotonic())
        except (RuntimeError,ValueError,TypeError,KeyError,AttributeError,OSError,RecursionError):
            self.send_json(409,{"error":"LED-Auswahl nicht bestätigt. Kein automatischer Wiederholungsversuch."});return
        finally:SHELLY_DEVICE_LOCK.release()
        self.send_json(200,result)

    def shelly_name_action(self,path):
        if not self.authorized():
            self.send_json(401,{"error":"Anmeldung erforderlich"});return
        if self.headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/json":
            self.send_json(415,{"error":"JSON erforderlich"});return
        try:
            lengths=self.headers.get_all("Content-Length") or []
            if len(lengths)!=1 or self.headers.get("Transfer-Encoding"):raise ValueError("length")
            size=int(lengths[0])
            if not 1<=size<=1024:raise ValueError("size")
            data=json.loads(self.rfile.read(size),object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
            read_only=path=="/api/shelly-name-read"
            if type(data) is not dict or set(data)!=({"slot","label"} if read_only else {"slot","label","proof","name"}):
                raise ValueError("fields")
        except (ValueError,TypeError,OSError,RecursionError):
            self.send_json(400,{"error":"Ungültige Namensauswahl"});return
        if SHELLY_DEVICE_CONFIG is None or not SHELLY_DEVICE_LOCK.acquire(blocking=False):
            self.send_json(503,{"error":"Geräteverwaltung nicht verfügbar oder beschäftigt"});return
        try:
            read=lambda:_read_private(SHELLY_DEVICE_CONFIG,16*1024)
            raw=read()
            cookie=SimpleCookie();cookie.load(self.headers.get("Cookie",""))
            session=cookie["johome_session"].value
            actions=self.server.name_actions
            if read_only:result=actions.read(raw,data["slot"],data["label"],session)
            else:result=actions.set(raw,data["slot"],data["label"],data["proof"],data["name"],session,read,self.server.lock,
                                    lambda:self.server.sessions.get(session,0)>time.monotonic())
        except (RuntimeError,ValueError,TypeError,KeyError,AttributeError,OSError,RecursionError):
            self.send_json(409,{"error":"Namensauswahl nicht bestätigt. Kein automatischer Wiederholungsversuch."});return
        finally:SHELLY_DEVICE_LOCK.release()
        self.send_json(200,result)

    def shelly_switch_action(self,path):
        if not self.authorized():
            self.send_json(401,{"error":"Anmeldung erforderlich"});return
        if self.headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/json":
            self.send_json(415,{"error":"JSON erforderlich"});return
        try:
            lengths=self.headers.get_all("Content-Length") or []
            if len(lengths)!=1 or self.headers.get("Transfer-Encoding"):raise ValueError("length")
            size=int(lengths[0])
            if not 1<=size<=1024:raise ValueError("size")
            data=json.loads(self.rfile.read(size),object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
            read_only=path=="/api/shelly-switch-read"
            if type(data) is not dict or set(data)!=({"slot","label"} if read_only else {"slot","label","proof","on","load_safe"}):
                raise ValueError("fields")
        except (ValueError,TypeError,OSError,RecursionError):
            self.send_json(400,{"error":"Ungültige Schaltauswahl"});return
        if SHELLY_DEVICE_CONFIG is None or not SHELLY_DEVICE_LOCK.acquire(blocking=False):
            self.send_json(503,{"error":"Geräteverwaltung nicht verfügbar oder beschäftigt"});return
        try:
            read=lambda:_read_private(SHELLY_DEVICE_CONFIG,16*1024)
            raw=read()
            cookie=SimpleCookie();cookie.load(self.headers.get("Cookie",""))
            session=cookie["johome_session"].value
            actions=self.server.switch_actions
            if read_only:result=actions.read(raw,data["slot"],data["label"],session,current_shelly_dependency)
            else:result=actions.set(raw,data["slot"],data["label"],data["proof"],data["on"],data["load_safe"],session,read,self.server.lock,
                                    lambda:self.server.sessions.get(session,0)>time.monotonic(),current_shelly_dependency)
        except (RuntimeError,ValueError,TypeError,KeyError,AttributeError,OSError,RecursionError):
            self.send_json(409,{"error":"Schaltauswahl nicht bestätigt. Kein automatischer Wiederholungsversuch."});return
        finally:SHELLY_DEVICE_LOCK.release()
        self.send_json(200,result)

    def shelly_role_action(self,path):
        if not self.authorized():
            self.send_json(401,{"error":"Anmeldung erforderlich"});return
        if self.headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/json":
            self.send_json(415,{"error":"JSON erforderlich"});return
        try:
            lengths=self.headers.get_all("Content-Length") or []
            if len(lengths)!=1 or self.headers.get("Transfer-Encoding"):raise ValueError("length")
            size=int(lengths[0])
            if not 1<=size<=1024:raise ValueError("size")
            data=json.loads(self.rfile.read(size),object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
            read_only=path=="/api/shelly-role-preview"
            if type(data) is not dict or set(data)!=({"slot","label"} if read_only else {"slot","label","proof","ordinary_load_only"}):
                raise ValueError("fields")
        except (ValueError,TypeError,OSError,RecursionError):
            self.send_json(400,{"error":"Ungültige Rollenauswahl"});return
        if SHELLY_DEVICE_CONFIG is None or not SHELLY_DEVICE_LOCK.acquire(blocking=False):
            self.send_json(503,{"error":"Geräteverwaltung nicht verfügbar oder beschäftigt"});return
        try:
            read=lambda:_read_private(SHELLY_DEVICE_CONFIG,16*1024)
            raw=read()
            cookie=SimpleCookie();cookie.load(self.headers.get("Cookie",""))
            session=cookie["johome_session"].value
            read_relay=lambda:_read_private(RELAY_CONFIG,16*1024) if RELAY_CONFIG is not None else None
            read_meters=lambda:read_meter_config(SHELLY_POWER_SOURCES_CONFIG)
            relay=read_relay();meters=read_meters()
            actions=self.server.role_actions
            if read_only:result=actions.preview(raw,relay,meters,data["slot"],data["label"],session)
            else:result=actions.promote(SHELLY_DEVICE_CONFIG,raw,relay,meters,data["slot"],data["label"],data["proof"],data["ordinary_load_only"],session,read,read_relay,read_meters,self.server.lock,
                                    lambda:self.server.sessions.get(session,0)>time.monotonic())
        except (RuntimeError,ValueError,TypeError,KeyError,AttributeError,OSError,RecursionError):
            self.send_json(409,{"error":"Rollenauswahl nicht bestätigt. Kein automatischer Wiederholungsversuch."});return
        finally:SHELLY_DEVICE_LOCK.release()
        self.send_json(200,result)

    def do_POST(self):
        if not self.lan_request_allowed():
            self.send_json(403, {"error": "Heimnetz-Zugriff nicht erlaubt"})
            return
        try:
            url = urlsplit(self.path)
        except ValueError:
            self.send_json(400, {"error": "Ungültiger Pfad"})
            return
        if url.scheme or url.netloc or url.query or url.fragment or not self.path.startswith("/") or self.path.startswith("//"):
            self.send_json(400, {"error": "Ungültiger Pfad"})
            return
        path = url.path
        if path not in ("/api/login", "/api/logout", "/api/shelly-enrollment-preview", "/api/shelly-enroll", "/api/shelly-firmware-check", "/api/shelly-firmware-update", "/api/shelly-led-read", "/api/shelly-led-set", "/api/shelly-switch-read", "/api/shelly-switch-set", "/api/shelly-role-preview", "/api/shelly-role-general", "/api/shelly-name-read", "/api/shelly-name-set"):
            self.send_json(405, {"error": "Keine Schreibfunktionen freigegeben"})
            return
        host = self.headers.get("Host", "")
        origins = self.headers.get_all("Origin") or []
        origin = origins[0] if len(origins) == 1 else ""
        expected_origin = ("https://" if self.server.tls else "http://") + host
        if not host or origin != expected_origin:
            self.send_json(403, {"error": "Ungültige Herkunft"})
            return
        if path in ("/api/shelly-role-preview","/api/shelly-role-general"):
            self.shelly_role_action(path);return
        if path in ("/api/shelly-name-read","/api/shelly-name-set"):
            self.shelly_name_action(path);return
        if path in ("/api/shelly-switch-read","/api/shelly-switch-set"):
            self.shelly_switch_action(path);return
        if path in ("/api/shelly-led-read","/api/shelly-led-set"):
            self.shelly_led_action(path);return
        if path in ("/api/shelly-firmware-check","/api/shelly-firmware-update"):
            self.shelly_firmware_action(path);return
        if path in ("/api/shelly-enrollment-preview","/api/shelly-enroll"):
            self.shelly_enrollment(path)
            return
        if path == "/api/logout":
            raw = self.headers.get("Cookie", "")
            cookie = SimpleCookie()
            try:
                cookie.load(raw)
                item = cookie.get("johome_session")
                old = item.value if item else ""
            except Exception:
                old = ""
            with self.server.lock:
                self.server.sessions.pop(old, None)
            self.send_json(200, {"ok": True}, cookies=[
                "johome_session=; Path=/; Max-Age=0; " + self.session_cookie_attrs()])
            return
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            self.send_json(415, {"error": "JSON erforderlich"})
            return
        try:
            lengths = self.headers.get_all("Content-Length") or []
            if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                raise ValueError("length")
            size = int(lengths[0])
            if size < 1 or size > MAX_LOGIN_BODY:
                self.send_json(413, {"error": "Ungültige Größe"})
                return
            supplied = json.loads(self.rfile.read(size))
            pw = supplied.get("password")
        except (ValueError, TypeError, AttributeError, OSError, RecursionError):
            self.send_json(400, {"error": "Ungültige Anmeldung"})
            return
        # Serialize the scrypt admission check and charge failed attempts before
        # another thread can enter. Global per-instance limit is bounded.
        with self.server.lock:
            now = time.monotonic()
            failed = self.server.login_failures
            failed[:] = [t for t in failed if now - t < 900]
            if len(failed) >= 8:
                code, payload, cookies = 429, {"error": "Zu viele Versuche. Später erneut."}, None
            elif not valid_password(self.server.cfg, pw):
                failed.append(now)
                code, payload, cookies = 401, {"error": "Anmeldung fehlgeschlagen"}, None
            else:
                failed.clear()
                self.server.sessions = {k:v for k,v in self.server.sessions.items() if v > now}
                while len(self.server.sessions) >= MAX_SESSIONS:
                    self.server.sessions.pop(next(iter(self.server.sessions)))
                session = secrets.token_urlsafe(32)
                self.server.sessions[session] = now + 3600
                code, payload = 200, {"ok": True}
                cookies = [f"johome_session={session}; Path=/; Max-Age=3600; " + self.session_cookie_attrs()]
        self.send_json(code, payload, cookies=cookies)


def lan_tls_context():
    for path in (TLS_CERT, TLS_KEY):
        if path is None or path.is_symlink() or not path.is_file():
            raise RuntimeError("JoHome TLS-Zertifikat/Schlüssel fehlen")
    if stat.S_IMODE(TLS_KEY.stat().st_mode) & 0o077:
        raise RuntimeError("JoHome TLS-Schlüssel muss Modus 0600 haben")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(TLS_CERT), keyfile=str(TLS_KEY))
    return ctx


def main():
    global CONFIG, JOENERGY_TOKEN, REPORTS_ROOT, RELAY_CONFIG, SHELLY_DEVICE_CONFIG, SHELLY_POWER_SOURCES_CONFIG, HISTORY_DB, HEATING_KEY, ROOM_HISTORY_SOURCE, HEATING_UNIT, TLS_CERT, TLS_KEY
    p = argparse.ArgumentParser(description=__doc__)
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--setup", action="store_true")
    action.add_argument("--listen", action="store_true")
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--port", type=int, default=8780)
    p.add_argument("--joenergy-token", type=Path)
    p.add_argument("--reports", type=Path)
    p.add_argument("--shelly-relay-config", type=Path)
    p.add_argument("--shelly-device-config", type=Path)
    p.add_argument("--shelly-power-sources-config", type=Path, help="Existing JoPower recorder source mapping, used only to exclude dependent devices from role admission")
    p.add_argument("--history-copy", type=Path)
    p.add_argument("--room-history-source", choices=("cloud","local"), default="cloud")
    p.add_argument("--heating-key")
    p.add_argument("--heating-unit", type=int)
    p.add_argument("--tls-cert", type=Path)
    p.add_argument("--tls-key", type=Path)
    a = p.parse_args()
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        p.error("POSIX private-file support required")
    if not 1 <= a.port <= 65535 or bool(a.tls_cert) != bool(a.tls_key) or bool(a.history_copy) != bool(a.heating_key):
        p.error("Invalid port or paired options")
    if a.heating_unit is not None and not 1 <= a.heating_unit <= 247:
        p.error("Invalid heating unit")
    HEATING_UNIT = a.heating_unit
    CONFIG, JOENERGY_TOKEN, REPORTS_ROOT = a.config, a.joenergy_token, a.reports
    RELAY_CONFIG = a.shelly_relay_config
    SHELLY_DEVICE_CONFIG = a.shelly_device_config
    SHELLY_POWER_SOURCES_CONFIG = a.shelly_power_sources_config
    HISTORY_DB, HEATING_KEY = a.history_copy, a.heating_key
    ROOM_HISTORY_SOURCE = a.room_history_source
    TLS_CERT, TLS_KEY = a.tls_cert, a.tls_key
    if a.setup:
        create_config()
        return
    cfg = read_config()
    if cfg is None:
        raise SystemExit("JoHome-Passwort fehlt. Erst --setup lokal ausführen.")
    ctx = lan_tls_context() if a.tls_cert else None
    with AppServer(("127.0.0.1", a.port), Handler, cfg, tls_context=ctx) as httpd:
        print(f"JoHome serving {'https' if ctx else 'http'}://127.0.0.1:{a.port}", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
