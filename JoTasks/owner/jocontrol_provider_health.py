"""Read-only projection of the existing local JoData provider health status.

This is observational only: no dispatch, restart, model call, credentials,
or change to the routing inventory. Never forward the full JoData snapshot.
"""
import http.client
import json
import re
import time

MAX_RESPONSE = 1024 * 1024
MAX_AGE = 45
STATES = frozenset(("connected", "connecting", "disabled", "errored", "unavailable", "unknown"))


def unknown():
    return {"state": "unknown", "checked": None}


def project_status(raw, *, now):
    if type(raw) is not dict:
        return unknown()
    row = raw.get("codex_remote")
    if type(row) is not dict:
        return unknown()
    state, checked = row.get("state"), row.get("checked")
    if (type(state) is not str or state not in STATES or type(checked) is not int
            or not 0 <= now - checked <= MAX_AGE):
        return unknown()
    result = {"state": state, "checked": checked}
    version = row.get("version")
    if type(version) is str and re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", version):
        result["version"] = version
    return result


def read_status():
    # Fixed local endpoint, no caller-controlled destination, redirect, or write.
    conn = http.client.HTTPConnection("127.0.0.1", 8877, timeout=2)
    try:
        conn.request("GET", "/api/status", headers={"Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            return unknown()
        deadline = time.monotonic() + 2
        data = bytearray()
        while len(data) <= MAX_RESPONSE:
            if time.monotonic() >= deadline:
                return unknown()
            chunk = response.read1(min(65536, MAX_RESPONSE + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > MAX_RESPONSE:
            return unknown()
        return project_status(json.loads(data), now=time.time())
    except (OSError, ValueError, UnicodeError, RecursionError, http.client.HTTPException):
        return unknown()
    finally:
        conn.close()
