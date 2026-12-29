"""Original browser-held drafts and form helpers; no authorization or enqueue."""
import base64
from binascii import Error
import hmac
import http.cookies
import json
import re
from urllib.parse import parse_qs

from . import control

DRAFT_PREFIX="__Host-jt_draft_"
DRAFT_LIMIT=5
DRAFT_AGE=7*24*3600
REQUEST_ID=re.compile("[0-9a-f]{32}")


def csrf_token(session):
    return hmac.digest(session.encode(),b"jocontrol-development-form-v1","sha256").hex()


def read_form(headers,stream):
    if headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/x-www-form-urlencoded":
        raise ValueError("Formular erforderlich")
    raw_size=headers.get("Content-Length","0")
    if not isinstance(raw_size,str) or not re.fullmatch("[0-9]{1,4}",raw_size):
        raise ValueError("Ungültige Formulargröße")
    size=int(raw_size)
    if not 0<size<=4096:
        raise ValueError("Ungültige Formulargröße")
    body=stream.read(size)
    if len(body)!=size or re.search(rb"%(?![0-9A-Fa-f]{2})",body):
        raise ValueError("Unvollständiges oder ungültiges Formular")
    fields=parse_qs(body.decode("ascii"),keep_blank_values=True,strict_parsing=True,
                    errors="strict",max_num_fields=10)
    if any(len(values)!=1 for values in fields.values()):
        raise ValueError("Mehrdeutiges Formular")
    return {key:values[0] for key,values in fields.items()}


def is_software(data):
    return data["kind"]==control.SOFTWARE_KIND


def validate_draft(data):
    if type(data) is not dict or "action" in data:
        raise ValueError("Entwurfsformat")
    control.validate_queue(dict(action="queue",**data))
    return data


def drafts(cookie_header):
    if not isinstance(cookie_header,str) or len(cookie_header)>8192:
        return {}
    # Reject repeated draft cookie names rather than accept ambiguous last values.
    names=[part.strip().partition("=")[0] for part in cookie_header.split(";")]
    names=[name for name in names if name.startswith(DRAFT_PREFIX)]
    if len(names)>DRAFT_LIMIT or len(names)!=len(set(names)):
        return {}
    jar=http.cookies.SimpleCookie()
    try:
        jar.load(cookie_header)
    except http.cookies.CookieError:
        return {}
    found={}
    for name,morsel in jar.items():
        if not name.startswith(DRAFT_PREFIX):
            continue
        request_id=name[len(DRAFT_PREFIX):]
        if not REQUEST_ID.fullmatch(request_id) or len(morsel.value)>1024:
            continue
        try:
            data=validate_draft(control.decode(base64.b64decode(morsel.value,altchars=b"-_",validate=True)))
            if data["request_id"]==request_id:
                found[request_id]=data
        except (Error,ValueError,TypeError,RecursionError):
            continue
    return found if len(found)<=DRAFT_LIMIT else {}


def draft_cookie(request_id,data=None):
    # A browser draft cannot confer authority. The session, CSRF check,
    # request validation and existing owner admission still apply on each POST.
    if type(request_id) is not str or not REQUEST_ID.fullmatch(request_id):
        raise ValueError("Auftragskennung")
    if data is not None:
        validate_draft(data)
        if data["request_id"]!=request_id:
            raise ValueError("Entwurfskennung stimmt nicht überein")
    value="" if data is None else base64.urlsafe_b64encode(
        json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).decode()
    if len(value)>1024:
        raise ValueError("Entwurf zu groß")
    jar=http.cookies.SimpleCookie({DRAFT_PREFIX+request_id:value})
    morsel=jar[DRAFT_PREFIX+request_id]
    morsel["secure"]=morsel["httponly"]=True
    morsel["samesite"]="Strict"
    morsel["path"]="/"
    morsel["max-age"]=0 if data is None else DRAFT_AGE
    return morsel.OutputString()
