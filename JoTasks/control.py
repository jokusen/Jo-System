"""Existing JoControl queue ingress, with an explicit private socket root.

Only a caller-supplied existing owner callback may mutate the authoritative
queue. No SQLite writer, default production folder, automatic service startup
or arbitrary project-development action is implemented here.
"""
from __future__ import annotations

import json
import os
import re
import socket
import socketserver
import stat
import struct
import threading
from pathlib import Path

from .jocontrol_workflow import WORKFLOW_KINDS as _FIXED_WORKFLOW_KINDS

WORKFLOW_KINDS = frozenset(_FIXED_WORKFLOW_KINDS)
KINDS = frozenset(("system", "services", "disks")) | WORKFLOW_KINDS
SOFTWARE_KIND = "software_acceptance_v1"
MAX_WIRE = 1024


def _unique_pairs(pairs):
    value = {}
    for key,item in pairs:
        if key in value:
            raise ValueError("Duplicate field")
        value[key] = item
    return value


def _invalid_constant(_):
    raise ValueError("Invalid JSON constant")


def decode(raw):
    if isinstance(raw,bytes):
        raw=raw.decode("utf-8")
    return json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)


def validate_queue(msg):
    """Validate the complete request before forwarding or owner callback."""
    if type(msg) is not dict or set(msg) != {
        "action", "kind", "title", "priority", "repeat_seconds", "request_id"
    }:
        raise ValueError("Auftragsformat")
    if msg["action"] != "queue" or type(msg["kind"]) is not str or msg["kind"] not in KINDS | {SOFTWARE_KIND}:
        raise ValueError("Auftragstyp nicht freigegeben")
    if type(msg["title"]) is not str or len(msg["title"]) > 80 or any(
        ord(c) < 32 or ord(c) == 127 for c in msg["title"]
    ):
        raise ValueError("Titel")
    msg["title"].encode("utf-8")  # Reject unpaired surrogates consistently.
    if type(msg["priority"]) is not int or msg["priority"] not in (30, 50, 70):
        raise ValueError("Priorität")
    if type(msg["repeat_seconds"]) is not int or msg["repeat_seconds"] not in (0, 86400):
        raise ValueError("Zeitplan")
    if msg["kind"] in WORKFLOW_KINDS and msg["repeat_seconds"] != 0:
        raise ValueError("Workflows sind nur einmalig zulässig")
    if msg["kind"] == SOFTWARE_KIND and (msg["repeat_seconds"] != 0 or msg["title"] != ""):
        raise ValueError("Software-Abnahme erlaubt nur feste einmalige Vorlage")
    if type(msg["request_id"]) is not str or not re.fullmatch("[0-9a-f]{32}", msg["request_id"]):
        raise ValueError("Auftragskennung")


def encode_queue_message(msg):
    """Same validated contract on the wire, without ASCII surrogate expansion."""
    validate_queue(msg)
    payload=json.dumps(msg,separators=(",",":"),ensure_ascii=False).encode("utf-8")+b"\n"
    if len(payload)>MAX_WIRE:
        raise ValueError("Auftrag zu groß")
    return payload


def enqueue(msg, add=None):
    validate_queue(msg)
    if not callable(add):
        raise ValueError("Expliziter JoTasks-Owner erforderlich")
    return add(msg["kind"],msg["title"],msg["priority"],msg["repeat_seconds"],
               origin="jocontrol",source_ref="jocontrol:"+msg["request_id"])


def _require_peer_support():
    if not (hasattr(socket,"AF_UNIX") and hasattr(socket,"SO_PEERCRED") and hasattr(os,"geteuid")
            and hasattr(socketserver,"ThreadingUnixStreamServer")):
        raise RuntimeError("Linux Unix-Socket mit Peer-UID erforderlich")


def _peer_is_owner(connection):
    size=struct.calcsize("3i")
    credentials=connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,size)
    _,uid,_=struct.unpack("3i",credentials)
    return uid==os.geteuid()


def _root_identity(path):
    _require_peer_support()
    info=path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid()
            or info.st_mode & 0o077):
        raise ValueError("Private directory owned by the current user required")
    return info.st_dev,info.st_ino


def _socket_identity(path):
    info=path.lstat()
    if (not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.geteuid()
            or stat.S_IMODE(info.st_mode)!=0o600):
        raise ValueError("Untrusted local socket")
    return info.st_dev,info.st_ino


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            if not _peer_is_owner(self.request):
                raise ValueError("Local peer not admitted")
            raw=self.rfile.readline(MAX_WIRE+1)
            if not raw or len(raw)>MAX_WIRE or not raw.endswith(b"\n"):
                raise ValueError("Auftragsgröße")
            msg=decode(raw)
            # The public ingress exposes only the original bounded queue form.
            # A local project-development handler is not a public queue action.
            # The single existing owner callback remains the authority.
            with self.server.submit_lock:
                job_id=enqueue(msg,self.server.submit)
            if type(job_id) is not int or job_id<1:
                raise ValueError("Ungültige Owner-Quittung")
            answer={"ok":True,"id":job_id}
        except (ValueError,UnicodeError,TypeError,RecursionError):
            answer={"ok":False,"error":"Auftrag ungültig"}
        except Exception:
            answer={"ok":False,"error":"Dienst derzeit nicht verfügbar"}
        try:
            self.wfile.write(json.dumps(answer).encode("utf-8")+b"\n")
        except OSError:
            pass


if hasattr(socketserver,"ThreadingUnixStreamServer"):
    class OwnerSocketServer(socketserver.ThreadingUnixStreamServer):
        request_queue_size=16
        daemon_threads=True
else:
    OwnerSocketServer=None  # Pure queue contracts remain importable on Windows.


class QueueEndpoint:
    """Original sidecar/worker transport, bound to an explicit existing root.

    The caller owns lifecycle and supplies the existing sole owner for the
    worker. No process-wide environment lookup, DB access or service startup.
    Existing paths, including stale sockets, are not automatically removed.
    """
    def __init__(self, data_dir: str | Path):
        root=Path(data_dir)
        self._root_id=_root_identity(root)
        self.root=root.resolve(strict=True)
        self.socket_path=self.root/"control.sock"
        self.worker_path=self.root/"worker-control.sock"

    def _check_root(self):
        if _root_identity(self.root)!=self._root_id:
            raise ValueError("Private directory changed")

    def forward(self,kind,title,priority,repeat_seconds,*,origin,source_ref):
        """Forward a complete validated form to the same user's worker."""
        if origin!="jocontrol" or type(source_ref) is not str or not source_ref.startswith("jocontrol:"):
            raise ValueError("Unzulässiger Auftrag")
        msg=dict(action="queue",kind=kind,title=title,priority=priority,
                 repeat_seconds=repeat_seconds,request_id=source_ref[len("jocontrol:"):])
        payload=encode_queue_message(msg)
        try:
            self._check_root()
            identity=_socket_identity(self.worker_path)
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
                connection.settimeout(3)
                connection.connect(str(self.worker_path))
                if not _peer_is_owner(connection) or _socket_identity(self.worker_path)!=identity:
                    raise ValueError("Worker identity changed")
                connection.sendall(payload)
                with connection.makefile("rb") as stream:
                    data=stream.readline(MAX_WIRE+1)
            if not data or len(data)>MAX_WIRE or not data.endswith(b"\n"):
                raise ValueError("Ungültige Worker-Antwort")
            reply=decode(data)
            if (type(reply) is not dict or set(reply)!={"ok","id"} or reply["ok"] is not True
                    or type(reply["id"]) is not int or reply["id"]<1):
                raise ValueError("Worker hat Auftrag abgelehnt")
            return reply["id"]
        except (OSError,ValueError,UnicodeError,RecursionError) as exc:
            raise RuntimeError("JoTasks-Worker nicht erreichbar oder Ergebnis nicht bestätigt") from exc

    def open_server(self,*,worker=False,submit=None):
        self._check_root()
        if type(worker) is not bool:
            raise ValueError("Invalid server role")
        if worker:
            if not callable(submit):
                raise ValueError("JoTasks-Owner fehlt")
            path=self.worker_path
        else:
            if submit is not None:
                raise ValueError("Sidecar darf keinen DB-Writer besitzen")
            path=self.socket_path
            submit=self.forward
        if path.exists() or path.is_symlink():
            raise ValueError("Socket-Pfad bereits vorhanden")
        # Private parent excludes other local UIDs during bind/chmod.
        server=OwnerSocketServer(str(path),Handler)
        try:
            os.chmod(path,0o600)
            server.socket_identity=_socket_identity(path)
            server.socket_path=path
            server.root_identity=self._root_id
            server.submit=submit
            server.submit_lock=threading.Lock()
        except BaseException:
            server.server_close()
            # If setup failed we cannot attest the path; do not remove it.
            raise
        return server

    @staticmethod
    def close_server(server):
        server.server_close()
        path=server.socket_path
        try:
            if (_root_identity(path.parent)==server.root_identity
                    and _socket_identity(path)==server.socket_identity):
                path.unlink()
        except (FileNotFoundError,ValueError):
            pass
