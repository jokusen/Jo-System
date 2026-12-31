"""Script-free JoControl forms and browser-held drafts for the existing owner."""
import base64
from binascii import Error
import hmac
import http.cookies
import json
import re
from urllib.parse import parse_qs

import control

DRAFT_PREFIX = "__Host-jt_draft_"
DRAFT_LIMIT = 5
DRAFT_AGE = 7 * 24 * 3600
REQUEST_ID = re.compile("[0-9a-f]{32}")


def csrf_token(session):
    return hmac.digest(session.encode(), b"jocontrol-development-form-v1", "sha256").hex()


def read_form(headers, stream):
    if headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
        raise ValueError("Formular erforderlich")
    size = int(headers.get("Content-Length", "0"))
    if not 0 < size <= 4096:
        raise ValueError("Ungültige Formulargröße")
    body = stream.read(size)
    if len(body) != size:
        raise ValueError("Unvollständiges Formular")
    fields = parse_qs(body.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                      errors="strict", max_num_fields=10)
    if any(len(values) != 1 for values in fields.values()):
        raise ValueError("Mehrdeutiges Formular")
    return {key: values[0] for key, values in fields.items()}


def is_software(data):
    return data["kind"] == control.SOFTWARE_KIND


def validate_draft(data):
    control.validate_queue(dict(action="queue", **data))
    return data


def drafts(cookie_header):
    jar = http.cookies.SimpleCookie()
    try:
        jar.load(cookie_header)
    except http.cookies.CookieError:
        return {}
    found = {}
    for name, morsel in jar.items():
        if not name.startswith(DRAFT_PREFIX):
            continue
        request_id = name[len(DRAFT_PREFIX):]
        if not REQUEST_ID.fullmatch(request_id) or len(morsel.value) > 1024:
            continue
        try:
            data = validate_draft(json.loads(base64.urlsafe_b64decode(morsel.value)))
            if data["request_id"] == request_id:
                found[request_id] = data
        except (Error, ValueError, TypeError):
            continue
    return found


def draft_cookie(request_id, data=None):
    # The cookie carries only form input, never authority or a receipt.
    # JoTasks session, CSRF, validation and the sole-owner gates apply on every POST.
    value = "" if data is None else base64.urlsafe_b64encode(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()).decode()
    jar = http.cookies.SimpleCookie({DRAFT_PREFIX + request_id: value})
    morsel = jar[DRAFT_PREFIX + request_id]
    morsel["secure"] = morsel["httponly"] = True
    morsel["samesite"] = "Strict"
    morsel["path"] = "/"
    morsel["max-age"] = 0 if data is None else DRAFT_AGE
    return morsel.OutputString()
