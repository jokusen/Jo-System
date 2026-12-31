"""Interactive, login-only SIWC pilot for a local JoTasks installation.

Official public-client OSS flow. No inference, refresh loop, native Codex
credentials, queue submission, API-key fallback or service configuration.
"""
import base64
import contextlib
import dataclasses
import fcntl
import hashlib
import hmac
import http.client
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
import urllib.parse
import uuid
import webbrowser

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
RESOURCE = "https://api.openai.com/v1"
SCOPES = frozenset("openid profile email offline_access resource.invoke chatgpt.tokens.use.direct".split())
MAX_JSON = 256 * 1024
CLIENT = re.compile(r"oaiapp_[A-Za-z0-9_-]{1,200}\Z")


def fail():
    raise ValueError("SIWC_VALIDATION_FAILED")


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail()
        result[key] = value
    return result


def decode(raw):
    if len(raw) > MAX_JSON:
        fail()
    return json.loads(raw, object_pairs_hook=unique)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def valid_host(value):
    try:
        return type(value) is str and value == uuid.UUID(value).urn and uuid.UUID(value).version == 4
    except (ValueError, AttributeError):
        return False


@dataclasses.dataclass
class Attempt:
    host: str
    port: int
    client: str = "dynamic_agent_client"
    state: str = dataclasses.field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    nonce: str = dataclasses.field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    verifier: str = dataclasses.field(default_factory=lambda: secrets.token_urlsafe(64), repr=False)
    expires: float = dataclasses.field(default_factory=lambda: time.monotonic() + 300)
    used: bool = False

    def __post_init__(self):
        if (not valid_host(self.host) or type(self.port) is not int
                or not 1 <= self.port <= 65535 or
                not (self.client == "dynamic_agent_client" or CLIENT.fullmatch(self.client))):
            fail()

    @property
    def redirect(self):
        return f"http://127.0.0.1:{self.port}/auth/callback"

    def url(self):
        data = dict(client_id=self.client, ext_agent_host_id=self.host,
                    response_type="code", redirect_uri=self.redirect,
                    scope=" ".join(sorted(SCOPES)), resource=RESOURCE,
                    state=self.state, nonce=self.nonce, code_challenge_method="S256",
                    code_challenge=b64(hashlib.sha256(self.verifier.encode()).digest()))
        if self.client == "dynamic_agent_client":
            data["agent_name_hint"] = "JoTasks"
        return AUTHORIZE + "?" + urllib.parse.urlencode(data)

    def callback(self, path, host_header):
        if (self.used or time.monotonic() >= self.expires or
                host_header != f"127.0.0.1:{self.port}" or len(path) > 16384):
            fail()
        parsed = urllib.parse.urlsplit(path)
        if parsed.scheme or parsed.netloc or parsed.path != "/auth/callback" or parsed.fragment:
            fail()
        items = unique(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True,
                                              strict_parsing=True, max_num_fields=16))
        state = items.get("state")
        if type(state) is not str or not hmac.compare_digest(state.encode(), self.state.encode()):
            fail()
        self.used = True
        if "error" in items:
            return None
        client = items.get("client_id", self.client)
        code = items.get("code")
        if (not CLIENT.fullmatch(client) or
                (self.client != "dynamic_agent_client" and client != self.client) or
                type(code) is not str or not 1 <= len(code) <= 8192):
            fail()
        return dict(grant_type="authorization_code", client_id=client, code=code,
                    code_verifier=self.verifier, redirect_uri=self.redirect,
                    resource=RESOURCE)


def issuer_json(method, path, form=None):
    # Fixed trusted TLS endpoint. No redirects, no proxy, no token in URL.
    if (method, path) not in {("GET", "/.well-known/openid-configuration"),
                             ("GET", "/.well-known/jwks.json"),
                             ("POST", "/api/accounts/oauth/token")}:
        fail()
    conn = http.client.HTTPSConnection("auth.openai.com", timeout=10)
    try:
        body = urllib.parse.urlencode(form).encode() if form is not None else None
        conn.request(method, path, body=body, headers={
            "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "JoTasks-SIWC/1"})
        response = conn.getresponse()
        if response.status != 200:
            fail()
        return decode(response.read(MAX_JSON + 1))
    finally:
        conn.close()


def validate_id(token, client, nonce, access, *, fetch=issuer_json):
    # Use the maintained OS-provided PyJWT/cryptography implementation.
    import jwt
    metadata = fetch("GET", "/.well-known/openid-configuration")
    if (metadata.get("issuer") != ISSUER or
            metadata.get("jwks_uri") != ISSUER + "/.well-known/jwks.json"):
        fail()
    keys = fetch("GET", "/.well-known/jwks.json")
    header = jwt.get_unverified_header(token)
    alg = header.get("alg")
    kid = header.get("kid")
    if alg != "RS256" or type(kid) is not str:
        fail()
    if alg not in metadata.get("id_token_signing_alg_values_supported", []):
        fail()
    matches = [k for k in keys["keys"] if k.get("kid") == kid and
               k.get("use", "sig") == "sig" and k.get("alg", alg) == alg]
    if len(matches) != 1:
        fail()
    key = jwt.PyJWK.from_dict(matches[0], algorithm=alg)
    claims = jwt.decode(token, key.key, algorithms=[alg], issuer=ISSUER,
                        audience=client, leeway=5,
                        options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]})
    if (claims["nonce"] != nonce or type(claims["sub"]) is not str or
            not claims["sub"] or (claims.get("azp", client) != client)):
        fail()
    aud = claims["aud"]
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != client:
        fail()
    if "at_hash" in claims:
        expected = b64(hashlib.sha256(access.encode("ascii")).digest()[:16])
        if claims["at_hash"] != expected:
            fail()
    return claims


def validated_record(reply, client, attempt, *, verifier=validate_id):
    if type(reply) is not dict:
        fail()
    for name in ("id_token", "access_token", "refresh_token"):
        v = reply.get(name)
        if type(v) is not str or not 1 <= len(v) <= 65536 or not v.isascii():
            fail()
    if (type(reply.get("scope")) is not str or
            not SCOPES.issubset(reply["scope"].split()) or
            str(reply.get("token_type")).lower() != "bearer" or
            type(reply.get("expires_in")) is not int or
            not 1 <= reply["expires_in"] <= 3600):
        fail()
    identity = verifier(reply["id_token"], client, attempt.nonce, reply["access_token"])
    return dict(schema="jotasks-siwc-login-v1", issuer=ISSUER, subject=identity["sub"],
                client_id=client, ext_agent_host_id=attempt.host,
                id_token=reply["id_token"], access_token=reply["access_token"],
                refresh_token=reply["refresh_token"], token_type="Bearer",
                scopes=sorted(set(reply["scope"].split())), expires_in=reply["expires_in"],
                saved_at=int(time.time()), earliest_refresh_at=reply.get("earliest_refresh_at"))


def write_once(directory, name, data):
    tmp = ".tmp-" + secrets.token_hex(16)
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY,
                 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(json.dumps(data, sort_keys=True).encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.link(tmp, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        os.fsync(directory)
    finally:
        os.unlink(tmp, dir_fd=directory)
        os.fsync(directory)


def read_private(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        s = os.fstat(stream.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.getuid()
                or stat.S_IMODE(s.st_mode) != 0o600 or s.st_size > MAX_JSON):
            fail()
        return decode(stream.read(MAX_JSON + 1))


@contextlib.contextmanager
def local_store(path):
    if path.resolve() != path or os.getuid() == 0:
        fail()
    parent = path.parent
    s = parent.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        fail()
    path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        s = os.fstat(fd)
        if s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) != 0o700:
            fail()
        # One interactive registration, no overlapping callback/credential writes.
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def listen_and_sign_in(directory, host, client):
    class Handler(http.server.BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(2)
            super().setup()

        def log_message(self, *args):
            pass  # Never log authorization callback URLs.

        def do_GET(self):
            attempt = self.server.attempt
            try:
                result = attempt.callback(self.path, self.headers.get("Host"))
                if result is not None:
                    self.server.form = result
                self.server.finished = True
                status = 200
            except (ValueError, TypeError):
                status = 400
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to the JoTasks terminal for the result.")

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = .5
        server.attempt = attempt = Attempt(host, server.server_port, client)
        server.form = None
        server.finished = False
        if not webbrowser.open(attempt.url()):
            fail()
        while not server.finished and time.monotonic() < attempt.expires:
            server.handle_request()
        if server.form is None:
            fail()
        form = server.form
    # Retain issued client ID even if the one-time exchange fails, to avoid
    # silently creating another registration on the next interactive attempt.
    if client == "dynamic_agent_client":
        write_once(directory, "registration.json", {"client_id": form["client_id"]})
    reply = issuer_json("POST", "/api/accounts/oauth/token", form)
    record = validated_record(reply, form["client_id"], attempt)
    write_once(directory, "credentials.json", record)


def main():
    import sys
    if sys.argv[1:] != ["--interactive-login"]:
        print("Login-only pilot. Explicit --interactive-login required.")
        return 2
    try:
        # Fail before authorization if the maintained validation library is absent.
        import jwt
        import cryptography
        root = Path.home() / ".config/jotasks-reference/chatgpt-plan"
        with local_store(root) as directory:
            try:
                read_private(directory, "credentials.json")
            except FileNotFoundError:
                pass
            else:
                print("Existing registration retained. No replacement or refresh in this pilot.")
                return 2
            try:
                host = read_private(directory, "host.json")["host"]
            except FileNotFoundError:
                host = uuid.uuid4().urn
                write_once(directory, "host.json", {"host": host})
            if not valid_host(host):
                fail()
            try:
                client = read_private(directory, "registration.json")["client_id"]
                if not CLIENT.fullmatch(client):
                    fail()
            except FileNotFoundError:
                client = "dynamic_agent_client"
            listen_and_sign_in(directory, host, client)
        print("JO_TASKS_SIGNIN_OK_NO_INFERENCE_NO_DISPATCH")
        return 0
    except KeyboardInterrupt:
        print("Sign-in cancelled. No inference.")
        return 2
    except Exception:
        # Deliberately suppress all raw provider errors, claims and URLs.
        print("JO_TASKS_SIGNIN_NOT_VERIFIED_NO_INFERENCE")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
