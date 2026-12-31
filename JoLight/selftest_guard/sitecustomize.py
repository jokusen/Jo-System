"""Fail-closed hardware/network guard for JoLight's acceptance self-test.

Imported automatically through PYTHONPATH/sitecustomize for every child Python
process. Socket constructors return inert Python objects: no native socket is
created, and every operation capable of network I/O is denied.
"""
from __future__ import annotations

import os

if os.environ.get("JOLIGHT_SELFTEST_HARDWARE_GUARD") == "1":
    import _socket
    import socket

    # Preserve only capability booleans, never the original native socket type.
    # Some stdlib modules use hasattr(socket.socket, ...) for platform feature
    # detection. Adding Unix-only methods on Windows can therefore break Python
    # itself (notably asyncio on Python 3.14).
    _OPTIONAL_SOCKET_METHODS = {
        name: hasattr(socket.socket, name)
        for name in ("recvmsg", "recvmsg_into", "sendmsg", "sendmsg_afalg", "sendfile")
    }

    def _blocked(operation: str):
        def deny(*args, **kwargs):
            raise RuntimeError(
                f"hardware-free self-test blocked {operation}; real network/hardware access is forbidden"
            )
        return deny

    class _SocketBoundary:
        """Inert base so ``socket.__base__`` cannot expose the native type."""

        bind = _blocked("socket.bind")
        connect = _blocked("socket.connect")
        connect_ex = _blocked("socket.connect_ex")
        listen = _blocked("socket.listen")
        accept = _blocked("socket.accept")
        recv = _blocked("socket.recv")
        recv_into = _blocked("socket.recv_into")
        recvfrom = _blocked("socket.recvfrom")
        recvfrom_into = _blocked("socket.recvfrom_into")
        send = _blocked("socket.send")
        sendall = _blocked("socket.sendall")
        sendto = _blocked("socket.sendto")

        def __init__(self, family=socket.AF_INET, type=socket.SOCK_STREAM, proto=0, fileno=None):
            if fileno is not None:
                raise RuntimeError("hardware-free self-test blocked socket construction from a file descriptor")
            self.family = family
            self.type = type
            self.proto = proto
            self._closed = False

        def close(self):
            self._closed = True

        def detach(self):
            raise RuntimeError("hardware-free self-test blocked socket.detach")

        def fileno(self):
            return -1

        def setsockopt(self, *args, **kwargs):
            # Retained only for inert constructor/configuration coverage.
            return None

        def setblocking(self, *args, **kwargs):
            return None

        def settimeout(self, *args, **kwargs):
            return None

        def gettimeout(self):
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    # Match the platform's original socket API surface while making every
    # optional I/O method fail closed. This prevents capability probes in the
    # stdlib from taking Unix-only paths on Windows.
    for _name, _present in _OPTIONAL_SOCKET_METHODS.items():
        if _present:
            setattr(_SocketBoundary, _name, _blocked(f"socket.{_name}"))

    class GuardedSocket(_SocketBoundary):
        pass

    # Every exported constructor is a pure-Python inert class. Its immediate
    # base is guarded too, so ``_socket.socket.__base__`` cannot recover the
    # original native constructor (the previous subclass-based escape path).
    socket.socket = GuardedSocket
    socket.SocketType = GuardedSocket
    _socket.socket = GuardedSocket
    if hasattr(_socket, "SocketType"):
        _socket.SocketType = GuardedSocket

    socket.create_connection = _blocked("socket.create_connection")
    if hasattr(socket, "create_server"):
        socket.create_server = _blocked("socket.create_server")
    if hasattr(socket, "socketpair"):
        socket.socketpair = _blocked("socket.socketpair")
    if hasattr(_socket, "socketpair"):
        _socket.socketpair = _blocked("_socket.socketpair")
    if hasattr(socket, "fromfd"):
        socket.fromfd = _blocked("socket.fromfd")
    if hasattr(socket, "fromshare"):
        socket.fromshare = _blocked("socket.fromshare")
    if hasattr(socket, "send_fds"):
        socket.send_fds = _blocked("socket.send_fds")

    # Resolver calls can emit DNS traffic without constructing a Python socket.
    # Block both the public wrappers and low-level aliases before any test code
    # can resolve a hostname.
    for _module, _prefix in ((socket, "socket"), (_socket, "_socket")):
        for _name in (
            "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
            "getnameinfo",
        ):
            if hasattr(_module, _name):
                setattr(_module, _name, _blocked(f"{_prefix}.{_name}"))
    if hasattr(socket, "getfqdn"):
        socket.getfqdn = _blocked("socket.getfqdn")

    try:
        import cv2  # type: ignore

        class BlockedVideoCapture:
            def __init__(self, *args, **kwargs):
                raise RuntimeError(
                    "hardware-free self-test blocked cv2.VideoCapture; real camera access is forbidden"
                )

        cv2.VideoCapture = BlockedVideoCapture  # type: ignore[attr-defined]
    except ImportError:
        pass

    try:
        import serial  # type: ignore

        class BlockedSerial(serial.Serial):  # type: ignore[misc]
            def open(self):
                raise RuntimeError(
                    "hardware-free self-test blocked serial.Serial.open; real serial hardware access is forbidden"
                )

        serial.Serial = BlockedSerial  # type: ignore[attr-defined]
    except ImportError:
        pass
