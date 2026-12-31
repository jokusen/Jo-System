"""Mobile views for the existing Owner's opted-in project test permissions."""
import hmac
import re
import ssl
import threading
import time

import jocontrol_forms
import jocontrol_view as view
from project_development import DIGEST, FIXED_TEST, PROJECT
import project_remote
import project_test_suite
import project_regression

PATH = "/development/project-permissions"
KEY = "project-mobile-operator.key"
GENERATION = re.compile(r"(?:0|[1-9][0-9]{0,17})")
ROUTINES = {FIXED_TEST: "Fester lokaler Softwaretest",
            project_test_suite.PROFILE: "Begrenzte wiederholbare Softwaretests",
            project_regression.PROFILE: "JoTasks – geprüfter Offline-Regressionsstand"}
_LOCK = threading.Lock()
_ATTEMPTS = []


def _reauth_allowed():
    with _LOCK:
        now = time.monotonic()
        _ATTEMPTS[:] = [stamp for stamp in _ATTEMPTS if now - stamp < 60]
        if len(_ATTEMPTS) >= 8:
            return False
        _ATTEMPTS.append(now)
        return True


def _notice(handler, status, message):
    handler.development_response(status, view.form_notice(message, PATH))


def _projects(result):
    if type(result) is not dict or result.keys() != {"projects"}:
        raise OSError("owner state")
    rows = result["projects"]
    if type(rows) is not list or len(rows) > 24:
        raise OSError("owner state")
    seen = set()
    for row in rows:
        if (type(row) is not dict or row.keys() != {"project", "generation", "active", "policy", "routine"}
                or type(row["project"]) is not str or not PROJECT.fullmatch(row["project"])
                or row["project"] in seen or type(row["generation"]) is not int
                or not GENERATION.fullmatch(str(row["generation"])) or type(row["active"]) is not bool
                or type(row["policy"]) is not str or not DIGEST.fullmatch(row["policy"])
                or type(row["routine"]) is not str or row["routine"] not in ROUTINES):
            raise OSError("owner state")
        seen.add(row["project"])
    return rows


def page(rows, csrf):
    cards = []
    for row in rows:
        op = "revoke" if row["active"] else "activate"
        action = "Freigabe widerrufen" if row["active"] else "Routine freigeben"
        effect = ("Wartende Aufträge werden gesperrt. Der Owner beendet laufende Prüfungen "
                  "und prüft ihren Rückbau." if row["active"] else
                  "Die genannte Prüfroutine darf für dieses Projekt automatisch laufen.")
        fields = {"csrf": csrf, "op": op, **{k: row[k] for k in ("project", "generation", "policy")}}
        form = ('<form method="post" autocomplete="off" action="' + PATH + '">'
                + "".join(view.hidden(key, value) for key, value in fields.items())
                + '<label>JoTasks-Passwort<input type="password" name="password" '
                  'autocomplete="off" maxlength="256" required></label>'
                + '<button type="submit">' + action + '</button></form>')
        state = "Freigabe hinterlegt" if row["active"] else "Gesperrt"
        state_class = "permission-state--active" if row["active"] else "permission-state--locked"
        cards.append(
            '<article class="permission-card"><div class="permission-heading"><h3>' + view.text(row["project"])
            + '</h3><span class="permission-state ' + state_class + '">' + state + '</span></div>'
            + '<p class="permission-routine">' + ROUTINES[row["routine"]] + '</p>'
            + '<details><summary>' + action + '</summary><p>' + effect + '</p>' + form
            + '</details></article>'
        )
    content = "".join(cards) or '<p>Für mobile Freigaben sind keine Prüfroutinen eingerichtet.</p>'
    return ('<!doctype html><html lang="de"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<link rel="stylesheet" href="/app.css"><title>JoControl Projektfreigaben</title>'
            '<main class="project-permissions"><nav><a href="/development">Entwicklungsaufträge</a></nav>'
            '<h1>Projektfreigaben</h1>'
            '<p>Freigegebene lokale Softwaretests laufen ohne weitere Bestätigung. '
            'Für Freigabe und Widerruf bestätigst du mit deinem JoTasks-Passwort.</p>'
            + view.panel("Lokale Prüfroutinen", content) + '</main></html>').encode("utf-8")


def get(handler, directory, *, trusted_hosts):
    hosts = handler.headers.get_all("Host", [])
    if (handler.path != PATH or not isinstance(handler.connection, ssl.SSLSocket)
            or len(hosts) != 1 or hosts[0] not in trusted_hosts):
        return _notice(handler, 403, "Ursprungsschutz")
    if not handler.authorized():
        return handler.development_response(401, view.login_notice())
    try:
        rows = _projects(project_remote.owner_request(directory, KEY, {"op": "mobile_list"},
                                                     response_limit=8192))
    except (OSError, ValueError, UnicodeError, RecursionError):
        return _notice(handler, 503, "Mobile Projektfreigaben sind nicht verfügbar.")
    handler.development_response(200, page(rows, jocontrol_forms.csrf_token(handler.session_token())))


def post(handler, directory, *, origin_ok, verify_password):
    handler.close_connection = True
    if (handler.path != PATH or not isinstance(handler.connection, ssl.SSLSocket)
            or not origin_ok(handler.headers)):
        return _notice(handler, 403, "Ursprungsschutz")
    if not handler.authorized():
        return _notice(handler, 401, "Anmeldung erforderlich")
    lengths = handler.headers.get_all("Content-Length", [])
    if (handler.headers.get_all("Transfer-Encoding") or len(lengths) != 1
            or not re.fullmatch(r"[1-9][0-9]{0,3}", lengths[0])
            or len(handler.headers.get_all("Content-Type", [])) != 1):
        return _notice(handler, 400, "Ungültiges Formular")
    try:
        handler.connection.settimeout(3)
        fields = jocontrol_forms.read_form(handler.headers, handler.rfile)
    except (OSError, ValueError, UnicodeError):
        return _notice(handler, 400, "Ungültiges Formular")
    if set(fields) != {"csrf", "password", "op", "project", "generation", "policy"}:
        return _notice(handler, 400, "Ungültiges Formular")
    csrf, password = fields.pop("csrf"), fields.pop("password")
    if not csrf.isascii() or not hmac.compare_digest(csrf, jocontrol_forms.csrf_token(handler.session_token())):
        return _notice(handler, 403, "Ursprungsschutz")
    if (fields["op"] not in ("activate", "revoke") or not PROJECT.fullmatch(fields["project"])
            or not GENERATION.fullmatch(fields["generation"]) or not DIGEST.fullmatch(fields["policy"])
            or not 1 <= len(password) <= 256):
        return _notice(handler, 400, "Ungültiger Freigabeumfang")
    if not _reauth_allowed():
        return _notice(handler, 429, "Bitte später erneut bestätigen.")
    try:
        valid = verify_password(password)
    except (OSError, ValueError):
        return _notice(handler, 503, "Erneute Anmeldung derzeit nicht verfügbar.")
    finally:
        del password
    if not valid or not handler.authorized():
        return _notice(handler, 401, "Erneute JoTasks-Anmeldung fehlgeschlagen.")
    generation = int(fields["generation"])
    request = fields | {"op": "mobile_" + fields["op"], "generation": generation}
    try:
        result = project_remote.owner_request(directory, KEY, request)
    except (OSError, ValueError, UnicodeError, RecursionError):
        return _notice(handler, 503, "Projektfreigabe wurde nicht bestätigt.")
    if result is None:
        return _notice(handler, 409, "Freigabezustand geändert oder Umfang nicht zugelassen.")
    if (type(result) is not dict or result.keys() != {"generation"}
            or type(result["generation"]) is not int or result["generation"] != generation + 1):
        return _notice(handler, 503, "Projektfreigabe wurde nicht bestätigt.")
    handler.development_response(303, location=PATH)
