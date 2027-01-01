#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""One-shot local OctoPrint status client. No printer-write transport exists."""
import argparse
import getpass
import http.client
import json
import os
from pathlib import Path
import re
import stat
import ssl
from urllib.parse import urlsplit
import ipaddress
import sys
import warnings

DEFAULT_KEY_FILE = Path.home() / ".config" / "joprint-public" / "status-api-key"
REPO_ROOT = Path(__file__).resolve().parents[1]
READ_PATHS = frozenset(("/api/version", "/api/connection", "/api/printer", "/api/job"))
MAX_RESPONSE = 262144
STATES = frozenset(("Operational","Closed","Offline","Printing","Paused","Pausing",
                    "Resuming","Cancelling","Finishing","Connecting","Detecting serial connection",
                    "Detecting baudrate","Error","Closed with error","Opening serial connection"))

class ClientError(Exception):
    code = "client_error"
class AuthenticationRequired(ClientError):
    code = "authentication_required"
class UnsafeSecret(ClientError):
    code = "unsafe_secret"
class DisabledAction(ClientError):
    code = "action_disabled"
class ProtocolError(ClientError):
    code = "invalid_response"
class NetworkError(ClientError):
    code = "network_error"

def _secret_value(value):
    # Support legacy hex keys and the token_urlsafe(32-byte) format used by current OctoPrint.
    if not isinstance(value, str) or re.fullmatch(r"(?:[a-fA-F0-9]{32}|[A-Za-z0-9_-]{43})", value) is None:
        raise UnsafeSecret("Unsupported OctoPrint key format: expected 32 hex or 43 URL-safe characters.")
    return value

def _secret_path(path):
    path = Path(path).expanduser().absolute()
    resolved = path.resolve()
    if resolved.is_relative_to(REPO_ROOT):
        raise UnsafeSecret("Secrets must stay outside the project.")
    for parent in (path.parent, *path.parents):
        if parent.is_symlink() or (parent / ".git").exists():
            raise UnsafeSecret("Symlink or versioned secret directory refused.")
    return path

def _private_directory(path, create=False):
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise UnsafeSecret("Private secret directory unavailable.") from None
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        os.close(fd)
        raise UnsafeSecret("Secret directory must be owned by this user with mode 0700.")
    return fd

def load_key(path):
    path = _secret_path(path)
    if not path.exists() and not path.is_symlink():
        raise AuthenticationRequired("No local application key configured.")
    directory = _private_directory(path.parent)
    try:
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except OSError:
            raise UnsafeSecret("Secret must be a private regular file.") from None
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise UnsafeSecret("Secret must be owned by this user with mode 0600 and no links.")
            raw = os.read(fd, 130)
        finally:
            os.close(fd)
    finally:
        os.close(directory)
    try:
        value = raw.decode("ascii")
    except UnicodeError:
        raise UnsafeSecret("Invalid application key.") from None
    return _secret_value(value.removesuffix("\n"))

def install_key(value, path=None):
    """Explicit local provisioning only; never called by status or probe."""
    value = _secret_value(value)
    path = _secret_path(DEFAULT_KEY_FILE if path is None else path)
    directory = _private_directory(path.parent, create=True)
    try:
        try:
            fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
        except OSError:
            raise UnsafeSecret("Secret already exists or cannot be safely created.") from None
        with os.fdopen(fd, "wb") as target:
            os.fchmod(target.fileno(), 0o600)
            target.write((value + "\n").encode("ascii"))
            target.flush()
            os.fsync(target.fileno())
    finally:
        os.close(directory)

def _number(value, low, high):
    # Bounds also reject NaN/Inf, without coercing unbounded JSON integers to float.
    if type(value) not in (int, float) or not low <= value <= high:
        return None
    return value

def _mapping(value):
    return value if isinstance(value, dict) else {}

def _state(value):
    return value if isinstance(value, str) and value in STATES else "unknown"

def _seconds(value):
    # OctoPrint reports whole seconds or null. Bound to interoperable JSON
    # integers; do not turn invalid/missing estimates into zero.
    return value if type(value) is int and 0 <= value <= 2**53-1 else None

def verified_origin(endpoint):
    """Require one explicit TLS origin; never follow response-supplied URLs."""
    if (not isinstance(endpoint, str) or not endpoint.startswith("https://")
            or any(ord(c) < 33 or ord(c) > 126 for c in endpoint)):
        raise ValueError("An explicit HTTPS origin is required.")
    parsed = urlsplit(endpoint)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.path or parsed.query or parsed.fragment
            or "?" in endpoint or "#" in endpoint or "\\" in endpoint):
        raise ValueError("Use an HTTPS origin without a path, query or credentials.")
    host = parsed.hostname
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        if (len(host) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                     for label in host.split("."))):
            raise ValueError("Invalid origin hostname.") from None
        net_host = host
    else:
        if "%" in host:
            raise ValueError("Scoped address is not supported.")
        net_host = f"[{addr}]" if addr.version == 6 else str(addr)
    port = parsed.port
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Invalid TLS port.")
    canonical = "https://" + net_host + (f":{port}" if port is not None else "")
    if canonical != endpoint:
        raise ValueError("Use a canonical HTTPS origin.")
    return canonical, host, port if port is not None else 443


class Client:
    def __init__(self, *, endpoint=None, key_file=None, timeout=4.0, ca_file=None):
        self.endpoint, self.host, self.port = verified_origin(endpoint)
        self.context = ssl.create_default_context(cafile=ca_file)
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise ValueError("Timeout must be finite and between 0 and 60 seconds.")
        self.key_file = DEFAULT_KEY_FILE if key_file is None else Path(key_file)
        self.timeout = float(timeout)

    def _exchange(self, path, key=None):
        if path not in READ_PATHS or (key is None and path != "/api/version"):
            raise DisabledAction("Only the four approved status GET paths are available.")
        # The destination and method are fixed for this client, not response-supplied URLs.
        connection = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout, context=self.context)
        headers = {"Accept":"application/json","User-Agent":"JoPrint-status/1"}
        if key is not None:
            headers["X-Api-Key"] = key
        try:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            status_code = response.status
            # Rejected responses are not read, echoed, followed, or interpreted.
            if status_code != 200:
                return status_code, None
            if response.getheader("Content-Type","").split(";")[0].strip().lower() != "application/json":
                raise ProtocolError("Expected a JSON response.")
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ProtocolError("Response exceeds the size limit.")
        except (OSError, http.client.HTTPException):
            raise NetworkError("Verified HTTPS request failed; no retry attempted.") from None
        finally:
            connection.close()
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            raise ProtocolError("Invalid JSON response.") from None
        if not isinstance(data, dict):
            raise ProtocolError("Expected a JSON object.")
        return status_code, data

    def _get(self, path, *, authenticated=True):
        if path not in READ_PATHS or (not authenticated and path != "/api/version"):
            raise DisabledAction("Only the four approved status GET paths are available.")
        key = load_key(self.key_file) if authenticated else None
        status_code, data = self._exchange(path, key)
        if status_code in (401,403):
            raise AuthenticationRequired("OctoPrint denied access; no fallback attempted.")
        if status_code == 409 and path in ("/api/printer","/api/job"):
            return None
        if status_code != 200:
            raise ProtocolError("Unexpected HTTP status; no redirect or retry attempted.")
        return data

    def probe(self):
        """Explicit unauthenticated endpoint check; never accesses the printer."""
        status_code, _ = self._exchange("/api/version")
        return {"endpoint":self.endpoint,"method":"GET","path":"/api/version",
                "http_status":status_code,"authenticated":False,"redirect_followed":False}

    def status(self):
        version = self._get("/api/version")
        connection = self._get("/api/connection")
        printer = self._get("/api/printer")
        job = self._get("/api/job")
        state = _state(_mapping(connection.get("current")).get("state"))
        printer_state = _state(_mapping(_mapping(printer).get("state")).get("text"))
        job_state = _state(_mapping(job).get("state"))
        states = (state, printer_state, job_state)
        known_states = set(states) - {"unknown"}
        # Separate sequential observations, not an atomic or safety-checked
        # printer state. Different responses can be a real transition.
        agreement = ("different" if len(known_states) > 1 else
                     "incomplete" if "unknown" in states else "matching")
        progress = _mapping(_mapping(job).get("progress"))
        temperatures = None
        if printer is not None:
            temperatures = {}
            source = _mapping(printer.get("temperature"))
            for name in ("tool0","bed","chamber"):
                if name in source:
                    sensor = _mapping(source[name])
                    temperatures[name] = {"actual":_number(sensor.get("actual"),-273.15,1500),
                                          "target":_number(sensor.get("target"),0,1500)}
        server = version.get("server")
        # No free text, filenames, ports, API keys, or raw API responses in the summary.
        if not isinstance(server,str) or not re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,3})?(?:[-+._a-zA-Z0-9]{0,20})",server):
            server = None
        return {"endpoint":self.endpoint,"mode":"read_only","server_version":server,
                "connection_state":state, "printer_state":printer_state,
                "job_state":job_state, "state_agreement":agreement,
                "temperatures":temperatures,
                "completion_percent":_number(progress.get("completion"),0,100),
                "elapsed_seconds":_seconds(progress.get("printTime")),
                "estimated_remaining_seconds":_seconds(progress.get("printTimeLeft")),
                "print_released":False}

    def upload(self, *args, **kwargs):
        raise DisabledAction("Upload is disabled; a separately authorized implementation is required.")
    def start(self, *args, **kwargs):
        raise DisabledAction("Print start is disabled; a separately authorized implementation is required.")
    def connect(self, *args, **kwargs):
        raise DisabledAction("Printer connection is disabled.")
    def command(self, *args, **kwargs):
        raise DisabledAction("Printer commands are disabled.")
    def restart(self, *args, **kwargs):
        raise DisabledAction("Restart is disabled.")

def main(argv=None):
    parser = argparse.ArgumentParser(description="Local one-shot OctoPrint read-only status.")
    parser.add_argument("action",nargs="?",default="status",choices=("status","probe","configure-key"))
    parser.add_argument("--endpoint", help="explicit trusted HTTPS origin")
    parser.add_argument("--ca-file", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "configure-key":
            if not sys.stdin.isatty():
                raise UnsafeSecret("Key setup requires a local interactive terminal.")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    value = getpass.getpass("OctoPrint application key (hidden): ")
            except getpass.GetPassWarning:
                raise UnsafeSecret("Masked terminal input unavailable; key setup aborted.") from None
            install_key(value)
            result = {"configured":True,"network_requests":0}
        else:
            client = Client(endpoint=args.endpoint, ca_file=args.ca_file)
            result = client.probe() if args.action == "probe" else client.status()
        print(json.dumps(result,ensure_ascii=True,allow_nan=False))
        return 0
    except ClientError as error:
        print(json.dumps({"error":error.code,"message":str(error),"print_released":False}))
        return 2
    except (OSError,ValueError,EOFError):
        print(json.dumps({"error":"local_setup_error","print_released":False}))
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
