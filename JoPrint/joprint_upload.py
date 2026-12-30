#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""API002: offline upload preparation and explicit HTTPS read-only preflight.

Stock OctoPrint 2.0.2 has no proven atomic create-only upload. Therefore no POST
transport is implemented and upload() always refuses before key or network use.
An offline multipart contract is preparation, never a successful/live upload.
"""
import argparse
from dataclasses import dataclass
import getpass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import sys
import threading
import time
from types import MappingProxyType
import warnings

if __package__:
    from . import joprint_octoprint as secret
else:
    import joprint_octoprint as secret

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_KEY_FILE = Path.home() / ".config" / "joprint-public" / "upload-api-key"
EXPECTED_ACCOUNT = "JoPrint Upload"
REQUIRED_PERMISSIONS = frozenset(("FILES_UPLOAD","FILES_LIST","FILES_DOWNLOAD"))
MAX_FILE = 16 * 1024 * 1024
MAX_JSON = 262144
TOTAL_DEADLINE = 20.0
JSON_PATHS = frozenset(("/api/currentuser","/api/files/local?force=true&recursive=false"))
BLOCKED = re.compile(rb"NOT[\s_-]+PRINT[\s_-]+RELEASED|CANDIDATE",re.I)
UnsafeSecret = secret.UnsafeSecret

class UploadError(Exception):
    code = "upload_error"
class ReleaseError(UploadError):
    code = "file_not_released"
class PrivilegeError(UploadError):
    code = "unsafe_permissions"
class ProtocolError(UploadError):
    code = "invalid_response"
class IntegrityError(UploadError):
    code = "integrity_failed"
class NetworkError(UploadError):
    code = "network_error"
class AtomicCreateUnavailable(UploadError):
    code = "atomic_create_unavailable"
class AuthenticationRequired(UploadError):
    code = "authentication_required"

def _key_path(path):
    path = Path(path)
    # A status credential cannot be selected by a configurable key-file switch.
    if path.name != "upload-api-key" or path.resolve() == secret.DEFAULT_KEY_FILE.resolve():
        raise UnsafeSecret("A separate upload-api-key outside the repository is required.")
    return path

def load_upload_key(path=DEFAULT_KEY_FILE):
    return secret.load_key(_key_path(path))

def install_upload_key(value,path=DEFAULT_KEY_FILE):
    secret.install_key(value,_key_path(path))

def safe_basename(name):
    if (not isinstance(name,str) or len(name)>100
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.gcode",name) is None
            or ".." in name or "disabled" in name.lower()
            or BLOCKED.search(name.encode("ascii"))):
        raise ReleaseError("A safe, explicitly released .gcode basename is required.")
    return name

def _source_bytes(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ReleaseError("Symlink source paths are refused.")
    if path.resolve().is_relative_to((REPO_ROOT/"candidates").resolve()):
        raise ReleaseError("Project candidate files cannot receive upload approval.")
    try:
        fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=MAX_FILE:
                raise ReleaseError("A nonempty bounded regular source file is required.")
            with os.fdopen(fd,"rb",closefd=False) as source:
                data = source.read(MAX_FILE+1)
            after = os.fstat(fd)
            if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns) != (
                    after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                raise ReleaseError("Source changed during verification.")
        finally:
            os.close(fd)
    except OSError:
        raise ReleaseError("Source cannot be read safely.") from None
    if not 0<len(data)<=MAX_FILE or len(data)!=before.st_size or BLOCKED.search(data):
        raise ReleaseError("Disabled, candidate, unreleased or invalid source content refused.")
    return data

@dataclass(frozen=True)
class ApprovedFile:
    basename: str
    sha256: str
    data: bytes

def _validate_approved(approved):
    if not isinstance(approved,ApprovedFile):
        raise ReleaseError("An explicit one-file release is required.")
    safe_basename(approved.basename)
    if (not isinstance(approved.data,bytes) or not 0<len(approved.data)<=MAX_FILE
            or BLOCKED.search(approved.data)
            or hashlib.sha256(approved.data).hexdigest()!=approved.sha256):
        raise ReleaseError("Released bytes and SHA256 do not match.")
    return approved

def approve_file(path,record):
    """Validate a user supplied single-file record; never infers print approval."""
    path = Path(path)
    name = safe_basename(path.name)
    fields = {"schema","scope","basename","sha256","print_released"}
    if (not isinstance(record,dict) or set(record)!=fields
            or type(record["schema"]) is not int or record["schema"]!=1
            or record["scope"]!="one-file-upload-only"
            or record["basename"]!=name or record["print_released"] is not False
            or not isinstance(record["sha256"],str)
            or re.fullmatch("[a-f0-9]{64}",record["sha256"]) is None):
        raise ReleaseError("Release must bind exactly one basename and SHA256 for upload only.")
    data = _source_bytes(path)
    return _validate_approved(ApprovedFile(name,record["sha256"],data))

@dataclass(frozen=True)
class PreparedRequest:
    method: str
    path: str
    headers: object
    body: bytes
    executable: bool = False

def prepare_request(approved):
    """Offline wire contract only. There is deliberately no function to send it."""
    approved = _validate_approved(approved)
    boundary = "JoPrint"+secrets.token_hex(24)
    while boundary.encode() in approved.data:
        boundary = "JoPrint"+secrets.token_hex(24)
    parts = []
    for name,value in (("select","false"),("print","false"),("noOverwrite","true")):
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                      f'\r\n\r\n{value}\r\n').encode("ascii"))
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                  f'filename="{approved.basename}"\r\n'
                  'Content-Type: application/octet-stream\r\n\r\n').encode("ascii"))
    body = b"".join(parts)+approved.data+f"\r\n--{boundary}--\r\n".encode("ascii")
    headers = MappingProxyType({"Content-Type":f"multipart/form-data; boundary={boundary}",
                               "Content-Length":str(len(body)),
                               "X-OctoPrint-Api-Version":"2.0.2"})
    return PreparedRequest("POST","/api/files/local",headers,body)

def _json(raw):
    def pairs(items):
        result = {}
        for key,value in items:
            if key in result:
                raise ValueError("duplicate")
            result[key] = value
        return result
    def constant(value):
        raise ValueError("nonfinite")
    try:
        data = json.loads(raw,object_pairs_hook=pairs,parse_constant=constant)
    except (ValueError,UnicodeError,RecursionError):
        raise ProtocolError("Invalid bounded JSON object.") from None
    if not isinstance(data,dict):
        raise ProtocolError("Expected a JSON object.")
    return data

def _entry(entry,name,endpoint):
    if (not isinstance(entry,dict) or entry.get("name")!=name
            or entry.get("path")!=name or entry.get("origin")!="local"):
        raise ProtocolError("Remote file identity does not match the released basename.")
    refs = entry.get("refs")
    resource = endpoint+"/api/files/local/"+name
    download = endpoint+"/downloads/files/local/"+name
    if (not isinstance(refs,dict) or refs.get("resource")!=resource
            or refs.get("download")!=download):
        raise ProtocolError("Remote references do not match the fixed origin and file.")
    return entry

def validate_upload_response(data,approved,*,endpoint):
    """Offline response validator; passing does not prove atomicity or no reselect."""
    approved = _validate_approved(approved)
    required = {"file","done","effectiveSelect","effectivePrint"}
    if (not isinstance(data,dict)
            or set(data) not in (required,required|{"folder"})
            or data.get("folder") is not None
            or data["done"] is not True or data["effectiveSelect"] is not False
            or data["effectivePrint"] is not False):
        raise ProtocolError("Upload completion and disabled select/print must be explicit.")
    origin, _, _ = secret.verified_origin(endpoint)
    _entry(data["file"],approved.basename,origin)
    return {"validated_contract":True,"print_released":False,
            "server_atomicity_confirmed":False,"implicit_reselect_excluded":False}

class Client:
    def __init__(self,*,key_file=DEFAULT_KEY_FILE,endpoint=None,timeout=4.0,ca_file=None):
        self.endpoint, self.host, self.port = secret.verified_origin(endpoint)
        if type(timeout) not in (int,float) or not 0<timeout<=10:
            raise ValueError("Timeout must be finite and between 0 and 10 seconds.")
        self.key_file = _key_path(key_file)
        self.timeout = float(timeout)
        self.context = ssl.create_default_context(cafile=ca_file)
        # No insecure switch, hostname override or HTTP fallback.
        self.context.check_hostname = True
        self.context.verify_mode = ssl.CERT_REQUIRED

    def _read(self,path,key,limit,content_types):
        if path not in JSON_PATHS:
            prefix = "/downloads/files/local/"
            if not path.startswith(prefix) or safe_basename(path[len(prefix):])!=path[len(prefix):]:
                raise ProtocolError("Read path is outside the upload preflight allowlist.")
        connection = None
        active_socket = None
        expired = threading.Event()
        started = time.monotonic()
        def abort_at_deadline():
            expired.set()
            # shutdown interrupts an active TLS/header/body read; close alone may not.
            if active_socket is not None:
                try:
                    active_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        guard = threading.Timer(TOTAL_DEADLINE,abort_at_deadline)
        guard.daemon = True
        guard.start()
        try:
            connection = http.client.HTTPSConnection(self.host,self.port,
                                                     timeout=self.timeout,context=self.context)
            connection.request("GET",path,headers={"X-Api-Key":key,
                "X-OctoPrint-Api-Version":"2.0.2","Accept":"application/json, application/octet-stream",
                "Accept-Encoding":"identity","User-Agent":"JoPrint-upload-preflight/1"})
            active_socket = getattr(connection,"sock",None)
            response = connection.getresponse()
            if response.status in (401,403):
                raise AuthenticationRequired("Upload account authentication denied.")
            if response.status!=200:
                raise ProtocolError("Unexpected status; no redirect or retry attempted.")
            if response.getheader("Content-Encoding","identity").lower()!="identity":
                raise ProtocolError("Encoded responses are refused.")
            kind = response.getheader("Content-Type","").split(";")[0].strip().lower()
            if kind not in content_types:
                raise ProtocolError("Unexpected response content type.")
            declared = response.getheader("Content-Length")
            if declared is not None:
                if not re.fullmatch("[0-9]{1,10}",declared) or int(declared)>limit:
                    raise ProtocolError("Invalid or oversized response length.")
                declared = int(declared)
            chunks = []
            size = 0
            while True:
                if expired.is_set() or time.monotonic()-started>=TOTAL_DEADLINE:
                    raise NetworkError("Transfer deadline exceeded; no retry attempted.")
                chunk = response.read1(min(65536,limit+1-size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size>limit:
                    raise ProtocolError("Response exceeds the size limit.")
            if expired.is_set() or time.monotonic()-started>=TOTAL_DEADLINE:
                raise NetworkError("Transfer deadline exceeded; no retry attempted.")
            if declared is not None and declared!=size:
                raise ProtocolError("Incomplete or inconsistent response length.")
            return b"".join(chunks)
        except (OSError,http.client.HTTPException):
            raise NetworkError("Verified HTTPS request failed; no retry or fallback attempted.") from None
        finally:
            guard.cancel()
            if connection is not None:
                connection.close()

    def _get_json(self,path,key):
        if path not in JSON_PATHS:
            raise ProtocolError("Unapproved JSON path.")
        return _json(self._read(path,key,MAX_JSON,{"application/json"}))

    def preflight(self,approved):
        """Explicit read-only operation; upload remains unavailable even on success."""
        approved = _validate_approved(approved)
        key = load_upload_key(self.key_file)
        account = self._get_json("/api/currentuser",key)
        permissions = account.get("permissions")
        if (account.get("name")!=EXPECTED_ACCOUNT or account.get("groups")!=[]
                or not isinstance(permissions,list)
                or any(not isinstance(p,str) for p in permissions)
                or len(permissions)!=len(REQUIRED_PERMISSIONS)
                or set(permissions)!=REQUIRED_PERMISSIONS):
            raise PrivilegeError("Expected JoPrint Upload with exactly FILES_UPLOAD, FILES_LIST, FILES_DOWNLOAD and no groups.")
        storage = self._get_json("/api/files/local?force=true&recursive=false",key)
        caps = storage.get("capabilities")
        files = storage.get("files")
        if (storage.get("key")!="local" or not isinstance(caps,dict)
                or caps.get("read_file") is not True or caps.get("write_file") is not True
                or not isinstance(files,list)):
            raise ProtocolError("Local storage listing/capabilities are invalid.")
        matches = []
        seen = set()
        for entry in files:
            if not isinstance(entry,dict) or not isinstance(entry.get("name"),str):
                raise ProtocolError("Malformed storage entry.")
            name = entry["name"]
            if name in seen:
                raise ProtocolError("Duplicate storage basename.")
            seen.add(name)
            if name==approved.basename:
                matches.append(_entry(entry,approved.basename,self.endpoint))
        result = {"upload_allowed":False,"print_released":False,
                  "remote_exists":bool(matches),"remote_sha256_matches":None,
                  "blocker":"atomic_create_unavailable"}
        if matches:
            size = matches[0].get("size")
            if type(size) is not int or size!=len(approved.data):
                raise IntegrityError("Existing remote file size differs; no transfer allowed.")
            raw = self._read("/downloads/files/local/"+approved.basename,key,
                             len(approved.data),{"application/octet-stream","text/plain"})
            if hashlib.sha256(raw).hexdigest()!=approved.sha256:
                raise IntegrityError("Existing remote SHA256 differs; no transfer allowed.")
            result.update(remote_sha256_matches=True,blocker="file_exists")
        return result

    def upload(self,approved):
        # Stock 2.0.2 checks noOverwrite before add_file(allow_overwrite=True) and
        # can implicitly reselect. No local flag or permission name repairs this.
        raise AtomicCreateUnavailable("Stock OctoPrint 2.0.2 lacks verified atomic create-only/no-reselect protection. No key loaded and no request sent.")

def _release_record(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ReleaseError("Symlink release record paths are refused.")
    try:
        fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=MAX_JSON:
                raise ReleaseError("Invalid bounded regular one-file release record.")
            raw = os.read(fd,MAX_JSON+1)
            after = os.fstat(fd)
            if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns) != (
                    after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                raise ReleaseError("Release record changed during verification.")
        finally:
            os.close(fd)
    except OSError:
        raise ReleaseError("Cannot read the one-file release record.") from None
    if len(raw)>MAX_JSON or len(raw)!=before.st_size:
        raise ReleaseError("Invalid release record size.")
    return _json(raw)

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",nargs="?",choices=("capabilities","configure-key","check-file","preflight","upload"),
                        default="capabilities")
    parser.add_argument("--file",type=Path)
    parser.add_argument("--release",type=Path)
    parser.add_argument("--ca-file",type=Path)
    parser.add_argument("--endpoint", help="explicit trusted HTTPS origin")
    args = parser.parse_args(argv)
    try:
        if args.action=="capabilities":
            result = {"upload_available":False,"blocker":"atomic_create_unavailable",
                      "print_released":False,"network_requests":0}
        elif args.action=="configure-key":
            if not sys.stdin.isatty() or not sys.stderr.isatty():
                raise UnsafeSecret("Key import requires a local masked interactive terminal.")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error",getpass.GetPassWarning)
                    value = getpass.getpass("JoPrint Upload application key (hidden): ")
            except getpass.GetPassWarning:
                raise UnsafeSecret("Masked input unavailable; import aborted.") from None
            install_upload_key(value)
            result = {"configured":True,"network_requests":0,"print_released":False}
        else:
            if args.file is None or args.release is None:
                raise ReleaseError("Both --file and an explicit --release record are required.")
            approved = approve_file(args.file,_release_record(args.release))
            if args.action=="check-file":
                request = prepare_request(approved)
                result = {"file_verified":True,"basename":approved.basename,
                          "sha256":approved.sha256,"bytes":len(approved.data),
                          "multipart_prepared":True,"upload_available":request.executable,
                          "network_requests":0,"print_released":False}
            elif args.action=="upload":
                raise AtomicCreateUnavailable("Stock OctoPrint atomic create-only/no-reselect protection is unverified. No key loaded and no request sent.")
            else:
                result = Client(endpoint=args.endpoint, ca_file=args.ca_file).preflight(approved)
        print(json.dumps(result,ensure_ascii=True,allow_nan=False))
        return 0
    except (UploadError,secret.ClientError) as error:
        print(json.dumps({"error":error.code,"message":str(error),"print_released":False}))
        return 2
    except (OSError,ValueError,EOFError):
        print(json.dumps({"error":"local_setup_error","print_released":False}))
        return 2

if __name__=="__main__":
    raise SystemExit(main())
