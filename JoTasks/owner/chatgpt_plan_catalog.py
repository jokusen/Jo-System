"""Existing JoTasks owner's read-only ChatGPT-plan model discovery.

No inference, provider dispatch, refresh, account switch, API-key fallback or
native Codex credential access. A catalog is not authorization to generate.
"""
import contextlib
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import stat
import time

from ops import chatgpt_plan_signin as login

MAX_BODY = 2 * 1024 * 1024
SLUG = re.compile(r"[A-Za-z0-9._-]{1,99}\Z")


def result(state, models=()):
    return {"state": state, "models": list(models),
            "dispatch_authorized": False, "credit_policy_verified": False}


@contextlib.contextmanager
def existing_store(path, *, exclusive=False):
    # Observation must not create even an empty credential directory.
    if path.resolve() != path or os.getuid() == 0:
        raise ValueError("UNTRUSTED_STORE")
    s = path.parent.lstat()
    if (not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid()
            or stat.S_IMODE(s.st_mode) != 0o700):
        raise ValueError("UNTRUSTED_PARENT")
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        s = os.fstat(fd)
        if s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) != 0o700:
            raise ValueError("UNTRUSTED_STORE")
        fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def read_record(fd, now):
    host = login.read_private(fd, "host.json")
    registration = login.read_private(fd, "registration.json")
    record = login.read_private(fd, "credentials.json")
    if (type(host) is not dict or set(host) != {"host"}
            or not login.valid_host(host["host"])
            or type(registration) is not dict or set(registration) != {"client_id"}
            or type(registration["client_id"]) is not str
            or not login.CLIENT.fullmatch(registration["client_id"])
            or type(record) is not dict
            or record.get("schema") != "jotasks-siwc-login-v1"
            or record.get("issuer") != login.ISSUER
            or record.get("client_id") != registration["client_id"]
            or record.get("ext_agent_host_id") != host["host"]
            or record.get("token_type") != "Bearer"
            or type(record.get("scopes")) is not list
            or not all(type(v) is str for v in record["scopes"])
            or not login.SCOPES.issubset(record["scopes"])
            or type(record.get("saved_at")) is not int
            or type(record.get("expires_in")) is not int
            or not 1 <= record["expires_in"] <= 3600
            or not 0 <= now - record["saved_at"]):
        raise ValueError("INVALID_SESSION")
    token = record.get("access_token")
    if (type(token) is not str or not 1 <= len(token) <= 65536
            or not all(33 <= ord(c) <= 126 for c in token)):
        raise ValueError("INVALID_ACCESS")
    return record


def session(fd, now):
    if "refresh.pending" in os.listdir(fd):
        raise ValueError("RENEWAL_RECONCILIATION_REQUIRED")
    record = read_record(fd, now)
    if now >= record["saved_at"] + record["expires_in"] - 30:
        return None
    return record["access_token"]


def parse_catalog(raw):
    if len(raw) > MAX_BODY:
        raise ValueError("CATALOG_LIMIT")
    value = json.loads(raw, object_pairs_hook=login.unique)
    if type(value) is not dict or type(value.get("models")) is not list:
        raise ValueError("CATALOG_SCHEMA")
    rows = value["models"]
    if len(rows) > 512:
        raise ValueError("CATALOG_LIMIT")
    names = []
    for row in rows:
        if type(row) is not dict:
            raise ValueError("CATALOG_SCHEMA")
        if row.get("visibility") != "list":
            continue
        name = row.get("slug")
        if type(name) is not str or not SLUG.fullmatch(name) or name in names:
            raise ValueError("CATALOG_SCHEMA")
        names.append(name)
    return names


def request_catalog(token):
    # Fixed public HTTPS API only. No redirects, retries, or user-provided URL.
    conn = http.client.HTTPSConnection("api.openai.com", timeout=5)
    try:
        conn.request("GET", "/v1/models", headers={
            "Authorization": "Bearer " + token, "Accept": "application/json",
            "User-Agent": "JoTasks-SIWC/1"})
        response = conn.getresponse()
        if response.status == 200:
            return result("CATALOG_READ_PASS", parse_catalog(response.read(MAX_BODY + 1)))
        if response.status == 401:
            return result("RENEWAL_OR_REAUTH_REQUIRED")
        if response.status == 429:
            return result("RATE_LIMITED")
        if response.status == 403:
            return result("ACCESS_NOT_GRANTED")
        return result("CATALOG_UNAVAILABLE")
    finally:
        conn.close()


def observe(path=None):
    """Explicit local operation; no network on import or owner startup."""
    try:
        path = Path.home()/".config/jotasks-reference/chatgpt-plan" if path is None else Path(path)
        with existing_store(path) as fd:
            token = session(fd, int(time.time()))
            if token is None:
                return result("RENEWAL_REQUIRED")
            return request_catalog(token)
    except FileNotFoundError:
        return result("LOGIN_REQUIRED")
    except BlockingIOError:
        return result("SESSION_BUSY")
    except (OSError, ValueError, TypeError, KeyError, AttributeError,
            RecursionError, http.client.HTTPException):
        # Never pass credential, response body, account details or error text.
        return result("CATALOG_UNVERIFIED")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["--read-models"]:
        raise SystemExit(2)
    print(json.dumps(observe(), sort_keys=True))
