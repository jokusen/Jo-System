"""Confined native Antigravity transport; no queue, new service or grant.

One temporary relay reuses the existing runner tunnel pool. The only persisted
state is a dedicated provider-owned HOME, initialized by the local operator.
The model never receives GitHub credentials or the host's normal HOME.
"""
from contextlib import contextmanager
import hashlib
import ipaddress
import os
from pathlib import Path
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading

from ops.runner.isolation import TunnelPool, HandoffServer

# Prior successful native operation observed the first two exact hostnames;
# the remaining hosts are Google's documented native OAuth/OIDC endpoints.
HOSTS = frozenset({"daily-cloudcode-pa.googleapis.com",
                   "jetski-webchannel.googleapis.com",
                   "oauth2.googleapis.com", "accounts.google.com",
                   "openidconnect.googleapis.com", "www.googleapis.com"})


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def authority(line, *, hosts=HOSTS):
    parts = line.split()
    need(len(parts) == 3 and parts[0] == b"CONNECT"
         and parts[2] == b"HTTP/1.1", "CONNECT_ONLY")
    try:
        host, port = parts[1].decode("ascii").split(":")
    except (UnicodeError, ValueError):
        raise ValueError("DESTINATION_INVALID") from None
    need(host in hosts and port == "443", "EGRESS_DENIED")
    return host


def destination(host, *, hosts=HOSTS):
    need(host in hosts, "EGRESS_DENIED")
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    need(addresses and all(ipaddress.ip_address(a[4][0]).is_global
                           for a in addresses), "NONPUBLIC_DESTINATION")
    return addresses[0]


@contextmanager
def relay(directory, *, hosts=HOSTS):
    pool = TunnelPool(limit=16, ttl=3600)
    slots = threading.BoundedSemaphore(16)
    observations = {"allowed": 0, "denied": 0}
    lock = threading.Lock()
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            if not slots.acquire(blocking=False):
                return
            upstream = None
            try:
                self.request.settimeout(8)
                raw = b""
                while not raw.endswith(b"\r\n\r\n"):
                    block = self.request.recv(1)
                    need(block and len(raw) < 4096, "HEADER_LIMIT")
                    raw += block
                host = authority(raw.split(b"\r\n", 1)[0],hosts=hosts)
                family, typ, proto, _, addr = destination(host,hosts=hosts)
                upstream = socket.socket(family, typ, proto)
                upstream.settimeout(8)
                upstream.connect(addr)  # numeric, previously validated; no DNS rebinding
                self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                pool.add(self.request, upstream)
                with lock:
                    observations["allowed"] += 1
            except (OSError, ValueError):
                with lock:
                    observations["denied"] += 1
                try:
                    self.request.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                except OSError:
                    pass
            finally:
                if upstream is not None:
                    upstream.close()
                slots.release()
    class Server(HandoffServer, socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
        request_queue_size = 16
    target = directory / "relay.sock"
    try:
        with Server(str(target), Handler) as server:
            target.chmod(0o600)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield observations
            finally:
                server.shutdown()
                thread.join()
    finally:
        pool.close()


def private_directory(path):
    path = Path(path)
    need(path.is_absolute() and path.resolve() == path, "STATE_PATH")
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
         and info.st_mode & 0o077 == 0, "STATE_NOT_PRIVATE")
    return path


def verify_binary(path, pin):
    path = Path(path)
    need(path.is_absolute() and path.name == "agy" and path.resolve() == path,
         "BINARY_PATH")
    info = path.lstat()
    need(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.getuid())
         and not info.st_mode & 0o022 and info.st_nlink == 1, "BINARY_CUSTODY")
    with path.open("rb") as stream:
        need(hashlib.file_digest(stream, "sha256").hexdigest() == pin, "BINARY_CHANGED")
    return path


# This trusted driver executes inside the new namespaces, before the CLI.
# The same checks and restricted relay apply to login and quota checks.
DRIVER = r"""
import errno, os, pathlib, socket, subprocess, sys, time
def check(ok, reason):
    if not ok: raise RuntimeError(reason)
outer, host_home, op = sys.argv[1:4]
check(os.readlink('/proc/self/ns/net') != outer, 'NETWORK_NAMESPACE')
check(int(next(s.split()[1] for s in open('/proc/self/status')
               if s.startswith('CapEff:')),16)==0, 'CAPABILITIES')
check(not pathlib.Path(host_home).exists(), 'HOST_HOME_VISIBLE')
check(not any(pathlib.Path(p).exists() for p in
          ('/root','/run','/dev/sda','/dev/dri')), 'HOST_PATH_VISIBLE')
check(os.environ['HOME']=='/home/provider', 'HOME')
check(not any(k in os.environ for k in ('GH_TOKEN','GITHUB_TOKEN',
      'GOOGLE_API_KEY','GEMINI_API_KEY','SSH_AUTH_SOCK','DBUS_SESSION_BUS_ADDRESS')), 'CREDENTIAL_ENV')
with socket.socket() as sock:
    sock.settimeout(1)
    try: sock.connect(('192.0.2.1',443))
    except OSError as exc:
        check(exc.errno in (errno.ENETUNREACH,errno.EHOSTUNREACH,
              errno.EPERM,errno.EACCES,errno.EADDRNOTAVAIL,errno.ECONNREFUSED), 'DIRECT_NETWORK_UNCERTAIN')
    else: raise RuntimeError('DIRECT_NETWORK_ALLOWED')
proxy=subprocess.Popen(['/usr/bin/socat','TCP4-LISTEN:3128,bind=127.0.0.1,reuseaddr,fork',
                         'UNIX-CONNECT:/egress/relay.sock'],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def connect(host):
    with socket.create_connection(('127.0.0.1',3128),timeout=10) as sock:
        sock.sendall(('CONNECT '+host+':443 HTTP/1.1\r\nHost: '+host+'\r\n\r\n').encode())
        data=b''
        while not data.endswith(b'\r\n\r\n'):
            chunk=sock.recv(1)
            check(chunk and len(data)<4096,'PROXY_RESPONSE')
            data+=chunk
        return data.split(b'\r\n',1)[0]
try:
    for _ in range(50):
        try:
            with socket.create_connection(('127.0.0.1',3128),timeout=.1): pass
            break
        except OSError:
            time.sleep(.1)
    else: raise RuntimeError('PROXY_UNAVAILABLE')
    check(connect('example.com').startswith(b'HTTP/1.1 403'), 'PROXY_DENIAL')
    if op=='probe':
        check(connect('oauth2.googleapis.com').startswith(b'HTTP/1.1 200'), 'GOOGLE_EGRESS')
        subprocess.run(['/agy','--version'],check=True)
        print('NATIVE_ISOLATION_AND_EGRESS_PASS_NO_AUTH_NO_MODEL',flush=True)
    else:
        check(op in ('login','status','usage','generate'), 'OPERATION')
        os.environ.update(HTTPS_PROXY='http://127.0.0.1:3128',
                          HTTP_PROXY='http://127.0.0.1:3128',
                          https_proxy='http://127.0.0.1:3128',
                          http_proxy='http://127.0.0.1:3128',NO_PROXY='',no_proxy='')
        result=subprocess.run(['/agy',*sys.argv[4:]],check=False)
        sys.exit(result.returncode)
finally:
    proxy.terminate()
    proxy.wait(timeout=5)
"""


def command(binary, state, relay_dir, op, args, *, request=None):
    allowed = {"probe": [], "login": ["login", "--no-browser"],
               "status": ["login", "--status"], "usage": ["usage"]}
    if op == "generate":
        # Only the owner's reconstructed typed request may supply model
        # input. The public CLI deliberately has no generation operation.
        from antigravity_provider import argv
        need(request is not None and args == argv(request, Path("/agy"))[1:],
             "GENERATION_REQUEST_MISMATCH")
    else:
        need(request is None and op in allowed and args == allowed[op], "OPERATION")
    return ["/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--disable-userns",
            "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--ro-bind", "/etc/ssl/certs", "/etc/ssl/certs",
            "--bind", str(state), "/home/provider",
            "--ro-bind", str(relay_dir), "/egress",
            "--ro-bind", str(binary), "/agy", "--remount-ro", "/", "--chdir", "/tmp",
            "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
            "--setenv", "HOME", "/home/provider", "--setenv", "USER", "provider",
            "--setenv", "LANG", "C.UTF-8",
            "/usr/bin/python3", "-ISB", "-c", DRIVER,
            os.readlink("/proc/self/ns/net"), str(Path.home()), op, *args]


def invoke(binary, pin, state, op):
    """Fixed authentication and runtime qualification, no model operation."""
    binary = verify_binary(binary, pin)
    state = private_directory(state)
    args = {"probe": [], "login": ["login", "--no-browser"],
            "status": ["login", "--status"], "usage": ["usage"]}
    need(op in args, "OPERATION")
    with tempfile.TemporaryDirectory(prefix="agy-relay-") as directory:
        root = private_directory(Path(directory))
        with relay(root):
            argv = command(binary, state, root, op, args[op])
            if op == "login":
                need(sys.stdin.isatty() and sys.stdout.isatty(), "LOCAL_TERMINAL_REQUIRED")
                return subprocess.run(argv, env={}, check=False).returncode
            return subprocess.run(argv, env={}, stdin=subprocess.DEVNULL,
                                  capture_output=True, check=False, timeout=60)


def generate(binary, pin, state, request):
    """Owner-only call for an already admitted, exact test request.

    Caller must consume its independent execution authority before invoking.
    Reuses the same isolated native transport and fixed no-tools/credits-off
    argv. No user/issue supplied CLI options, no standalone generation CLI.
    """
    import antigravity_provider as provider
    from ops.local_ai.bounded_capture import capture
    binary = verify_binary(binary, pin)
    state = private_directory(state)
    args = provider.argv(request, Path("/agy"))[1:]
    with tempfile.TemporaryDirectory(prefix="agy-relay-") as directory:
        root = private_directory(Path(directory))
        with relay(root):
            argv = command(binary, state, root, "generate", args, request=request)
            with subprocess.Popen(argv, env={}, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                result = capture(proc, stop=proc.kill, observe=lambda: None,
                                 wall_seconds=600, stdout_limit=8192, stderr_limit=65536)
    need(result["reason"] == "COMPLETED", "NATIVE_CAPTURE_UNCERTAIN")
    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("operation", choices=("probe", "login", "status", "usage"))
    a = parser.parse_args()
    if a.operation == "login":
        need(sys.stdin.isatty() and sys.stdout.isatty(), "LOCAL_TERMINAL_REQUIRED")
        need(input("Isolated Antigravity OAuth login, no model call. Continue [J]? ")=="J",
             "OPERATOR_DECLINED")
        if not a.state.exists():
            a.state.mkdir(mode=0o700)
        return invoke(a.binary, a.sha256, a.state, "login")
    result = invoke(a.binary, a.sha256, a.state, a.operation)
    if a.operation == "probe":
        sys.stdout.buffer.write(result.stdout)
        sys.stderr.buffer.write(result.stderr)
    else:
        # Never print account identities or raw auth responses to logs.
        print("NATIVE_"+a.operation.upper()+"_EXIT",result.returncode)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
