"""Submit one typed project job through the existing JoTasks worker socket."""
import json
import os
import re
import socket
import stat
import struct

import control
from routine_policy import decode
from project_development import PROJECT, REQUEST
from project_test_suite import known_candidate

PATH = "/api/development/projects/queue"
CREDENTIAL = "project-remote-submit.key"
LIMIT = 512


def trusted_submission_key(directory, name=CREDENTIAL):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    parent = directory.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
        raise OSError("configuration path")
    with os.fdopen(os.open(directory / name, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size != 65):
            raise OSError("configuration file")
        key = stream.read(66)
    if not re.fullmatch(rb"[0-9a-f]{64}\n", key):
        raise OSError("configuration format")
    return key[:-1].decode("ascii")


def owner_request(directory, credential_file, request, *, response_limit=1024):
    key = trusted_submission_key(directory, credential_file)
    path = control.WORKER_SOCKET
    info = path.lstat()
    if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise OSError("foreign worker")
    payload = json.dumps({"action":"project_development", "credential":key, "request":request},
                         separators=(",", ":")).encode() + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as link:
        link.settimeout(3)
        link.connect(str(path))
        peer = link.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        if struct.unpack("3i", peer)[1] != os.geteuid() or not os.path.samestat(info, path.lstat()):
            raise OSError("worker identity")
        link.sendall(payload)
        with link.makefile("rb") as stream:
            message = stream.readline(response_limit + 1)
    if not message.endswith(b"\n") or len(message) > response_limit:
        raise OSError("worker response")
    reply = decode(message)
    if reply == {"ok":False,"error":"Auftrag ungültig"}:
        return None
    if type(reply) is not dict or reply.keys() != {"ok", "result"} or reply["ok"] is not True:
        raise OSError("worker unavailable")
    return reply["result"]


def submit(directory, request):
    result = owner_request(directory, CREDENTIAL, {**request, "op": "queue"})
    if result is None:
        return None
    if (type(result) is not dict or result.keys() != {"job_id"} or type(result["job_id"]) is not int
            or result["job_id"] < 1):
        raise OSError("worker unavailable")
    return result["job_id"]


def post(handler, directory, allowed):
    # Early failures never reuse a connection whose request body was unread.
    handler.close_connection = True
    if handler.path != PATH or len(handler.headers.get_all("Host", [])) != 1 \
            or len(handler.headers.get_all("Origin", [])) != 1 or not handler.check_origin():
        return 403, {"ok":False,"error":"Ursprungsschutz"}
    if not handler.authorized():
        return 401, {"ok":False,"error":"Anmeldung erforderlich"}
    if handler.headers.get_all("Content-Type", []) != ["application/json"]:
        return 415, {"ok":False,"error":"JSON erforderlich"}
    lengths = handler.headers.get_all("Content-Length", [])
    if (handler.headers.get_all("Transfer-Encoding") or len(lengths) != 1
            or not re.fullmatch(r"[1-9][0-9]{0,2}", lengths[0]) or int(lengths[0]) > LIMIT):
        return 400, {"ok":False,"error":"Auftragsformat"}
    try:
        handler.connection.settimeout(3)
        raw = handler.rfile.read(int(lengths[0]))
        if len(raw) != int(lengths[0]):
            raise ValueError("length")
        data = decode(raw)
        fields = {"project", "request_id"}
        if (type(data) is not dict or data.keys() not in (fields, fields | {"case", "value"})
                or type(data["project"]) is not str or not PROJECT.fullmatch(data["project"])
                or type(data["request_id"]) is not str or not REQUEST.fullmatch(data["request_id"])):
            raise ValueError("schema")
        if "case" in data and not known_candidate(data["case"], data["value"]):
            raise ValueError("test case")
    except (ValueError, UnicodeError, OSError, RecursionError):
        return 400, {"ok":False,"error":"Auftragsformat"}
    if not allowed():
        return 429, {"ok":False,"error":"Bitte später erneut versuchen"}
    try:
        job_id = submit(directory, data)
    except (ValueError, OSError, UnicodeError, RecursionError):
        return 503, {"ok":False,"error":"Projektzugang nicht verfügbar"}
    if job_id is None:
        return 409, {"ok":False,"error":"Projektauftrag abgelehnt"}
    return 201, {"ok":True,"id":job_id}
