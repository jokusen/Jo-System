"""Private JoControl queue ingress. Only the JoTasks owner process writes SQLite."""
import json
import os
import re
import socket
import socketserver
import stat
import struct
from pathlib import Path

DATA = Path(os.environ.get("JOTASKS_DATA", Path.home() / ".local/share/jotasks-reference"))
DB = DATA / "jobs.sqlite3"
SOCKET = DATA / "control.sock"
WORKER_SOCKET = DATA / "worker-control.sock"
# Fixed read-only diagnostic types. CPU test admission remains a separate gate.
# Only already-reviewed immutable workflow kinds; JoTasks is the sole DB writer.
# No arbitrary command, Git, GPU/CPU test or rescue input via JoControl.
WORKFLOW_KINDS = frozenset((
    "safe_system_overview_v1",
    "safe_service_health_v1",
    "safe_root_capacity_v1",
))
KINDS = frozenset(("system", "services", "disks")) | WORKFLOW_KINDS
SOFTWARE_KIND = 'software_acceptance_v1'


def validate_queue(msg):
    """Validate the complete request before any forwarding or database write."""
    if not isinstance(msg, dict) or set(msg) != {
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
    if msg['kind'] == SOFTWARE_KIND and (msg['repeat_seconds'] != 0 or msg['title'] != ''):
        raise ValueError('Software-Abnahme erlaubt nur feste einmalige Vorlage')
    if type(msg["request_id"]) is not str or not re.fullmatch("[0-9a-f]{32}", msg["request_id"]):
        raise ValueError("Auftragskennung")


def enqueue(msg, add=None):
    validate_queue(msg)
    sender = add if add is not None else forward
    return sender(msg["kind"], msg["title"], msg["priority"], msg["repeat_seconds"],
                  origin="jocontrol", source_ref="jocontrol:" + msg["request_id"])


def forward(kind, title, priority, repeat_seconds, *, origin, source_ref):
    """Sidecar does not open SQLite: forward one validated request to the worker."""
    if origin != "jocontrol" or not source_ref.startswith("jocontrol:"):
        raise RuntimeError("Unzulässiger Auftrag")
    if WORKER_SOCKET.is_symlink():
        raise RuntimeError("Worker-Socket nicht vertrauenswürdig")
    msg = dict(action="queue", kind=kind, title=title, priority=priority,
               repeat_seconds=repeat_seconds, request_id=source_ref[len("jocontrol:"):])
    payload = json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"
    if len(payload) > 1024:
        raise RuntimeError("Auftrag zu groß")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(3)
            connection.connect(str(WORKER_SOCKET))
            connection.sendall(payload)
            with connection.makefile("rb") as stream:
                data = stream.readline(1025)
        if not data or len(data) > 1024 or not data.endswith(b"\n"):
            raise RuntimeError("Ungültige Worker-Antwort")
        reply = json.loads(data)
        if (not isinstance(reply, dict) or reply.get("ok") is not True
                or type(reply.get("id")) is not int or reply["id"] < 1):
            raise RuntimeError("Worker hat Auftrag abgelehnt")
        return reply["id"]
    except (OSError, ValueError, UnicodeError) as exc:
        raise RuntimeError("JoTasks-Worker nicht erreichbar") from exc


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            raw = self.rfile.readline(1025)
            if len(raw) > 1024 or not raw.endswith(b"\n"):
                raise ValueError("Größe")
            msg = json.loads(raw)
            if isinstance(msg, dict) and msg.get("action") == "project_development":
                from routine_policy import decode

                size = struct.calcsize("3i")
                credentials = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size)
                _, uid, _ = struct.unpack("3i", credentials)
                handler = self.server.project_development
                if handler is None or uid != os.geteuid():
                    raise ValueError("Lokaler Programmzugang nicht verfügbar")
                result = handler(decode(raw))
                answer = {"ok": True, "result": result}
            else:
                job_id = enqueue(msg, add=self.server.submit)
                answer = {"ok": True, "id": job_id}
        except (ValueError, UnicodeError, TypeError):
            answer = {"ok": False, "error": "Auftrag ungültig"}
        except Exception:
            answer = {"ok": False, "error": "Dienst derzeit nicht verfügbar"}
        self.wfile.write(json.dumps(answer).encode("utf-8") + b"\n")


class OwnerSocketServer(socketserver.ThreadingUnixStreamServer):
    # Keep the existing owner socket responsive to short concurrent submissions.
    request_queue_size = 16


def open_server(*, worker=False, submit=None, project_development=None):
    """Create a private socket, rejecting another live owner or foreign path."""
    if worker:
        if submit is None:
            raise ValueError("JoTasks-Writer fehlt")
        path = WORKER_SOCKET
    else:
        if not DB.is_file() or DB.is_symlink():
            raise RuntimeError("JoTasks-Datenbank fehlt")
        if submit is not None or project_development is not None:
            raise ValueError("Sidecar darf keinen DB-Writer besitzen")
        path = SOCKET
        submit = forward
    if path.is_symlink():
        raise RuntimeError("Socket-Symlink")
    if path.exists():
        info = path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise RuntimeError("Fremder Socket-Pfad")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as active:
                active.settimeout(0.5)
                active.connect(str(path))
        except ConnectionRefusedError:
            path.unlink()  # Only a verified stale, same-owner Unix socket.
        else:
            raise RuntimeError("Socket bereits belegt")
    mask = os.umask(0o077)
    try:
        server_type = OwnerSocketServer if worker else socketserver.ThreadingUnixStreamServer
        server = server_type(str(path), Handler)
    finally:
        os.umask(mask)
    server.daemon_threads = True
    server.submit = submit
    server.project_development = project_development
    os.chmod(path, 0o600)
    server.socket_inode = path.lstat().st_ino
    server.socket_path = path
    return server


def close_server(server):
    server.server_close()
    path = server.socket_path
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid() and info.st_ino == server.socket_inode:
        path.unlink()


def serve():
    """Compatibility entry point for the existing JoControl sidecar service."""
    with_server = open_server()
    try:
        print("JoTasks private queue proxy active", flush=True)
        with_server.serve_forever(poll_interval=0.5)
    finally:
        close_server(with_server)


if __name__ == "__main__":
    serve()
