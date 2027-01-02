"""Server-rendered JoControl dashboard inside the existing JoTasks owner.

No inline browser JavaScript, new service, own login, SQL writer or device control.
All displayed values are escaped; trusted adapters enforce bounded rows.
"""
from html import escape
import json
import re
import secrets

import control
import jocontrol_handoff
from ops.runner.native_systemd import TASKS as NATIVE_TEST_PROFILES
import jocontrol_work_pilot as work_pilot
from jocontrol_forms import is_software
from jocontrol_tasks import PROVIDER_BLOCKERS
from planning_batch import recovery_advice
from jocontrol_software_scope import ScopeRejected, revalidate


def text(value):
    return escape(str(value if value is not None else ""), quote=True)


def recovery_notice(status, reason):
    advice = recovery_advice(status, reason)
    if advice is None:
        return ""
    return '<p class="meta">' + text("Nächster Schritt (nur Empfehlung): " + advice["reason"]) + '</p>'


def panel(title, contents):
    return '<section class="panel"><h2>' + text(title) + '</h2>' + contents + '</section>'


def item(title, description, extra=""):
    return ('<article class="job"><strong>' + text(title) + '</strong>'
            '<div class="meta">' + text(description) + '</div>' + extra + '</article>')


CI_FAILURE_DETAILS = {
    "CI_CAUSE_UNKNOWN": "CI-Ursache nicht bestätigt: Testprotokoll prüfen; kein automatischer Neustart.",
    "CI_CANCELLED": "CI wurde abgebrochen. Grund des Abbruchs nicht bestätigt.",
    "CI_TIMED_OUT": "CI-Zeitgrenze erreicht. Konkrete Ursache noch zu prüfen.",
    "CI_ACTION_REQUIRED": "CI meldet eine erforderliche Aktion. Keine Freigabe erteilt.",
    "CI_STARTUP_FAILURE": "CI meldet einen Startfehler. Umgebung und Konfiguration prüfen.",
    "CI_NO_SUCCESS": "CI ohne Erfolgsnachweis beendet. Ursache noch zu prüfen.",
}

FILTER_LABELS = {"all": "Alle", "queued": "Geplant / aktiv", "paused": "Pausiert",
                 "failed": "Fehler", "done": "Erledigt", "cancelled": "Abgebrochen"}
JOB_LABELS = {
    "system": "Systemzustand",
    "services": "Dienste und Ports",
    "disks": "Speicherbelegung",
    "safe_system_overview_v1": "Autopilot: System, Dienste und Dateisystem",
    "safe_service_health_v1": "Autopilot: Dienste und Netzwerkports",
    "safe_root_capacity_v1": "Autopilot: System und Root-Dateisystem",
    control.SOFTWARE_KIND: "Software-Abnahmetest bis GitHub-PR (lokale Freigabe nötig)",
}
PRIORITIES = {30: "Niedrig (30)", 50: "Normal (50)", 70: "Hoch (70)"}
REPEATS = {0: "Einmalig", 86400: "Täglich"}


def login_notice():
    return ('<!doctype html><html lang="de"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>JoControl · Anmeldung erforderlich</title><link rel="stylesheet" href="/app.css">'
            '<main><h1>Anmeldung erforderlich</h1>'
            '<p>Bitte melde dich bei JoTasks an, um JoControl zu öffnen.</p>'
            '<p><a href="/#auth">Zur JoTasks-Anmeldung</a></p></main>').encode("utf-8")


def form_notice(message, location="/development"):
    return ('<!doctype html><html lang="de"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>JoControl · Auftragsstatus</title><link rel="stylesheet" href="/app.css">'
            '<main><h1>JoControl</h1><p role="status">' + text(message) + '</p>'
            '<a href="' + text(location) + '">Zurück zu JoControl</a></main>').encode("utf-8")


def reviewed_pr_preview(snapshot,nonce,csrf):
    """The operator approves an immutable reviewed diff, not a PR title."""
    import project_integration as integration
    from ops.runner.native_systemd import PROJECTS
    pin=snapshot["pin"];repo=PROJECTS[pin["project"]]["repository"]
    url="https://github.com/"+repo+"/compare/"+pin["base"]+"..."+pin["head"]
    html=('<!doctype html><html lang="de"><meta charset="utf-8">'
          '<meta name="viewport" content="width=device-width,initial-scale=1">'
          '<title>JoControl · Vorhandenen PR übernehmen</title><link rel="stylesheet" href="/app.css">'
          '<main><h1>Vorhandenen PR übernehmen</h1><p>'+text(repo+' #'+str(pin["pr"]))+'</p>'
          '<p><a href="'+text(url)+'">Exakte Änderungen fachlich prüfen</a></p>'
          '<p>Basis <code>'+text(pin["base"])+'</code></p><p>Kopf <code>'+text(pin["head"])+'</code></p>'
          '<p>Baum <code>'+text(pin["tree"])+'</code></p><ul>'+"".join('<li>'+text(x)+'</li>' for x in snapshot["paths"])+'</ul>'
          '<p>Die Vorschau prüft Quellstand und zulässige Pfade, nicht die fachliche Richtigkeit. '
          'Mit der Freigabe bestätigst du den bereits fachlich geprüften, exakt sichtbaren Quellstand. '
          'JoTasks prüft die exakte CI und den Branch-Schutz, macht einen Entwurf bei Erfolg bereit, '
          'übernimmt und prüft main erneut. Bei Drift oder Fehler kein Folgeauftrag; bei bestätigtem Main-Fehler nur Rückbauentwurf. '
          'Keine KI, keine Änderung der PR-Dateien, kein Rebase, keine Installation und keine Freigabe echter Datenlöschungen.</p>'
          '<form method="post" action="/development/native/plan">'+hidden("csrf",csrf)+hidden("request_id",nonce)+
          hidden("goal",integration.reviewed_goal(pin))+'<button name="automatic" value="on">Geprüften PR übernehmen</button></form>'
          '<a href="/development">Abbrechen</a></main>')
    return html.encode("utf-8")


def correction_preview_page(draft,confirmation,csrf):
    """Show the full fixed scope and explicitly non-executing consent."""
    html=('<!doctype html><html lang="de"><meta charset="utf-8">'
          '<meta name="viewport" content="width=device-width,initial-scale=1">'
          '<title>JoControl · Korrekturzustimmung</title><link rel="stylesheet" href="/app.css">'
          '<main><h1>Korrekturzustimmung</h1><p>Auftrag #' + text(draft["job_id"]) +
          ' · Datei <code>intervals.py</code></p><p>Ausgangscommit <code>' +
          text(draft["parent_sha"]) + '</code></p><p>Kandidat SHA-256 <code>' +
          text(draft["source_sha256"]) + '</code></p><p>Entwurf SHA-256 <code>' +
          text(draft["draft_sha256"]) + '</code></p><p>Prüfer SHA-256 <code>' +
          text(draft["verifier_sha256"]) + '</code></p><p>Funktionsablehnung: ' +
          text(draft["error_class"]) + ' · Pflicht: 157-Fälle-Prüfer und exakte CI.</p>'
          '<p>Beantragt: maximal ein Korrekturversuch. Autorisiert: null. '
          'Nur Zustimmung speichern. Kein KI-Aufruf, keine Hardware, kein Deployment.</p>'
          '<p>Vorschau zwei Minuten gültig. Bestätigung: <code>' + text(confirmation) +
          '</code></p><form method="post" action="/development/correction/confirm">' +
          hidden("csrf",csrf) + hidden("job_id",draft["job_id"]) +
          '<label>Bestätigung<input name="confirmation" maxlength="90" required></label>'
          '<label>JoTasks-Passwort<input type="password" name="password" '
          'autocomplete="current-password" maxlength="256" required></label>'
          '<button>Zustimmung speichern (keine Ausführung)</button></form>'
          '<a href="/development">Abbrechen</a></main>')
    return html.encode("utf-8")


def hidden(name, value):
    return '<input type="hidden" name="' + name + '" value="' + text(value) + '">'


def options(values, default=None):
    return "".join('<option value="' + text(key) + '"' +
                   (" selected" if key == default else "") + ">" + text(label) + "</option>"
                   for key, label in values.items())


def creation_forms(csrf, software_pending):
    safe = {key: label for key, label in JOB_LABELS.items() if key in control.KINDS}
    start = '<form method="post" action="/development/prepare">' + hidden("csrf", csrf)
    priority = '<label>Priorität<select name="priority">' + options(PRIORITIES, 50) + '</select></label>'
    diagnostic = (start + '<label>Aufgabe<select name="kind">' + options(safe) + '</select></label>'
                  '<label>Titel (optional)<input name="title" maxlength="80"></label>' + priority +
                  '<label>Zeitplan<select name="repeat_seconds">' + options(REPEATS) + '</select></label>'
                  '<small>Autopilot-Aufträge sind einmalig.</small><button>Diagnose prüfen</button></form>')
    software = (start + hidden("kind", control.SOFTWARE_KIND) + hidden("title", "") +
                hidden("repeat_seconds", 0) + '<p>' + text(JOB_LABELS[control.SOFTWARE_KIND]) + '</p>' +
                priority + '<button>Software-Abnahme prüfen</button></form>')
    return panel("Neuer Auftrag", diagnostic + ("" if software_pending else software))


def pending_forms(pending, csrf):
    rows = []
    for data, receipt in pending:
        fields = hidden("csrf", csrf) + hidden("request_id", data["request_id"])
        if receipt is False:
            state = "Auftragsstatus nicht verifizierbar"
        elif receipt is None:
            state = "Bestätigung ausstehend"
        else:
            state = "Auftrag #" + str(receipt) + " eingereiht"
        actions = ""
        if receipt is None:
            actions = ('<form method="post" action="/development/confirm">' + fields +
                       '<button>Auftrag bestätigen oder erneut versuchen</button></form>')
        actions += ('<form method="post" action="/development/dismiss">' + fields +
                    '<button class="secondary">Aus Browser entfernen</button></form>')
        title = JOB_LABELS[data["kind"]]
        if data["title"]:
            title += " · " + data["title"]
        details = (state + " · " + PRIORITIES[data["priority"]] + " · " +
                   REPEATS[data["repeat_seconds"]] + " · Kennung " + data["request_id"])
        rows.append(item(title, details, actions))
    if not rows:
        return ""
    return panel("Aufträge zur Bestätigung", "".join(rows) +
                 "<p>Der Browser behält die Kennung sieben Tage. "
                 "Das Entfernen hier bricht einen bereits eingereihten Auftrag nicht ab.</p>")


def project_review_form(csrf):
    return panel("Projektübergreifender Prüfauftrag · JoData",
        '<p>Vorhandenes Issue und Arbeits-Draft prüfen. Nur die geprüfte '
        'Testdatei, kein Start, keine Löschfreigabe.</p>'
        '<form method="post" action="/development/handoff/project-preview">' +
        hidden("csrf", csrf) +
        '<label>Issue<input name="issue" inputmode="numeric" maxlength="7" required></label>'
        '<label>Arbeits-PR<input name="pr" inputmode="numeric" maxlength="7" required></label>'
        '<button>Projektumfang prüfen</button></form>')


def project_review_page(reviewed, *, csrf):
    r = reviewed
    html = ('<!doctype html><html lang="de"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>JoControl · Projektprüfung</title><link rel="stylesheet" href="/app.css">'
            '<main><h1>Projektumfang prüfen</h1>'
            '<p>Repository: ' + text(r["repository"]) + ' · Issue #' + text(r["issue"]) +
            ' · Arbeits-PR #' + text(r["work_pr"]) + '</p>'
            '<p>Basis: <code>' + text(r["base_sha"]) + '</code></p>'
            '<p>Arbeits-Head: <code>' + text(r["expected_head_sha"]) + '</code></p>'
            '<p>Testdatei: <code>' + text(r["allowed_test_file"]) + '</code></p>'
            '<p>Umfangsdigest: <code>' + text(r["scope_sha256"]) + '</code></p>'
            '<p>Nur pausierte Registrierung. Keine Ausführungs-, Lösch- oder '
            'Deployment-Freigabe. Isolation und Auftragsabschluss noch nicht bestätigt.</p>'
            '<form method="post" action="/development/handoff/project-register">' +
            hidden("csrf", csrf) + hidden("issue", r["issue"]) +
            hidden("pr", r["work_pr"]) + hidden("scope_sha256", r["scope_sha256"]) +
            '<label><input type="checkbox" name="scope_ack" value="on" required> '
            'Genau diesen Prüfungsumfang registrieren.</label>'
            '<button>Pausierten Prüfauftrag registrieren</button></form>'
            '<a href="/development">Zurück zu JoControl</a></main>')
    return html.encode("utf-8")


def project_scope_page(draft,confirmation,csrf):
    return ('<!doctype html><html lang="de"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>JoControl · Projektumfang bestätigen</title><link rel="stylesheet" href="/app.css">'
            '<main><h1>Lokaler Nachweis für Prüfauftrag #'+text(draft["job_id"])+'</h1>'
            '<p>'+text(draft["repository"])+' · PR #'+text(draft["work_pr"])+'</p>'
            '<p>Testdatei: <code>'+text(draft["test_file"])+'</code></p>'
            '<p>Basis: <code>'+text(draft["base"])+'</code></p>'
            '<p>Arbeitsstand: <code>'+text(draft["head"])+'</code></p>'
            '<p>Umfang: <code>'+text(draft["scope_sha256"])+'</code></p>'
            '<p>Nur lokaler Umfangsnachweis. Keine Ausführung oder Installation.</p>'
            '<form method="post" action="/development/project-scope/confirm">'+
            hidden("csrf",csrf)+hidden("job_id",draft["job_id"])+
            '<label>Bestätigung eingeben: <code>'+text(confirmation)+'</code>'
            '<input name="confirmation" required autocomplete="off"></label>'
            '<label>JoControl-Passwort<input name="password" type="password" required '
            'autocomplete="current-password"></label><button>Umfang lokal bestätigen</button></form>'
            '<a href="/development">Zurück</a></main>').encode("utf-8")


def issue_preview_form(csrf):
    return panel("Nächsten Entwicklungsvorschlag finden",
                 '<p>Wählt einen strukturierten, offenen Testvorschlag aus GitHub '
                 'nach Priorität. Nur Vorschau: kein Auftrag, keine Freigabe, kein KI-Start.</p>'
                 '<form method="post" action="/development/handoff/issue-preview">' +
                 hidden("csrf", csrf) + '<button>Nächsten Vorschlag prüfen</button></form>')


def native_permission_revoke(permission,csrf):
    if not permission or not permission["active"]:return ""
    return ("<form method='post' action='/development/native/permission'>"+
        hidden("csrf",csrf)+hidden("operation","revoke")+
        hidden("generation",str(permission["generation"]))+
        "<button>Gemini-Dauerfreigabe widerrufen</button></form>"
        "<p>Ein Widerruf sperrt weitere Phasen; ein bereits gestarteter Modellaufruf "
        "wird nicht als sicher abgebrochen bestätigt.</p>")


def native_batch_contents(plan, phrase, csrf, *, fresh_login=False, permission=None, primary_only=False):
    import antigravity_batch
    contents = "<p>"+text(len(plan["tasks"]))+" exakt gebundene Testaufträge, je ein nativer Modellaufruf. "
    contents += "Jede Folgeaufgabe beginnt erst nach bestandenen isolierten Tests und exakter GitHub-CI der vorherigen Aufgaben. "
    contents += "Nur regulaeres Abo, keine Zusatzcredits, keine Hardware, kein Merge oder Deployment.</p>"
    for t in plan["tasks"]:
        r=t["record"]
        contents += panel("Issue #"+str(r["issue_binding"]["issue"])+" / PR #"+str(r["pr"]),
            "<p>"+text(t["task"])+"</p><details><summary>Technischer Umfang</summary><p>Datei: <code>"+text(r["scope"]["paths"][0])+
            "</code></p><p>Parent: <code>"+text(r["parent"])+"</code></p><p>Scope: <code>"+
            text(r["scope"]["proposal_sha256"])+"</code></p></details>")
    permission=permission or {"generation":0,"active":False,"matches":False}
    identity=hidden("csrf",csrf)+hidden("plan_sha256",antigravity_batch.digest(plan))+hidden("confirmation",phrase)
    auth=("<p>Die gerade bestätigte Anmeldung genügt.</p>" if fresh_login else
         "<label>JoTasks-Passwort (einmal für den gesamten Auftrag)"
         "<input type='password' name='password' required autocomplete='current-password'></label>")
    contents += "<p>Nur einmalige Ausführung der gebundenen Aufgaben, kein automatisches Wiederholen.</p>"
    if permission["matches"]:
        contents += ("<p>Vorhandene Dauerfreigabe deckt diesen unveränderten Umfang ab.</p>"
            "<form method='post' action='/development/native/confirm'>"+identity+
            hidden("permission_generation",str(permission["generation"]))+
            "<button>Teilaufträge starten</button></form>")
    else:
        contents += ("<form method='post' action='/development/native/confirm'>"+identity+auth+
            "<button>Teilaufträge einmalig freigeben</button></form>")
        if not permission["active"] and not primary_only:
            contents += ("<p>Alternativ: Diesen exakt angezeigten Umfang dauerhaft freigeben. "
                "Die Freigabe überdauert Abmeldung und Neustart; sie startet noch keinen Auftrag. "
                "Andere Aufgaben, Hardware, Installation und zusätzliche Kosten sind nicht eingeschlossen.</p>"
                "<form method='post' action='/development/native/permission'>"+identity+
                hidden("operation","activate")+hidden("generation",str(permission["generation"]))+auth+
                "<button>Begrenzte Dauerfreigabe erteilen</button></form>")
        elif permission["active"]:
            contents += "<p>Die gespeicherte Freigabe gilt nicht für diesen Plan.</p>"
    if not primary_only:
        contents += native_permission_revoke(permission,csrf)
    return contents


def native_batch_page(plan, phrase, csrf, *, fresh_login=False, permission=None):
    contents = native_batch_contents(plan, phrase, csrf, fresh_login=fresh_login, permission=permission)
    return ('<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>JoControl – native Entwicklung</title><link rel="stylesheet" href="/app.css"><main><h1>Gemeinsamer Entwicklungsauftrag</h1>'+
        contents+'<a href="/development">Abbrechen</a></main>').encode("utf-8")


def issue_preview_page(preview, *, csrf=None):
    candidate = preview["candidate"]
    html = ('<!doctype html><html lang="de"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>JoControl · Entwicklungsvorschlag</title><link rel="stylesheet" href="/app.css">'
            '<main><h1>Nächster Entwicklungsvorschlag</h1>'
            '<p>Nur Vorschau, keine Ausführungsberechtigung.</p>'
            '<p>Geprüfte Issues: ' + text(preview["examined"]) +
            ' · Geeignete Vorschläge: ' + text(preview["eligible"]) + '</p>')
    if candidate is None:
        html += '<p>Kein geeigneter strukturierter Vorschlag vorhanden.</p>'
    else:
        html += ('<p><a href="https://github.com/jo-reference-owner/JoTasks/issues/' +
                 text(candidate["issue"]) + '">Issue #' + text(candidate["issue"]) +
                 '</a> · ' + text(candidate["title"]) +
                 ' · Priorität ' + text(candidate["priority"]) + '</p>'
                 '<p>Testdatei: <code>' + text(candidate["test_file"]) + '</code></p>'
                 '<p>Ausgangscommit: <code>' + text(candidate["base_sha"]) + '</code></p>'
                 '<p>Vorschlagsdigest (noch nicht PR-gebunden): <code>' +
                 text(candidate["proposal_sha256"]) + '</code></p>'
                 '<p>Für die tatsächliche Übergabe sind der bestehende Draft-PR '
                 'und die getrennten Scope- und Ausführungsfreigaben erforderlich.</p>')
        if candidate.get("depends_on"):
            html += ('<p>Abgeschlossene Vorgänger: ' +
                     ', '.join('#' + text(n) for n in candidate["depends_on"]) +
                     ' · Nur Bearbeitungsreihenfolge, keine Integrationsfreigabe.</p>')
        hint = preview.get("draft_hint", {})
        suggested = hint.get("decision") == "DRAFT_SUGGESTED"
        value = text(hint["pr"]) if suggested else ""
        if suggested:
            html += ('<p>Passender Arbeits-Draft gefunden: <a href="'
                     + jocontrol_handoff.GITHUB + '/pull/' + value + '">PR #'
                     + value + '</a> · <code>' + text(hint["branch"]) + '</code>. '
                     'Nur Vorschlag; die PR-Bindung wird beim Registrieren neu geprüft.</p>')
        elif hint:
            html += '<p>Kein eindeutig verifizierter Arbeits-Draft vorgeschlagen. PR bitte selbst auswählen.</p>'
        if csrf:
            html += ('<form method="post" action="/development/handoff/issue-register">' +
                     hidden("csrf", csrf) + hidden("issue", candidate["issue"]) +
                     hidden("selection_sha256", candidate["selection_sha256"]) +
                     '<label>Bestehender Arbeits-Draft-PR<input name="pr" inputmode="numeric" '
                     'maxlength="16" value="' + value + '" required></label>'
                     '<label><input type="checkbox" name="scope_ack" value="on" required> '
                     'Diesen Vorschlag und die Testdatei als beantragten Umfang übernehmen. '
                     'Keine Ausführungsfreigabe.</label>'
                     '<button>Pausierten Auftrag registrieren</button></form>')

    return (html + '<a href="/development">Zurück zu JoControl</a></main>').encode("utf-8")


def work_abort_notice(observed):
    from jocontrol_work_pilot import ABORT_CODES
    report = observed.get("abort_report")
    if type(report) is not dict or type(report.get("payload")) is not dict:
        return ""
    payload = report["payload"]
    code = payload.get("code")
    if type(code) is not str or code not in ABORT_CODES:
        return ""
    pr, comment_id = payload.get("trigger_pr"), report.get("comment_id")
    if type(pr) is not int or pr < 1 or type(comment_id) is not int or comment_id < 1:
        return ""
    return ('<p class="meta"><strong>Gemeldeter Work-Abbruch: </strong>'
            + text(ABORT_CODES[code]) + ' · <a href="' + jocontrol_handoff.GITHUB
            + '/pull/' + text(pr) + '#issuecomment-' + text(comment_id)
            + '">Gebundener GitHub-Bericht</a> · Kein unabhängig bestätigter Work-Laufstatus. '
            'Keine Wiederholungsfreigabe.</p>')


def work_event_page(observation, request_id):
    messages = {
        "HEAD_CHANGED_CHECK_CI": "Arbeits-Head geändert. Bestehende CI-Rückmeldung prüfen.",
        "CLAIM_CONFLICT": "Reservierung widerspricht der Vorbereitung. Nicht erneut starten.",
        "CLAIM_OBSERVED": "Reservierung beobachtet. Kein Beweis eines laufenden oder abgeschlossenen Work-Laufs.",
        "EVENT_RECEIPT_UNCONFIRMED": "Ereignis-PR vorhanden, Reservierung nicht beobachtet. Ereignisübernahme durch Work unbestätigt.",
        "NO_OPEN_TRIGGER_OBSERVED": "Kein offener passender Ereignis-PR beobachtet. Ereignisübernahme unbekannt.",
    }
    html = ('<!doctype html><html lang="de"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>JoControl · Work-Übergabe</title><link rel="stylesheet" href="/app.css">'
            '<main><h1>Work-Übergabe prüfen</h1><p><strong>'
            + text(messages.get(observation["decision"], "Status unbekannt."))
            + '</strong></p><p>Nur GitHub-Beobachtung. Work-Laufstatus nicht verfügbar. '
            'Keine Ausführungsberechtigung, keine automatische Wiederholung.</p>'
            '<p>Arbeits-Head: <code>' + text(observation["work_head"]) + '</code></p>')
    for item in observation["trigger_candidates"]:
        html += ('<p>Möglicher Ereignis-PR <a href="' + jocontrol_handoff.GITHUB
                 + '/pull/' + text(item["pr"]) + '">#' + text(item["pr"]) + '</a> · '
                 + text(item["created_at"]) + ' · <code>' + text(item["branch"])
                 + '</code> · <code>' + text(item["head"]) + '</code></p>')
    return (html + '<a href="/development?handoff=' + text(request_id)
            + '">Zurück zum Auftrag</a></main>').encode("utf-8")


def manual_work_form(csrf):
    return panel("Codex / Work / Gemini · Manuelle KI-Übergabe",
                 '<p>Für einen bestehenden Draft-PR in jo-reference-owner/JoTasks. '
                 'Der Auftrag bleibt beim Owner. Nutze einen vorhandenen nativen KI-Zugang; kein automatischer KI-Start.</p>'
                 '<form method="post" action="/development/handoff/start">' +
                 hidden("csrf", csrf) + hidden("request_id", secrets.token_hex(16)) +
                 '<label>Konkrete Aufgabe<input name="title" maxlength="120" required></label>'
                 '<label>Draft-PR-Nummer<input name="pr" inputmode="numeric" maxlength="16" required></label>'
                 '<label>Aktueller PR-Head<input name="parent" minlength="40" maxlength="40" required></label>'
                 '<p><strong>Strukturierter Softwareumfang (nur JoTasks, keine Ausführungsfreigabe)</strong></p>'
                 '<label>Änderungsart<select name="intent" required>' +
                 options({"documentation_only": "Nur Dokumentation (.md)",
                          "test_only": "Nur Python-Tests (test_*.py)"}) +
                 '</select></label>'
                 '<label>Erlaubte Dateien (1–3, je eine pro Zeile)'
                 '<textarea name="paths" maxlength="450" rows="3" required '
                 'placeholder="docs/beispiel.md"></textarea></label>'
                 '<label><input type="checkbox" name="scope_ack" value="on" required> '
                 'Ich bestätige die eingetragenen Dateipfade als beantragten Umfang. '
                 'Dies erteilt keine Berechtigung zur KI-Ausführung.</label>'
                 '<label><input type=\"checkbox\" name=\"monitor\" value=\"on\" checked> ' +
                 'GitHub-Ergebnis automatisch prüfen (ohne KI-Start)</label>' +
                 '<button>Übergabe speichern</button></form>')


def manual_work_detail(job, request_id, csrf, *, approval_ready=False,
                       approval_preview=None):
    record = job["record"]
    if "native_batch_id" in record:
        proof = record.get("proof") or {}
        return panel("Teilauftrag der nativen Entwicklung",
            "<p>Gemeinsamer Auftrag #"+text(record["native_batch_id"])+
            " · PR #"+text(record["pr"])+" · "+text(job.get("status"))+
            " · "+text(proof.get("ci","noch kein Abschluss"))+
            ".</p><p>Nur der gemeinsame Owner-Ablauf bearbeitet diesen Auftrag. Kein manueller Neustart.</p>")
    scope_valid = False
    pr_url = f'{jocontrol_handoff.GITHUB}/pull/{record["pr"]}'
    prompt = (
        f'Aufgabe: {job["title"]}\n'
        f'Ziel: {pr_url} (bestehender Draft-PR)\n'
        f'Erwarteter Ausgangscommit: {record["parent"]}\n'
        'Prüfe den aktuellen Head. Stoppe bei Abweichung. Arbeite nur im beantragten Umfang '
        'und liefere einen getesteten Commit direkt auf diesem Ausgangscommit. '
        'Kein Merge, kein Deployment, keine Hardwareaktion und keine zusätzlichen Modellkosten.\n'
        f'Commit-Trailer: JoTasks-Request: {request_id}\n'
        'Gib die vollständige Commit-SHA und die Nummer des GitHub-PR-CI-Laufs zurück.'
    )
    scope_notice = ""
    if "scope" in record:
        scope = record["scope"]
        try:
            revalidate(scope, pr=record["pr"], parent=record["parent"])
        except (ScopeRejected, KeyError, TypeError):
            prompt = "Gespeicherter Scope ist ungültig. Auftrag NICHT bearbeiten."
            scope_notice = "<p>Fehler: Softwareumfang ungültig. Keine Ausführungsfreigabe.</p>"
        else:
            scope_valid = True
            scope_details = (
                "Strukturierter B0-Softwareumfang (ENTWURF, KEINE AUSFÜHRUNGSFREIGABE):\n"
                "Repository: jo-reference-owner/JoTasks\n"
                "Art: " + scope["intent"] + "\n"
                "Ausschließlich diese Dateien ändern; keine Löschung/Umbenennung:\n"
                + "".join("- " + path + "\n" for path in scope["paths"])
                + "Scope-SHA256: " + scope["proposal_sha256"] + "\n"
                + "Keine automatische KI-/Hardware-/Host-/Provider-Freigabe.\n"
            )
            prompt = prompt.replace(
                "Prüfe den aktuellen Head. Stoppe bei Abweichung.",
                scope_details + "Prüfe den aktuellen Head. Stoppe bei Abweichung."
            )
            prompt = prompt.replace(
                "Gib die vollständige Commit-SHA",
                "Commit-Trailer: JoTasks-Scope: " + scope["proposal_sha256"]
                + "\nGib die vollständige Commit-SHA"
            )
            if (type(record.get("pr_base_sha")) is str and
                    type(record.get("pr_base_ref")) is str):
                prompt = prompt.replace(
                    "Prüfe den aktuellen Head. Stoppe bei Abweichung.",
                    "GitHub-PR-Zielbasis ist fest gebunden an "
                    + record["pr_base_ref"] + " @ "
                    + record["pr_base_sha"] + ".\n"
                    "Prüfe den aktuellen Head. Stoppe bei Abweichung."
                )
            scope_notice = (
                "<p>Strukturierter B0-Umfang (nur Entwurf, kein Grant): "
                + text(scope["intent"]) + " · Prüfsumme <code>"
                + text(scope["proposal_sha256"]) + "</code></p><ul>"
                + "".join("<li><code>" + text(path) + "</code></li>"
                          for path in scope["paths"]) + "</ul>"
            )
            if (type(record.get("pr_base_sha")) is str and
                    type(record.get("pr_base_ref")) is str):
                scope_notice += (
                    "<p>Fest gebundene PR-Zielbasis: <code>" +
                    text(record["pr_base_ref"]) + "</code> @ <code>" +
                    text(record["pr_base_sha"]) + "</code></p>"
                )
    binding = record.get("issue_binding")
    if (type(binding) is dict and type(binding.get("issue")) is int
            and 1 <= binding["issue"] <= 9999999):
        scope_notice += ('<p>Registrierter GitHub-Vorschlag: <a href="' +
                         jocontrol_handoff.GITHUB + '/issues/' + text(binding["issue"]) +
                         '">Issue #' + text(binding["issue"]) + '</a>. '
                         'Keine automatische Ausführungsfreigabe.</p>')
    proof = record.get("proof") or record.get("source_receipt")
    contents = ('<p>Auftrag #' + text(job["id"]) + ' · Kennung ' + text(request_id) +
                ' · <a href="' + text(pr_url) + '">GitHub-Draft-PR</a></p>')
    if proof:
        # The owner already observed the bound delivery. Do not invite a second
        # model invocation of the original request against its stale parent.
        if job.get("status") == "done" and proof.get("ci") == "passed":
            contents += ('<p><strong>Auftrag abgeschlossen.</strong> '
                         'Der gespeicherte GitHub-Nachweis gehört zu diesem Auftrag. '
                         'Keinen neuen KI-Auftrag daraus starten.</p>')
        else:
            contents += ('<p><strong>Quellcode bereits bestätigt.</strong> '
                         'GitHub-Ergebnis prüfen; den ursprünglichen KI-Auftrag '
                         'nicht erneut starten. Für eine notwendige Korrektur '
                         'einen neuen, abgegrenzten Auftrag verwenden.</p>')
    elif work_pilot.FIELD in record:
        # A prepared Work request must not be offered as a fresh manual
        # invocation, even if its stored metadata cannot be displayed.
        contents += '<p>Work-Vorbereitung vorhanden. Diesen Auftrag nicht erneut manuell starten.</p>'
    else:
        contents += (
            '<label for="work-prompt">Auftragstext für Codex, ChatGPT Work oder Gemini</label>' +
            '<textarea id="work-prompt" readonly rows="8">' + text(prompt) + '</textarea>' +
            '<div class="handoff-copy"><button type="button" id="copy-work-prompt" hidden>' +
            'Auftrag kopieren</button><span id="copy-work-status" role="status" ' +
            'aria-live="polite"></span></div>')
    contents += scope_notice
    if scope_valid and job.get("status") == "paused" and "approval" not in record:
        if approval_ready:
            if (type(approval_preview) is dict and
                    approval_preview.get("decision") == "PREVIEW_ONLY_NO_APPROVAL"
                    and approval_preview.get("request_id") == request_id
                    and approval_preview.get("proposal_sha256") ==
                        record["scope"]["proposal_sha256"]):
                contents += (
                    '<p><strong>Lokale Scope-Freigabe – erneute Anmeldung nötig</strong></p>'
                    '<p>Bestätigt wird ausschließlich die Speicherung des '
                    'beantragten Dokumentations- oder Testdateiumfangs. '
                    'Keine KI, keine Hardware und kein Deployment werden gestartet.</p>'
                    '<p>Repository: <code>' + text(approval_preview["repository"]) +
                    '</code> · Ausgangscommit <code>' +
                    text(approval_preview["base_sha"]) + '</code></p>'
                    '<p>Art: ' + text(approval_preview["intent"]) + '</p><ul>' +
                    "".join('<li><code>' + text(p) + '</code></li>'
                            for p in approval_preview["paths"]) + '</ul>'
                    '<p>Zur Bestätigung exakt diesen Text eingeben: <code>' +
                    text(approval_preview["confirmation"]) + '</code></p>'
                    '<form method="post" action="/development/approval/confirm">' +
                    hidden("csrf", csrf) + hidden("request_id", request_id) +
                    '<label>Bestätigungstext<input name="confirmation" '
                    'autocomplete="off" maxlength="90" required></label>'
                    '<label>JoTasks-Passwort erneut eingeben'
                    '<input type="password" name="password" '
                    'autocomplete="current-password" minlength="12" '
                    'maxlength="256" required></label>'
                    '<button>Nur Softwareumfang lokal bestätigen</button></form>'
                    '<small>Diese Bestätigung gilt nur für den angezeigten Umfang. '
                    'Sie ist kein KI-Startrecht. Die Vorschau läuft nach zwei '
                    'Minuten ab.</small>'
                )
            else:
                contents += (
                    '<form method="post" action="/development/approval/preview">' +
                    hidden("csrf", csrf) + hidden("request_id", request_id) +
                    '<button>Lokale Umfangsbestätigung prüfen</button></form>'
                    '<small>Geschützte Vorschau, anschließend JoTasks-Passwort '
                    'erneut bestätigen. Kein Modellstart.</small>'
                )
        else:
            contents += (
                '<p>Lokale Freigabe noch gesperrt: Der geschützte '
                'Hostschlüssel ist nicht bereitgestellt. '
                'Es wird keine Freigabe ohne diesen Schlüssel erstellt.</p>'
            )
    audit = record.get("approval")
    if type(audit) is dict and audit.get("schema") == "jocontrol-scoped-local-approval-b1c-v1":
        contents += (
            "<p>Lokale B1c-Umfangsbestätigung erfasst · "
            "noch keine Software-Ausführung oder Anbieterfreigabe. "
            "Token-/Kosten- und Sandbox-Gates bleiben gesperrt.</p>"
        )
    if work_pilot.FIELD in record and not proof and job.get("status") == "paused":
        prepared = work_pilot.export_preparation(job, request_id)
        if prepared is None:
            contents += '<p>Work-Vorbereitung nicht verifizierbar. Nicht übergeben.</p>'
        else:
            observed = work_pilot.verified_observation(job, request_id)
            if observed is not None:
                contents += ('<p><strong>Letzte automatische Ereignisprüfung: </strong>'
                             + text(work_pilot.OBSERVATION_LABELS[observed["decision"]])
                             + ' · Prüfbeginn ' + text(observed["checked"])
                             + ' · Nur gespeicherte Beobachtung, keine Start- oder Wiederholungsfreigabe.</p>')
                contents += work_abort_notice(observed)
                if observed["trigger_prs"]:
                    contents += '<p>Beobachtete Ereignis-PRs: ' + ", ".join(
                        '<a href="' + jocontrol_handoff.GITHUB + '/pull/' + text(n)
                        + '">#' + text(n) + '</a>' for n in observed["trigger_prs"]) + '</p>'
            else:
                contents += '<p>Automatische Ereignisprüfung: noch kein verifizierter gespeicherter Abgleich.</p>'
            contents += (
                '<p><strong>Work-Pilot vorbereitet – keine Ausführungsfreigabe</strong></p>'
                '<p>Gespeicherte Bindung, kein frischer GitHub-Nachweis. '
                'Nur über die gesonderte, ausdrücklich vom Betreiber bestätigte Work-Konfiguration verwenden. '
                'Keine Zugangsdaten übertragen.</p>'
                '<label for="work-preparation">Einmalige Konfigurationsdaten</label>'
                '<textarea id="work-preparation" readonly rows="12">'
                + text(json.dumps(prepared, ensure_ascii=True, indent=2, sort_keys=True))
                + '</textarea>'
                '<p>Vor jeder Reservierung vollständigen, exakt gepinnten Quellstand übernehmen, '
                'Datei-/Tree-Prüfsummen, Offline-Isolation und unveränderte Basistests bestätigen. '
                'Vor jedem Start müssen Work-Status, PR-Bindung und Reservierung erneut geprüft werden. '
                'Bei Abbruch oder unklarem Ergebnis kein automatischer Wiederholungsversuch.</p>'
                '<form method="post" action="/development/handoff/work-event">'
                + hidden("csrf", csrf) + hidden("request_id", request_id)
                + '<button>Work-Übergabe und Reservierung prüfen</button></form>')
    elif (work_pilot.FIELD not in record
          and scope_valid and not proof and job.get("status") == "paused"
          and record.get("monitor") is True
          and record.get("pr_base_ref") == work_pilot.TARGET
          and record["scope"]["intent"] == "test_only"
          and len(record["scope"]["paths"]) == 1
          and work_pilot._scope_audit_matches(record, request_id)):
        contents += ('<form method="post" action="/development/handoff/work-prepare">'
                     + hidden("csrf", csrf) + hidden("request_id", request_id) +
                     '<button>Work-Pilot einmalig vorbereiten</button></form>'
                     '<p>Speichert nur die gebundenen Konfigurationsdaten; startet keine KI.</p>')
    if record.get("monitor") is not True:
        monitor_label = 'nicht aktiviert; bestehender Auftrag bleibt unverändert'
    elif job.get("status") == "paused":
        monitor_label = 'aktiv (nur lesende GitHub-Abfragen)'
    else:
        monitor_label = 'beendet; keine automatische Abfrage für diesen Status'
    contents += '<p>GitHub-Überwachung: ' + monitor_label + '</p>'
    head = proof["head"] if proof else ""
    run = proof["run"] if proof and proof["run"] is not None else ""
    if proof:
        label = {"passed": "CI bestanden", "failed": "CI fehlgeschlagen",
                 "pending": "CI ausstehend"}[proof["ci"]]
        contents += ('<p>Letzter GitHub-Abgleich: ' + text(proof["checked"]) + ' · ' +
                     text(label) + ' · Commit <code>' + text(head) + '</code>')
        if run:
            run_url = f'{jocontrol_handoff.GITHUB}/actions/runs/{run}'
            contents += ' · <a href="' + text(run_url) + '">CI-Lauf öffnen</a>'
        else:
            contents += ' · Quellcode bestätigt, kein zugeordneter CI-Lauf.'
        contents += '</p>'
        if proof["ci"] == "failed":
            detail = proof.get("diagnostic_code")
            if type(detail) is not str or detail not in CI_FAILURE_DETAILS:
                detail = "CI_CAUSE_UNKNOWN"
            contents += '<p class="meta">' + text(CI_FAILURE_DETAILS[detail]) + '</p>'
            contents += recovery_notice(job.get("status"), detail)
        elif proof["ci"] == "pending":
            contents += recovery_notice(job.get("status"), "CI_PENDING")
    else:
        contents += '<p>Wartet auf GitHub-Rückmeldung.</p>'
    contents += ('<form method="post" action="/development/handoff/auto-check">' +
                 hidden("csrf", csrf) + hidden("request_id", request_id) +
                 '<button>GitHub-Commit und CI automatisch prüfen</button></form>' +
                 '<p>JoControl sucht den aktuellen PR-Head und den passenden CI-Lauf. ' +
                 'Ohne eindeutigen, geprüften Nachweis bleibt der Auftrag offen.</p>')
    contents += ('<form method="post" action="/development/handoff/check">' +
                 hidden("csrf", csrf) + hidden("request_id", request_id) +
                 '<label>Gelieferte Commit-SHA<input name="head" minlength="40" maxlength="40" required value="' +
                 text(head) + '"></label>'
                 '<label>Nummer des PR-CI-Laufs<input name="run" inputmode="numeric" maxlength="16" required value="' +
                 text(run) + '"></label><button>GitHub-Rückmeldung prüfen</button></form>')
    return panel("Manueller KI-Auftrag", contents)


def filter_links(selected):
    return ('<nav aria-label="Auftragsfilter">' + " · ".join(
        '<a href="/development?filter=' + key + '"' +
        (' aria-current="page"' if key == selected else '') + '>' + label + '</a>'
        for key, label in FILTER_LABELS.items()) + '</nav>')


LEGACY_SYNC_LABELS = {
    "unsent": ("Noch nicht übermittelt", "Automatischer Sendeversuch bei aktiver GitHub-Synchronisation vorgesehen."),
    "uncertain": ("Kommentar unklar", "Nur Nachweisabgleich, kein erneutes Senden. Bleibt der Nachweis aus, ist eine Prüfung erforderlich."),
    "label_pending": ("Status offen", "Kommentar lokal bestätigt; Statuslabel kann automatisch erneut abgeglichen werden."),
    "complete": ("Lokal als übermittelt gespeichert", "Kein aktueller GitHub-Live-Nachweis."),
    "invalid_ref": ("Ungültiger Auftragsverweis", "Prüfung erforderlich; kein automatischer Versand."),
    "unknown": ("Übermittlungszustand unbekannt", "Prüfung erforderlich; keine bestätigte Übermittlung."),
}


def legacy_sync_panel(snapshot):
    sync = snapshot.get("legacy_github_sync")
    if type(sync) is not dict or sync.get("available") is not True:
        return panel("GitHub-Rückmeldungen", "<p>Übermittlungszustand nicht verfügbar.</p>")
    counts = sync.get("counts")
    if type(counts) is not dict or any(type(counts.get(k)) is not int or counts[k] < 0
                                      for k in LEGACY_SYNC_LABELS):
        return panel("GitHub-Rückmeldungen", "<p>Übermittlungszahlen nicht bestätigt.</p>")
    body = ("<p>Gespeicherte Rückmeldungszustände aller beendeten GitHub-Aufträge, "
            "unabhängig vom Auftragsfilter. Kein aktueller Verbindungs- oder Freigabenachweis.</p>")
    for key, (label, description) in LEGACY_SYNC_LABELS.items():
        body += item(label + ": " + str(counts[key]), description)
    expected = sum(counts[k] for k in ("uncertain","invalid_ref","unknown"))
    attention = sync.get("attention")
    if (type(sync.get("attention_total")) is int and sync["attention_total"] == expected
            and type(attention) is list):
        body += "<p>Ungeklärt / zu prüfen: " + text(expected) + "</p>"
        for entry in attention[:10]:
            if (type(entry) is dict and type(entry.get("id")) is int
                    and type(entry.get("phase")) is str
                    and entry["phase"] in ("uncertain","invalid_ref","unknown")):
                body += item("Auftrag #" + str(entry["id"]), LEGACY_SYNC_LABELS[entry["phase"]][0])
        if expected > 10:
            body += '<p class="meta">Nur die ersten 10 ungeklärten Einträge werden angezeigt.</p>'
    else:
        body += "<p>Liste ungeklärter Einträge nicht bestätigt.</p>"
    return panel("GitHub-Rückmeldungen", body)


def render(snapshot, planner, providers, *, job_filter="all", pending=(), csrf="",
           handoff=None, handoff_id="", approval_ready=False,
           approval_preview=None, native_connection=None, correction_ready=False, native_permission=None,
           native_confirmation=None, prepared_worklist=None):
    """Return a bounded HTML dashboard with forms for the authenticated owner."""
    if (type(snapshot) is not dict or snapshot.get("source") != "jotasks_sqlite_read_only"
            or type(snapshot.get("jobs")) is not list
            or type(snapshot.get("counts")) is not dict
            or type(planner) is not dict or planner.get("schema") != "jocontrol-preview-v1"
            or planner.get("mode") != "read_only_dry_run"
            or type(providers) not in (tuple, list)):
        raise ValueError("INVALID_DEVELOPMENT_SNAPSHOT")

    counts = snapshot["counts"]
    worker = snapshot.get("worker") or {}
    state = {"active": "aktiv", "inactive": "inaktiv", "failed": "Fehler",
             "activating": "startet", "deactivating": "stoppt"}.get(
                 worker.get("state"), "unbekannt")
    rows = []
    focus_rows = []
    focus = snapshot.get("current_development")
    entries = [(job, False) for job in snapshot["jobs"][:30]]
    if isinstance(focus, dict):
        entries.insert(0, (focus, True))
    active_focus = (isinstance(focus, dict)
                    and focus.get("status") in ("queued", "running"))
    auto_refresh = (not csrf and active_focus and handoff is None and job_filter == "all"
                    and snapshot.get("job_page", 1) == 1)
    for job, is_focus in entries:
        if not isinstance(job, dict):
            continue
        status = job.get("status")
        label = {
            "running": "läuft", "queued": "geplant", "paused": "pausiert",
            "done": "erledigt", "failed": "fehlgeschlagen",
            "cancelled": "abgebrochen"}.get(status, "unbekannt")
        outcome = job.get("last_outcome", "")
        project = job.get("native_project")
        work_unconfirmed = (job.get("kind")=="native_project_development_v1"
                            and status=="failed" and outcome=="PROJECT_WORK_REPLY_NOT_OBSERVED"
                            and type(project) is dict and project.get("provider")=="work"
                            and project.get("phase")=="failed")
        if work_unconfirmed:label="Work-Rückmeldung fehlt"
        if job.get("kind")=="native_development_plan_v1" and status=="done":
            label="Plan erstellt · Entwicklung noch nicht ausgeführt"
        if job.get("kind") == "codex_owner_v1" and status == "done" and outcome == "delivered":
            label = "GitHub bestätigt" if job.get("delivery_pr_url") else "Lieferbeleg unvollständig"
        heading = "#" + str(job.get("id", "?")) + " · " + str(job.get("title", ""))
        desc = (str(job.get("kind", "")) + " · " + label + " · Priorität " +
                str(job.get("priority", "?")) + " · Letzter Lauf: " + str(outcome))
        extra = ""
        blocker = job.get("provider_blocker")
        blockers = PROVIDER_BLOCKERS
        if type(blocker) is str and blocker in blockers:
            prefix = "Blockierung: " if status in ("paused", "failed") else "Letzte dokumentierte Blockierung: "
            extra += '<p class="meta">' + text(prefix + blockers[blocker]) + '</p>'
        sync_state = job.get("legacy_sync_state")
        if type(sync_state) is str and sync_state in LEGACY_SYNC_LABELS:
            sync_label, sync_detail = LEGACY_SYNC_LABELS[sync_state]
            extra += '<p class="meta">' + text("GitHub-Rückmeldung: " + sync_label + ". " + sync_detail) + '</p>'
        url = job.get("delivery_pr_url")
        # Defense-in-depth even if a future adapter accidentally loses its
        # strict allowlist for verified completion links.
        if (isinstance(url, str) and
                url.startswith("https://github.com/jo-reference-owner/jotasks-reference-smoke/pull/") and
                url.rsplit("/", 1)[-1].isdigit()):
            extra += '<a target="_blank" rel="noopener noreferrer" href="' + text(url) + '">GitHub-PR öffnen</a>'
        handoff_ref = job.get("handoff_id")
        if job.get("kind") == jocontrol_handoff.KIND and "project_review" in job:
            reviewed = job["project_review"]
            if type(reviewed) is dict and reviewed.get("decision") == "REGISTERED_PAUSED_NO_AUTHORITY":
                desc = "pausiert · Projektumfang registriert, kein Startrecht"
                extra += ('<p class="meta">' + text(reviewed["repository"]) +
                          ' · Issue #' + text(reviewed["issue"]) +
                          ' · Arbeits-PR #' + text(reviewed["work_pr"]) +
                          ' · ' + text(reviewed["test_file"]) + '</p>')
                if reviewed.get("scope_audit")=="recorded":
                    extra += '<p>Lokaler Umfangsnachweis gespeichert. Ausführung weiterhin gesperrt.</p>'
                elif reviewed.get("scope_audit")=="available" and csrf:
                    extra += ('<form method="post" action="/development/project-scope/preview">'+
                              hidden("csrf",csrf)+hidden("job_id",job["id"])+
                              '<button>Projektumfang lokal bestätigen</button></form>')

            else:
                extra += '<p class="meta">Projektprüfung nicht verifizierbar. Kein Startrecht.</p>'
        elif job.get("kind") == jocontrol_handoff.KIND and handoff_ref:
            # Job lifecycle and the last observed CI outcome are distinct.
            if status == "paused":
                message = {
                    "failed": "GitHub-CI fehlgeschlagen – Korrektur prüfen; kein automatischer KI-Neustart.",
                    "pending": "GitHub-CI läuft oder wartet",
                }.get(outcome, "Wartet auf Rückmeldung aus der manuellen KI-Übergabe")
                desc = "pausiert · " + message
                from jocontrol_work_pilot import OBSERVATION_LABELS
                observed = job.get("work_event_observation")
                if (type(observed) is dict and type(observed.get("decision")) is str
                        and observed["decision"] in OBSERVATION_LABELS
                        and type(observed.get("checked")) is str):
                    extra += ('<p class="meta">Letzte Ereignisprüfung: '
                              + text(OBSERVATION_LABELS[observed["decision"]])
                              + ' · ' + text(observed["checked"])
                              + ' · Kein Startrecht.</p>')
                    extra += work_abort_notice(observed)
            elif status == "done" and outcome == "done":
                desc = "erledigt · GitHub-CI bestanden (letzter gespeicherter Abgleich)"
            elif status == "cancelled":
                desc = "abgebrochen · Keine weitere Bearbeitung dieses Auftrags."
            extra += '<a href="/development?handoff=' + text(handoff_ref) + '">Übergabe öffnen</a>'
        elif status in ("paused", "failed") and not work_unconfirmed and not (type(blocker) is str and blocker in blockers):
            extra += '<p class="meta">Keine bestätigte Fehler- oder Pausenursache in dieser Übersicht.</p>'
        if not handoff_ref:
            # Only the read-only adapter's matching owner receipt supplies a
            # provider diagnostic. Raw result text never enters this policy.
            reason = blocker if job.get("kind") == "codex_owner_v1" else None
            if type(reason) is not str or reason not in blockers:
                reason = None
            if not work_unconfirmed:extra += recovery_notice(status, reason)
            draft = job.get("correction_draft")
            if (reason == "FUNCTIONAL_TEST_REJECTED" and status == "paused"
                    and type(draft) is dict and draft.get("schema") == "jotasks-correction-draft-v1"
                    and draft.get("execution_authorized") is False
                    and draft.get("retry_authorized") is False):
                extra += ('<details><summary>Korrekturentwurf (nicht freigegeben)</summary>'
                          '<p>Ursprungsauftrag #' + text(draft["job_id"]) +
                          ' · Datei ' + text(", ".join(draft["allowed_files"])) +
                          ' · Funktionsablehnung: ' + text(draft["error_class"]) +
                          '</p><p>Ausgangscommit <code>' + text(draft["parent_sha"]) +
                          '</code> · Kandidat SHA-256 <code>' + text(draft["source_sha256"]) +
                          '</code></p><p>Entwurf SHA-256 <code>' + text(draft["draft_sha256"]) +
                          '</code></p><p>Pflicht: ursprünglicher 157-Fälle-Prüfer und exakte CI. '
                          'Keine Wiederholung, keine Ausführung, kein neuer Grant.</p>')
                registration = job.get("correction_registration")
                label = {"registered_blocked": "Dauerhaft registriert · 0 Ausführungsversuche",
                         "preview_only": "Nur Vorschau · kein gespeicherter Korrekturauftrag",
                         "conflict_blocked": "Gespeicherter Entwurf weicht ab · gesperrt"}
                extra += '<p>' + text(label.get(registration, "Registrierung nicht bestätigt")
                    if type(registration) is str else "Registrierung nicht bestätigt") + '</p>'
                consent=job.get("correction_consent")
                if registration=="registered_blocked":
                    if consent=="recorded_blocked":
                        extra += '<p>Zustimmung erfasst · Ausführung gesperrt.</p>'
                    elif consent=="not_recorded" and correction_ready is True and csrf:
                        extra += ('<form method="post" action="/development/correction/preview">' +
                            hidden("csrf",csrf) + hidden("job_id",draft["job_id"]) +
                            '<button>Korrekturzustimmung prüfen</button></form>')
                    else:
                        extra += '<p>Zustimmung nicht verfügbar oder gesperrt.</p>'
                extra += '</details>'
            elif reason == "FUNCTIONAL_TEST_REJECTED" and status == "paused":
                extra += '<p class="meta">Kein gebundener Korrekturentwurf: vollständiger Vertragsnachweis fehlt.</p>'
        draft=job.get("native_plan")
        if type(draft) is dict:
            extra+="<p>Entwicklungsziel: "+text(draft["goal"])+"</p>"
            plan=draft["plan"]
            if plan is not None:
                extra+="<p>Gemini-Vorschlag · noch keine Entwicklungsfreigabe.</p>"
                if plan["status"]=="unsupported":extra+="<p>"+text(plan["reason"])+"</p>"
                else:
                    for task in plan["tasks"]:
                        extra+=panel(task["id"]+" · "+task["title"],
                            "<p>"+text(task["objective"])+"</p><p>Datei: <code>"+text(task["test_file"])+
                            "</code> · Priorität "+text(task["priority"])+" · Voraussetzungen: "+
                            text(", ".join(task["depends_on"]) or "keine")+"</p><p>Pflichtprüfungen: "+
                            text(", ".join(NATIVE_TEST_PROFILES[task["test_file"]]["mutations"]))+"</p>")
                    if draft["phase"]=="review" and status=="done" and csrf:
                        extra+=('<p>Nur die oben angezeigten Teilaufgabentitel, Testziele, Testdateien, Prioritäten und '
                            'Abhängigkeiten werden im öffentlichen Repository jo-reference-owner/JoTasks veröffentlicht. '
                            'Der ursprüngliche private Zieltext wird nicht übertragen. '
                            'GitHub kann die reguläre CI auslösen. Bitte prüfe die Aufgaben auf private Angaben.</p>'
                            '<form method="post" action="/development/native/prepare-drafts">'+hidden("csrf",csrf)+
                            hidden("job_id",job["id"])+hidden("plan_sha256",draft["plan_sha256"])+
                            '<button type="submit" name="public_ack" value="on">Teilaufgaben öffentlich vorbereiten</button></form>')
                    elif draft["phase"]=="prepared":
                        extra+="<p>Arbeitsaufträge vorbereitet. Noch kein Entwicklungsstart.</p>"
                        for item_data in draft.get("prepared_tasks",[]):
                            if all(type(item_data.get(k)) is int and 1<=item_data[k]<=9999999 for k in ("issue","pr")):
                                extra+='<p>Issue #'+text(item_data["issue"])+' · <a href="https://github.com/jo-reference-owner/JoTasks/pull/'+text(item_data["pr"])+'">Draft-PR #'+text(item_data["pr"])+'</a></p>'
                        if csrf and not active_focus:
                            if is_focus and type(native_confirmation) is dict:
                                if native_confirmation.get("ready") is True:
                                    extra += native_batch_contents(
                                        native_confirmation["plan"], native_confirmation["phrase"], csrf,
                                        fresh_login=native_confirmation["fresh_login"],
                                        permission=native_confirmation["permission"], primary_only=True)
                                else:
                                    extra += '<p role="status">Die genaue Ausführungsprüfung ist momentan nicht verfügbar. Kein Auftrag gestartet. <a href="/development">Erneut prüfen</a></p>'
                            else:
                                extra+='<form method="post" action="/development/native/preview">'+hidden("csrf",csrf)+hidden("expected_batch_sha256",draft["prepared_batch_sha256"])+'<button>Vorbereitete Teilaufträge prüfen und starten</button></form>'
                    elif draft["phase"] in ("prepare_ready","preparing") and status in ("queued","running"):
                        extra+="<p>Öffentliche Auftragsvorbereitung läuft. Kein Gemini-Entwicklungsstart.</p>"
                    elif draft["phase"]=="prepare_failed" or status=="failed":
                        extra+="<p>Vorbereitung unvollständig. Bitte den letzten Stand prüfen. Keine automatische Wiederholung.</p>"
                        for event in draft.get("public_progress",[]):
                            label="Issue #" if "issue" in event else "Draft-PR #"
                            extra+="<p>"+text(event["task"])+" · "+label+text(event.get("issue",event.get("pr")))+"</p>"
                        unconfirmed=draft.get("pending_write")
                        if unconfirmed:
                            labels={"issue_intent":"Issue","blob_intent":"Git-Blob","tree_intent":"Git-Baum",
                                    "commit_intent":"Commit","ref_intent":"Branch","pr_intent":"Draft-PR"}
                            extra+="<p>"+text(unconfirmed["task"])+" · "+labels[unconfirmed["event"]]+" unbestätigt. Auf GitHub abgleichen.</p>"
                        if draft.get("config_event")=="config_switch_intent":
                            extra+="<p>Konfigurationswechsel unbestätigt. Aktive Konfiguration mit Sicherung und Plan abgleichen.</p>"
                        elif draft.get("config_event")=="config_installed":
                            extra+="<p>Konfigurationswechsel protokolliert. Abschluss der Vorbereitung unbestätigt.</p>"
        if type(project) is dict:
            from ops.runner.native_systemd import PROJECTS
            repos={p["repository"] for p in PROJECTS.values()}
            repo=project["project"]
            order=project.get("order")
            if type(order) is dict:
                extra += "<p>"+text(order["goal"])+"</p>"
                extra += "<p><strong>"+text(str(len(order["completed"]))+" von "+str(order["total"])+" Teilaufträgen abgeschlossen")+"</strong></p>"
                if order.get("next_goal"):
                    extra += "<p>Nächster Teilauftrag: "+text(order["next_goal"])+"</p>"
                elif len(order["completed"])<order["total"]:
                    extra += "<p>Teilauftrag "+text(order["index"]+1)+": "+text(project["goal"])+"</p>"
                if repo in repos:
                    for done_step in order["completed"]:
                        target=PROJECTS.get(done_step.get("project"),{}).get("repository",repo)
                        if target not in repos:continue
                        extra += ('<p><a href="https://github.com/'+text(target)+'/pull/'+text(done_step["pr"])+'">Teil-Ergebnis</a> · '
                                  '<a href="https://github.com/'+text(target)+'/actions/runs/'+text(done_step["main_run"])+'">Hauptversion geprüft</a></p>')
            else:
                extra += "<p>"+text(project["goal"])+"</p>"
            if project.get("reviewed_pr_integration"):
                extra += "<p>Vorhandener geprüfter PR – kein KI-Aufruf.</p>"
            else:
                extra += "<p>KI: "+text({"gemini":"Gemini","codex":"Codex","work":"ChatGPT Work","copilot":"GitHub Copilot","mistral":"Mistral Vibe"}.get(project.get("provider","gemini"),"Nicht bestätigt"))+"</p>"
            native_switch=project.get("native_switch")
            if type(native_switch) is dict:
                names={"gemini":"Gemini","codex":"Codex"}
                extra += "<p>Automatischer Anbieterwechsel: "+text(names.get(native_switch.get("from"),"?")+" → "+names.get(native_switch.get("to"),"?"))+". Ursprünglicher Planungsaufruf beendet; gleicher Auftrag und Quellstand.</p>"
            switch=project.get("planning_switch")
            if type(switch) is dict:
                names={"gemini":"Gemini","codex":"Codex"}
                extra += "<p>Planung: "+text(names.get(switch.get("from"),"?")+" → "+names.get(switch.get("to"),"?"))+"; ursprünglicher Versuch beendet.</p>"
                if project.get("decomposing"):
                    extra += "<p>Ersatzplanung nutzt denselben geprüften Quellstand und denselben Testumfang.</p>"
            if project.get("decomposing"):
                if project.get("planned_total"):
                    extra += "<p>"+text(str(project["planned_total"])+" Teilziele geplant und formal geprüft")+"</p>"
                else:
                    extra += "<p>KI-Planung des Gesamtziels; noch keine Codeänderung.</p>"
            if type(order) is dict and order.get("planned") is True:
                extra += "<details><summary>Geplante Teilziele</summary><ol>"+ "".join(
                    "<li>"+text(g)+"</li>" for g in order["objectives"])+"</ol></details>"
            if project.get("routing") in ("manual","implementation","documentation","general","review","local-unavailable"):
                reason={"manual":"Manuell gewählt","implementation":"Automatisch gewählt: Programmierung und Tests",
                        "documentation":"Automatisch gewählt: Dokumentation und Konzept",
                        "general":"Automatisch gewählt: allgemeiner Entwicklungsauftrag",
                        "review":"Automatisch gewählt: Analyse und Qualitätsprüfung",
                        "local-unavailable":"Automatisch gewählt: bevorzugte KI lokal nicht einsatzbereit"}[project["routing"]]
                extra += "<p>"+text(reason)+"</p>"
            phase_label={"review_catalog":"Vorhandener PR wird gegen Freigabe geprüft",
                         "review_ci":"Exakte PR-Prüfung wird bestätigt",
                         "review_ready_observe":"Bereitschaft des Entwurfs wird beobachtet",
                         "catalog":"Quellcode wird ermittelt","planning":"Auftrag wird geplant",
                         "decompose_catalog":"Quellen für Gesamtplanung werden ermittelt",
                         "decomposing":"KI zerlegt Gesamtauftrag in Teilziele",
                         "decompose_ready":"Teilziele geprüft – nächste Aktion wird vorbereitet","work_wait":"Work-Vorschlag wird erwartet",
                         "edit_ready":"Entwicklung vorbereitet","editing":"Codeänderung wird entwickelt",
                         "compound_plan_ready":"Großer Auftrag – Teilplanung vorbereitet",
                         "compound_planning":"KI plant unabhängige Arbeitspakete",
                         "compound_part_ready":"Nächstes Arbeitspaket vorbereitet",
                         "compound_editing":"Arbeitspaket wird bearbeitet",
                         "compound_assembled":"Alle Teile für gemeinsame Prüfung zusammengestellt",
                         "publishing":"Entwurf wird erstellt oder überarbeitet","await_ci":"Automatische Prüfung läuft",
                         "repair_ready":"Fehler erkannt – automatische Nacharbeit vorbereitet",
                         "repairing":"Automatische Fehlerkorrektur läuft",
                         "merge_ready":"Geschützte Übernahme wird geprüft",
                         "merge_observe":"Merge-Ergebnis wird unabhängig überprüft",
                         "await_main_ci":"Hauptversion wird erneut getestet",
                         "rollback_ready":"Rückbau wird vorbereitet",
                         "rollback_preparing":"Rückbauentwurf wird erstellt",
                         "order_wait":"Teilauftrag geprüft – wartet auf die nächste verfügbare KI",
                         "done":"Hauptversion geprüft" if project.get("integration") else "Geprüfter Entwurf liegt vor",
                         "failed":"Bearbeitung beendet"}
            extra += "<p>"+text(phase_label.get(project["phase"],"Status unbekannt"))+"</p>"
            compound=project.get("compound")
            if type(compound) is dict and type(compound.get("total")) is int and compound["total"]>0:
                extra += "<p>"+text(str(compound["completed"])+" von "+str(compound["total"])+" Arbeitspaketen vorbereitet; gemeinsame CI-Prüfung aller Änderungen.")+"</p>"
            if project.get("context_replan"):
                extra += "<p>Zu großer Quellcode-Kontext: einmalige kleinere Dateiauswahl für das unveränderte Gesamtziel.</p>"
            if project.get("test_correction"):
                extra += "<p>Testschutz hat einen Vorschlag abgelehnt. Einmalige Korrektur im unveränderten Auftragsumfang.</p>"
            if (csrf and project.get("provider")=="work" and type(project.get("work_pr")) is int
                    and 1<=project["work_pr"]<=9999999):
                extra += '<p><a href="https://github.com/jo-reference-owner/JoTasks/pull/'+text(project["work_pr"])+'">Gespeicherte Work-Übergabe prüfen</a></p>'
            if type(project.get("repairs")) is int and project["repairs"]>0:
                extra += "<p>"+text("Automatische Korrekturrunde "+str(project["repairs"]))+"</p>"
            if repo in repos and type(project.get("pr")) is int and project["pr"]>0:
                extra += '<p><a href="https://github.com/'+text(repo)+'/pull/'+text(project["pr"])+'">Ergebnis öffnen</a></p>'
            if repo in repos and type(project.get("run")) is int and project["run"]>0:
                extra += '<p><a href="https://github.com/'+text(repo)+'/actions/runs/'+text(project["run"])+'">'+("Bestandene CI" if project.get("ci_passed") else "Fehlgeschlagene CI")+'</a></p>'
            if project.get("delivery_uncertain"):
                extra += "<p>Ein GitHub-Schreibschritt ist nicht bestätigt. Keine automatische Wiederholung.</p>"
            if project.get("integration"):
                if project.get("numeric_guard_integration"):
                    extra += "<p>Zusätzlich erlaubt: reine Zahlen-Schutzprüfungen in Diagramm und Messdatenvergleich.</p>"
                extra += ("<p>Freigabe: exakt geprüfter vorhandener PR; keine weiteren Dateiänderungen, keine Installation.</p>" if project.get("reviewed_pr_integration") else
                          "<p>Freigabe: begrenzte JoDiag-Offline-Zahlenkorrektur und neue Tests; geschützter Merge, keine Installation.</p>"
                          if project.get("numeric_code_integration") and not project.get("data_guard_integration") else
                          "<p>Freigabe: begrenzte JoData-Offline-Eingabeprüfung und neue Tests; keine Löschung oder Installation.</p>" if project.get("data_guard_integration") else
                          "<p>Freigabe: ausschließlich neue Testdatei im freigegebenen Offline-Umfang, geschützter Merge, keine Installation.</p>")
                if project.get("context_recovered"):
                    extra += "<p>Fehlender Quellcode-Kontext ergänzt. Neuer Bearbeitungsschritt mit derselben ursprünglichen Freigabe.</p>"
                if project.get("scope_correction"):
                    extra += "<p>Ein abgelehnter Vorschlag wird innerhalb der unveränderten Freigabe einmal gezielt korrigiert.</p>"
                details={"historical_scope":"Frühere Ablehnung ohne gespeicherte Detailkategorie",
                         "edit_target":"Falsche oder mehrere Zieldateien","syntax":"Python-Syntax oder Größe",
                         "imports":"Nicht zugelassener Import","top_level":"Nicht erlaubter Modulaufbau",
                         "class":"Nicht erlaubter Klassenaufbau","method":"Nicht erlaubter Testmethodenaufbau",
                         "structure":"Nicht erlaubte Python-Struktur","local":"Nicht erlaubter lokaler Name",
                         "attribute":"Nicht erlaubter Attributzugriff","call":"Nicht erlaubter Funktionsaufruf",
                         "assertion":"Fehlender Funktionsaufruf oder fehlende Assertion",
                         "edit_format":"Ungültiges Änderungsformat","edit_context":"Quellcode-Ausschnitt nicht eindeutig",
                         "missing_test":"Regressionstest fehlt","existing_test":"Bestehender Test verändert",
                         "source_paths":"Nicht erlaubte Zieldatei","source_scope":"Nicht erlaubte Programmänderung"}
                if project.get("scope_diagnostic") in details:
                    extra += "<p>Prüfhinweis: "+text(details[project["scope_diagnostic"]])+"</p>"
                if repo in repos and type(project.get("merged_sha")) is str and re.fullmatch(r"[a-f0-9]{40}",project["merged_sha"]):
                    extra += '<p><a href="https://github.com/'+text(repo)+'/commit/'+text(project["merged_sha"])+'">Übernommene Revision öffnen</a></p>'
                if repo in repos and type(project.get("main_run")) is int and project["main_run"]>0:
                    extra += '<p><a href="https://github.com/'+text(repo)+'/actions/runs/'+text(project["main_run"])+'">'+("Hauptversion: CI bestanden" if project.get("main_ci_passed") else "Hauptversion: CI fehlgeschlagen")+'</a></p>'
                if repo in repos and type(project.get("rollback_pr")) is int and project["rollback_pr"]>0:
                    extra += '<p><a href="https://github.com/'+text(repo)+'/pull/'+text(project["rollback_pr"])+'">Rückbauentwurf prüfen</a></p>'
                if project.get("merge_uncertain"):
                    extra += "<p>Merge-Ergebnis noch nicht bestätigt. Kein erneuter Merge-Aufruf.</p>"
                if status=="done":
                    if type(order) is dict:
                        extra += ("<p>Gesamtauftrag abgeschlossen. Alle Teilaufträge übernommen und geprüft. Keine Installation.</p>"
                                  if len(order["completed"])==order["total"] else
                                  "<p>Teilauftrag übernommen und geprüft; die Auftragsfolge wird separat fortgesetzt.</p>")
                    else:
                        extra += "<p>Änderung übernommen und Hauptversion erfolgreich geprüft. Keine Installation.</p>"
            elif status=="done":
                extra += "<p>Codeänderung geprüft und als Entwurf bereitgestellt. Keine Übernahme oder Installation.</p>"
            if outcome=="resources_wait" and status=="queued":
                extra += "<p>Wartet automatisch auf ausreichende Ressourcen.</p>"
            if outcome=="project_read_retry" and status=="queued":
                extra += "<p>GitHub vorübergehend nicht erreichbar. Die bestehende Rückmeldung wird erneut geprüft; kein neuer KI-Auftrag.</p>"
            if outcome=="project_merge_readiness_wait" and status=="queued":
                extra += "<p>Tests bestanden. GitHub berechnet die Übernahmebereitschaft noch; die unveränderte Änderung wird automatisch erneut geprüft.</p>"
            if project.get("merge_readiness_recovered"):
                extra += "<p>Vorhandenes Prüfergebnis bestätigt und Übernahmeprüfung fortgesetzt. Kein neuer KI-Auftrag.</p>"
            if project.get("test_contract_recovered"):
                extra += "<p>Gespeicherter Gesamtplan bleibt unverändert. Abgewiesener Test wird mit präziserer Syntaxvorlage neu erstellt.</p>"
            if project.get("pr_ci_retry"):
                extra += "<p>Windows-Prüfumgebung vor dem Checkout ausgefallen. Dieselbe PR-Revision wird einmal vollständig neu geprüft.</p>"
            if project.get("main_ci_retry"):
                extra += "<p>Windows-Testumgebung vor dem Checkout ausgefallen. Vollständige Prüfung derselben Hauptversion einmal neu gestartet.</p>"
            if project.get("main_ci_recovered"):
                extra += "<p>Wiederholte Hauptbranch-Prüfung bestanden; Rückbauentwurf geschlossen. Gespeicherter Auftrag wird fortgesetzt.</p>"
        batch = job.get("native_batch")
        if type(batch) is dict:
            extra += "<p>" + text(batch["completed"]) + " von " + text(batch["total"]) + " Teilaufträgen abgeschlossen (Owner-Status).</p>"
            phase_label = {"ready": "Wartet auf Ausführung", "dispatching": "Entwicklung läuft",
                           "await_ci": "Automatische Prüfung läuft", "done": "Alle Teilaufträge abgeschlossen",
                           "failed": "Bearbeitung unterbrochen"}
            extra += "<p>" + text(phase_label.get(batch["phase"], "Status unbekannt")) + "</p>"
            if status == "done":
                extra += "<p>Die geprüften Änderungen stehen als GitHub-Entwürfe bereit. Noch keine Übernahme in die Hauptversion oder Installation.</p>"
            for delivery in batch.get("deliveries", []):
                if (type(delivery.get("pr")) is int and 1<=delivery["pr"]<=9999999
                        and type(delivery.get("run")) is int and delivery["run"]>0):
                    extra += ('<p><a href="https://github.com/jo-reference-owner/JoTasks/pull/'+text(delivery["pr"])+'">Ergebnis öffnen</a> · '
                              '<a href="https://github.com/jo-reference-owner/JoTasks/actions/runs/'+text(delivery["run"])+'">Bestandene CI (letzter Abgleich)</a></p>')
            if outcome == "resources_wait" and status == "queued":
                extra += "<p>Wartet automatisch auf ausreichende Ressourcen; kein Eingriff erforderlich.</p>"
        if is_focus and type(draft) is dict:
            if draft["phase"] == "prepared":
                label = "Bereit zur Entwicklungsfreigabe"
            elif draft["phase"] == "review" and status == "done":
                label = ("Ziel derzeit nicht unterstützt" if type(draft["plan"]) is dict
                         and draft["plan"]["status"] == "unsupported"
                         else "Plan erstellt · öffentliche Aufgaben prüfen")
            elif draft["phase"] in ("prepare_ready", "preparing"):
                label = "Arbeitsaufträge werden vorbereitet"
        if is_focus and status in ("queued", "running"):
            extra += ('<p>Du musst momentan nichts tun. ' +
                      ('Der Status aktualisiert sich automatisch.' if auto_refresh
                       else '<a href="/development">Status aktualisieren</a>') + '</p>')
        if is_focus and status == "failed":
            explanation = {
                "NATIVE_CI_FAILED": "Die automatische Prüfung der Änderung ist fehlgeschlagen. Die Änderung wurde nicht als fertig gewertet.",
                "PROJECT_INTEGRATION_PROTECTION": "Verpflichtender Branch-Schutz ist nicht bestätigt. Keine automatische Übernahme.",
                "PROJECT_INTEGRATION_SCOPE": "Die Änderung liegt außerhalb des eng begrenzten Testumfangs. Keine automatische Übernahme.",
                "PROJECT_INTEGRATION_CONTEXT": "Der erforderliche Offline-Quellcode fehlt im geprüften Kontext. Keine Änderung veröffentlicht.",
                "PROJECT_INTEGRATION_CI": "Die exakte CI-Freigabe konnte nicht bestätigt werden. Kein Merge.",
                "PROJECT_INTEGRATION_CONFLICT": "Der PR ist nicht konfliktfrei und übernahmebereit. Kein Merge.",
                "PROJECT_INTEGRATION_PENDING_TIMEOUT": "GitHub hat die Übernahmebereitschaft innerhalb der Prüfzeit nicht bestätigt. Kein Merge.",
                "PROJECT_MERGE_NOT_CONFIRMED": "Merge nicht bestätigt. Keine automatische Wiederholung.",
                "PROJECT_MERGE_UNCERTAIN": "Merge-Ergebnis oder Ausgangsversion nicht eindeutig. Bitte GitHub prüfen; keine Wiederholung.",
                "PROJECT_PR_CI_UNCERTAIN": "Die erneute PR-Prüfung ist nicht eindeutig derselben Revision zugeordnet. Kein Merge.",
                "PROJECT_PR_CI_RERUN_UNCONFIRMED": "Erneuter Prüflauf nicht bestätigt. Keine automatische Wiederholung und kein Merge.",
                "PROJECT_MAIN_CI_NOT_OBSERVED": "Die Prüfung der Hauptversion konnte nicht abgeschlossen bestätigt werden.",
                "PROJECT_DECOMPOSITION_PLAN": "Der KI-Plan passt nicht zum freigegebenen Offline-Testumfang. Keine weiteren Teilaufträge gestartet.",
                "PROJECT_ORDER_HISTORY": "Der Nachweis eines vorherigen Teilauftrags stimmt nicht mehr. Die Auftragsfolge wurde gestoppt.",
                "PROJECT_ORDER_PROOF": "Die Prüfung des vorherigen Teilauftrags konnte nicht erneut bestätigt werden.",
                "PROJECT_ORDER_DUPLICATE": "Eine Folgeaufgabe existiert bereits. Keine Wiederholung.",
                "PROJECT_MAIN_CI_UNCERTAIN": "Prüfnachweis der Hauptversion ist uneindeutig. Kein automatischer Rückbau.",
                "PROJECT_MAIN_CI_FAILED_ROLLBACK_READY": "Hauptversion: Test fehlgeschlagen. Exakter Rückbauentwurf steht zur Prüfung bereit; nicht automatisch gemergt.",
                "PROJECT_ROLLBACK_UNCERTAIN": "Rückbau konnte nicht eindeutig bestätigt werden. Kein automatischer weiterer Schreibvorgang.",
                "PROJECT_CI_FAILED": "Die Codeänderung hat die automatische GitHub-Prüfung nicht bestanden. Keine weitere sichere automatische Korrektur ermittelt.",
                "PROJECT_REPAIR_TEST_REMOVED": "Die Nacharbeit hätte einen neu hinzugefügten Test entfernt.",
                "PROJECT_REPAIR_TEST_WEAKENED": "Die Nacharbeit hätte einen Test übersprungen oder abgeschwächt.",
                "PROJECT_TEST_COUNT_UNCERTAIN": "Die neue Anzahl der Anwendungstests konnte nicht sicher bestimmt werden.",
                "PROJECT_CI_LOG_UNAVAILABLE": "Der genaue Testfehler konnte nicht sicher ermittelt werden.",
                "PROJECT_REPAIR_EVIDENCE": "Die geprüfte Fehlermeldung oder der Entwurf hat sich geändert. Keine automatische Wiederholung.",
                "PROJECT_GOAL_UNSUPPORTED": "Das vollständige Ziel kann mit dem derzeit verfügbaren Entwicklungsumfang nicht umgesetzt werden.",
                "PROJECT_CATALOG_SCOPE_REQUIRED": "Das große Projekt benötigt einen eindeutig benannten Teilbereich (zum Beispiel JoHome). Kein unvollständiges Ergebnis veröffentlicht.",
                "NATIVE_PROJECT_CONTEXT_TOO_LARGE": "Der geprüfte Quellcode-Kontext ist zu groß. Das vollständige Ziel benötigt kleinere Arbeitspakete; kein unvollständiges Ergebnis veröffentlicht.",
                "PROJECT_CONTEXT_REPLAN": "Ausgangsstand oder bisherige Dateiauswahl nicht mehr eindeutig. Keine automatische Wiederholung.",
                "PROJECT_CONTEXT_REPLAN_SCOPE": "Die Dateiauswahl wurde nicht verkleinert oder liegt außerhalb des bisherigen Umfangs. Keine Änderung veröffentlicht.",
                "PROJECT_COMPOUND_PLAN": "Teilplanung unvollständig, überschneidend oder außerhalb der ursprünglichen Dateiauswahl. Keine Teilveröffentlichung.",
                "PROJECT_COMPOUND_STATE": "Teilauftragsnachweise oder Ausgangsstand stimmen nicht überein. Keine automatische Wiederholung.",
                "PROJECT_CI_CHANGED": "Die geprüfte Testpipeline hat sich geändert. Keine automatische Veröffentlichung.",
                "PROJECT_REPOSITORY_NOT_PUBLIC": "Das Projekt ist nicht mehr als öffentliches, zugelassenes Repository bestätigt.",
                "PROJECT_NEW_TEST_REQUIRED": "Die Codeänderung enthält keine zusätzlichen, unveränderte Tests ergänzenden Testmethoden.",
                "PROJECT_INTERRUPTED": "Die Bearbeitung wurde unterbrochen. Der letzte Schreibstand wird nicht automatisch wiederholt.",
                "PROJECT_CI_NOT_OBSERVED": "Für den Entwurf konnte kein abgeschlossener GitHub-Testlauf bestätigt werden.",
                "PROJECT_BASE_CHANGED": "Die Ausgangsversion hat sich während des Auftrags geändert.",
                "NATIVE_ROOT_TURN_UNCONFIRMED": "Das Ergebnis der KI-Ausführung konnte nicht sicher bestätigt werden.",
                "PROJECT_WORK_DISABLED": "Work-Auftragsweg nicht aktiviert oder widerrufen.",
                "PROJECT_WORK_REPLY_NOT_OBSERVED": "Bis zum Ablauf der Übergabefrist wurde kein gültiger Work-Vorschlag bestätigt. Prüfe die vorhandene Work-Übergabe und den Laufbericht; die konkrete Ursache ist hier nicht belegt. Kein automatischer Neustart und keine Übernahme.",
                "PROJECT_WORK_AMBIGUOUS_REPLY": "Mehrere Work-Rückmeldungen. Keine übernommen.",
                "PROJECT_WORK_TRANSPORT_CHANGED": "Work-Auftragsbindung hat sich geändert. Keine Übernahme.",
                "NATIVE_CODEX_PREFLIGHT": "Codex-Laufzeit oder Isolation nicht bestätigt. Kein ungeschützter Ersatzstart.",
                "NATIVE_CODEX_AUTH_REQUIRED": "Codex-Anmeldung über ChatGPT nicht bestätigt.",
                "NATIVE_CODEX_PROTOCOL_FAILED": "Codex-Antwort oder Sicherheitsrichtlinie nicht bestätigt.",
                "NATIVE_CODEX_TURN_FAILED": "Codex-Auftrag fehlgeschlagen. Keine automatische Wiederholung.",
                "NATIVE_CODEX_TIMEOUT": "Codex-Auftrag technisch nicht abgeschlossen. Keine automatische Wiederholung.",
                "NATIVE_MODEL_UNCONFIRMED": "Gemini-Prozess ohne bestätigtes Ergebnis beendet. Keine Änderung veröffentlicht.",
                "NATIVE_DECOMPOSITION_EXIT_QUOTA": "Planungsanbieter beendet; Fehlermeldung deutet auf Kontingent oder Rate-Limit hin. Kein gültiger Plan.",
                "NATIVE_DECOMPOSITION_EXIT_AUTH": "Planungsanbieter beendet; Anmeldung nicht bestätigt. Kein gültiger Plan.",
                "NATIVE_DECOMPOSITION_EXIT_NETWORK": "Planungsanbieter beendet; Hinweis auf Verbindungsfehler. Kein gültiger Plan.",
                "NATIVE_DECOMPOSITION_EXIT_OTHER": "Planungsanbieter bestätigt fehlgeschlagen; genaue Ursache unbekannt. Kein gültiger Plan.",
                "NATIVE_PROJECT_CAPTURE_TIMEOUT": "Gemini hat nicht rechtzeitig ein vollständiges Ergebnis geliefert.",
                "NATIVE_PROJECT_CAPTURE_OUTPUT_LIMIT": "Gemini-Antwort überschreitet die sichere technische Antwortgröße.",
                "NATIVE_INTERRUPTED_UNCERTAIN": "Die Ausführung wurde unterbrochen; der letzte Schreibstand ist nicht sicher bestätigt.",
                "NATIVE_PLAN_INTERRUPTED": "Die Planung oder Vorbereitung wurde unterbrochen.",
                "NATIVE_CONFIG_CHANGED": "Die Auftragskonfiguration hat sich während der Bearbeitung geändert.",
                "NATIVE_BASE_CHANGED": "Die geprüfte Quellbasis hat sich geändert.",
                "NATIVE_PREDECESSOR_CI_CHANGED": "Die vorherige Prüfung ist nicht mehr eindeutig gültig.",
                "NATIVE_DELIVERY_UNCERTAIN": "Die Übergabe an GitHub konnte nicht sicher bestätigt werden.",
            }.get(outcome, "Auftrag konnte nicht abgeschlossen werden.")
            extra += '<p role="status">' + text(explanation) + '</p><details><summary>Fehlerdetails</summary><p>' + text(outcome or "unbekannt") + '</p></details>'
        excerpt = job.get("result_excerpt")
        if not handoff_ref and isinstance(excerpt, str) and excerpt:
            extra += '<details><summary>Letztes Auftragsergebnis' + (" (gekürzt)" if job.get("result_truncated") else "") + (
                '</summary><pre>' + text(excerpt[:1500]) + '</pre></details>')
        # Do not present a second set of action buttons in the history.
        if (not is_focus and handoff is None and isinstance(focus, dict)
                and job.get("id") == focus.get("id")):
            extra = '<p>Aktueller Auftrag – Details und Aktionen oben.</p>'
        (focus_rows if is_focus else rows).append(item(
            str(job.get("title", "")) if is_focus else heading,
            label if is_focus else desc, extra))

    runs = []
    history = snapshot.get("test_history") or {}
    comparison = history.get("comparison") or {}
    for run in (history.get("runs") or [])[:12]:
        if not isinstance(run, dict):
            continue
        runs.append(item("Testlauf #" + str(run.get("id", "?")),
                         str(run.get("status", "")) + " · bestanden " + str(run.get("passed", "?")) +
                         " · Fehler " + str(run.get("failed", "?")) +
                         " · Quellrevision " + str(run.get("git_revision") or "unbestätigt")))

    plan = []
    for job in (planner.get("jobs") or [])[:20]:
        if not isinstance(job, dict):
            continue
        plan.append(item("Auftrag #" + str(job.get("job_id", "?")) + " · " + str(job.get("kind", "")),
                         str(job.get("recommendation", "")) + " · " + str(job.get("reason", ""))))

    # Only the existing sole-owner local callback is automatically runnable.
    # An unfamiliar provider/status must never be shown as enabled by mistake.
    names = {"local_jotasks": "JoTasks (lokale Aufträge)",
             "codex": "Codex", "chatgpt_work": "ChatGPT Work", "gemini": "Gemini"}
    provider_items = []
    for provider in providers[:12]:
        if not isinstance(provider, dict):
            continue
        name = provider.get("provider")
        status = provider.get("status")
        if name == "local_jotasks" and status == "AVAILABLE_VIA_OWNER_CALLBACK":
            description = "Verfügbar für fest freigegebene lokale Aufträge"
        elif status == "UNAVAILABLE_NO_VERIFIED_ADAPTER":
            description = "Nicht angebunden – keine geprüfte automatische Ausführung"
            if name in ("gemini","codex"):
                description = "Öffentliche Entwicklungsstrecke vorhanden. Allgemeine Auftragsschnittstelle: " + description
        else:
            description = "Status nicht bestätigt – keine Ausführungsfreigabe"
        provider_items.append(item(names.get(name, name) if type(name) is str else "?",
                                   description))

    stats = ("<p>Erfasst: " + text(snapshot.get("as_of", "Zeit unbekannt")) +
             " · Worker: " + text(state) + "</p><p>" +
             "Läuft: " + text(counts.get("running", "?")) + " · Geplant: " +
             text(counts.get("queued", "?")) + " · Pausiert: " +
             text(counts.get("paused", "?")) + " · Erledigt: " +
             text(counts.get("done", "?")) + " · Fehler: " +
             text(counts.get("failed", "?")) + " · Abgebrochen: " +
             text(counts.get("cancelled", "?")) + "</p><p>Gesamt: " +
             text(snapshot.get("total", "?")) + " (alle Aufträge)</p>")

    html = ('<!doctype html><html lang="de"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>JoControl · Entwicklungszentrale</title>' +
            ('<meta http-equiv="refresh" content="10">' if auto_refresh else '') +
            '<link rel="stylesheet" href="/app.css"></head><body><main>'
            '<header><div><h1>JoControl</h1>'
            '<p>Unabhängige Entwicklungsübersicht · JoTasks-Owner auf jo-operator</p></div>'
            '<span class="chip">Entwicklung</span></header>'
            '<p>Entwicklungsaufträge, Fortschritt und Ergebnisse an einem Ort.</p>')
    if handoff is None:
        html += panel("Aktueller Entwicklungsauftrag", "".join(focus_rows) or
                      "<p>Kein aktueller Entwicklungsauftrag erfasst.</p>")
    if csrf and handoff is None:
        body=('<form method="post" action="/development/native/backlog">'+hidden("csrf",csrf)+hidden("request_id",secrets.token_hex(16))+
              '<label>Entwicklungsziel<textarea name="goal" maxlength="1000" required></textarea></label>'
              '<p>Nenne das Projekt und das gewünschte Ergebnis. Keine Passwörter oder privaten Daten eingeben.</p>'
              '<p>Arbeitsliste: automatisch als geprüften Entwurf bearbeiten, keine automatische Übernahme, Installation oder Datenlöschung.</p>'
              '<p>Mehrere Ziele: „Arbeitsliste:“ in die erste Zeile, danach je Zeile ein konkretes Projektziel. „Zur Arbeitsliste hinzufügen“ übernimmt sie gemeinsam.</p>'
              '<button type="submit">Zur Arbeitsliste hinzufügen</button>')
        if active_focus:
            body+='<p>Ein Entwicklungsauftrag ist aktiv. Weitere Ziele kannst du hier vormerken.</p>'
        else:
            body+=('<p>Direktstart: Bei unterstützten Offline-Zahlenkorrekturen, JoData-Eingabeprüfungen in duplicate_next_page und reinen Offline-Testaufträgen erlaubst du auch die geschützte Übernahme und die Prüfung auf main. Andere Änderungen bleiben Entwürfe. Keine Installation oder Löschung.</p>'
                   '<button type="submit" formaction="/development/native/plan" name="automatic" value="on">Auftrag direkt starten</button>'
                   '<details><summary>Erweiterte Einstellungen</summary>'
                   '<p>JoData, JoDiag und öffentliche Offline-Module von Jo-System: Python- und Dokumentationsänderungen. JoTasks: bisheriger begrenzter Testauftragsweg. Codex oder Gemini werden automatisch gewählt; Work nur bei ausdrücklicher Auswahl. Optional: Codex:, Gemini: oder Work: am Anfang des Ziels.</p>'
                   '<p>Für mehrere unterstützte Ziele: Beginne mit „Arbeitsliste:“ und schreibe je Zeile ein JoData- oder JoDiag-Ziel. Nutze den Direktstart. Nicht unterstützte Listen werden abgewiesen. Vorhandene Arbeit: „JoDiag: PR #24 übernehmen“ führt beim Direktstart zur exakten Übernahmevorschau.</p>'
                   '<p>Nur neue Offline-Testdateien im bestehenden JoDiag-/JoData-Umfang, geschützter Merge und erneute CI auf main; bei bestätigtem Fehler Rückbauentwurf, keine Installation.</p>'
                   '<button type="submit" formaction="/development/native/plan" name="integrate_tests" value="on">Tests entwickeln und geschützt übernehmen</button>'
                   '<p>Nur begrenzte JoDiag-Zahlenkorrekturen in Diagramm/Messdatenvergleich oder JoData-Eingabeprüfungen für processed, phase und limit in duplicate_next_page, mit neuen Tests und erneuter CI. Kein Hardwareeingriff oder Installation.</p>'
                   '<button type="submit" formaction="/development/native/plan" name="integrate_guards" value="on">Zahlenkorrektur geschützt übernehmen</button>'
                   '<p>Für einen Gesamtauftrag zu Offline-Tests in JoDiag oder JoData kann die KI Teilziele bilden. Der folgende Start erlaubt die geschützte Übernahme der neuen Tests innerhalb des oben beschriebenen Umfangs.</p>'
                   '<button type="submit" formaction="/development/native/plan" name="decompose_tests" value="on">Gesamtauftrag automatisch bearbeiten</button>'
                   '<p>Teilziele selbst vorgeben: Mit „; danach “ trennen und die passende automatische Übernahme auswählen.</p>'
                   '<button type="submit" formaction="/development/native/plan">Direkt als Entwurf starten</button></details>')
        body+='</form>'
        html+=panel("Was soll erledigt werden?",body)
        backlog=snapshot.get("development_backlog",[])
        if backlog:
            body='<p>JoData und JoControl zuerst, andere Projekte danach, JoLight/JoStage nur bei freier Arbeitsliste. Priorität gilt innerhalb des jeweiligen Bereichs.</p><ol>'
            for entry in backlog:
                lane={0:"Hauptpriorität",1:"Normaler Arbeitsbereich",2:"Leerlauf"}.get(entry.get("lane"),"Normaler Arbeitsbereich")
                body+='<li>'+text(entry["goal"])+' · '+text(lane)+' · '+text(PRIORITIES.get(entry["priority"],"Unbekannt"))
                body+=('<form method="post" action="/development/native/backlog">'+hidden("csrf",csrf)+hidden("job_id",entry["id"])+
                       '<button name="operation" value="high">Hoch</button> <button name="operation" value="normal">Normal</button> '
                       '<button name="operation" value="low">Niedrig</button> <button name="operation" value="cancel">Entfernen</button></form></li>')
            body+='</ol>'
        else:body='<p>Keine wartenden Entwicklungsaufträge.</p>'
        body+='<p><a href="/development">Status aktualisieren</a></p>'
        html+=panel("Arbeitsliste",body)
    if csrf and handoff is None and type(prepared_worklist) is dict and prepared_worklist.get("mode")=="draft_backlog" and prepared_worklist.get("progress"):
        statuses={"new":"Noch nicht aufgenommen","waiting":"Wartet","queued":"Eingeplant","running":"In Arbeit",
                  "draft_verified":"Entwurf geprüft","integrated":"Hauptversion geprüft","failed":"Fehlgeschlagen",
                  "cancelled":"Entfernt","paused":"Pausiert","resources_wait":"Wartet auf Ressourcen",
                  "done_unverified":"Abschluss ohne bestätigte Prüfung"}
        entries=prepared_worklist["progress"]
        done=sum(x["status"] in ("draft_verified","integrated") for x in entries)
        body="<p>"+text(str(done)+" von "+str(len(entries))+" Aufgaben mit bestätigtem Prüfergebnis. Entwurf und Hauptversion werden getrennt angezeigt.")+"</p><ol>"
        for entry in entries:
            body+="<li>"+text(entry["goal"])+" · <b>"+text(statuses.get(entry["status"],"Status prüfen"))+"</b>"
            if entry.get("pr") and entry.get("repository"):
                body+=" · "+text("PR #"+str(entry["pr"])+" ("+entry["repository"]+")")
            body+="</li>"
        body+="</ol><p>Nur gespeicherte JoTasks-Nachweise; externe Übernahmen sind noch nicht automatisch abgeglichen.</p>"
        html+=panel("To-do-Fortschritt",body)
    if (csrf and handoff is None and type(prepared_worklist) is dict
            and prepared_worklist.get("mode")=="draft_backlog" and not prepared_worklist["admitted"]):
        pending_list=prepared_worklist
        body='<p>Offene Softwareaufgaben aus der priorisierten Abarbeitungsliste, Stand '+text(pending_list["as_of"])+'</p><ol>'+"".join('<li>'+text(g)+'</li>' for g in pending_list["items"])+'</ol>'
        body+=('<p>Bereits erfasste Ziele werden nicht erneut gestartet. Alle neuen Ziele werden in dieser Reihenfolge bearbeitet. Bei automatischer Übernahme sind nur die bereits unterstützten JoData-/JoDiag-Offline-Tests und eng begrenzten Eingabeprüfungen erlaubt; andere Ziele bleiben Entwürfe. Keine Installation oder Datenlöschung.</p>'
               '<form method="post" action="/development/native/backlog">'+hidden("csrf",csrf)+hidden("request_id",pending_list["request_id"])+hidden("goal",pending_list["goal"])+
               '<button type="submit" name="automatic" value="on">To-do-Liste abarbeiten und zulässige Änderungen übernehmen</button>'
               '<button type="submit">Offene To-do-Aufgaben zur Arbeitsliste hinzufügen</button></form>')
        html+=panel("Priorisierte To-do-Liste",body)
    elif csrf and handoff is None and not active_focus and type(prepared_worklist) is dict and not prepared_worklist["admitted"]:
        pending_list=prepared_worklist
        body='<p>Vorbereitete Teilziele aus der priorisierten Abarbeitungsliste, Stand '+text(pending_list["as_of"])+'</p><ol>'+"".join('<li>'+text(g)+'</li>' for g in pending_list["items"])+'</ol>'
        body+=('<p>Mit dem Start erlaubst du die oben sichtbaren unterstützten Offline-Änderungen und die Übernahme exakt genannter, von dir bereits fachlich geprüfter PR-Fassungen mit erneuter CI auf main. Keine Installation oder Löschung.</p>'
               '<form method="post" action="/development/native/plan">'+hidden("csrf",csrf)+hidden("request_id",pending_list["request_id"])+hidden("goal",pending_list["goal"])+
               '<button name="automatic" value="on">Vorbereitete Arbeitsliste starten</button></form>')
        html+=panel("Priorisierte Arbeitsliste",body)
    if handoff is not None:
        html += manual_work_detail(handoff, handoff_id, csrf,
                                   approval_ready=approval_ready,
                                   approval_preview=approval_preview)
    html += ('<details class="panel"><summary>Weitere Werkzeuge und Freigaben</summary>'
             '<nav><a href="/">JoTasks-Auftragsverwaltung</a> · '
             '<a href="/development/project-permissions">Projektfreigaben</a></nav>')
    html += pending_forms(pending, csrf)
    if csrf:
        html += creation_forms(csrf, any(is_software(data) for data, _ in pending))
        if handoff is None:
            html += issue_preview_form(csrf)
            html += panel("Gemeinsamer Gemini-Entwicklungsauftrag",
                '<form method="post" action="/development/native/preview">'+hidden("csrf",csrf)+
                '<button>Gebundene Teilauftraege pruefen</button></form>'+
                (native_permission_revoke(native_permission,csrf) if native_permission is not None
                 else "<p>Status der Dauerfreigabe derzeit nicht lesbar.</p>"))
            html += project_review_form(csrf)
            html += manual_work_form(csrf)
    html += '</details>'
    matched = snapshot.get("matched_total")
    if type(matched) is int and matched >= len(rows):
        coverage = "<p>Anzeige: " + text(len(rows)) + " von " + text(matched) + " passenden Aufträgen.</p>"
        if matched > len(rows):
            coverage += '<p class="meta">Liste begrenzt. Weitere passende Aufträge sind nicht sichtbar.</p>'
    else:
        coverage = "<p>Anzahl passender Aufträge nicht bestätigt.</p>"
    job_page = snapshot.get("job_page")
    page_count = snapshot.get("job_page_count")
    if (job_filter in FILTER_LABELS and type(job_page) is int
            and type(page_count) is int and 1 <= job_page <= page_count
            and type(matched) is int and matched >= len(rows)):
        links = []
        prefix = "/development?filter=" + job_filter + "&amp;page="
        if job_page > 1:
            links.append('<a href="' + prefix + str(job_page - 1) + '">Zurück</a>')
        links.append("Seite " + str(job_page) + " von " + str(page_count))
        if job_page < page_count:
            links.append('<a href="' + prefix + str(job_page + 1) + '">Weiter</a>')
        coverage += '<nav aria-label="Auftragsseiten">' + " · ".join(links) + '</nav>'
    html += '<details class="panel"' + (' open' if job_filter != "all" or (type(job_page) is int and job_page > 1) else '') + '><summary>Auftragshistorie und technische Details</summary>'
    if csrf and handoff is None and type(prepared_worklist) is dict and prepared_worklist["admitted"]:
        html += ('<details><summary>Bereits eingereichte priorisierte Arbeitsliste</summary><p>Stand '+text(prepared_worklist["as_of"])+'</p><ol>'+
                 "".join('<li>'+text(g)+'</li>' for g in prepared_worklist["items"])+
                 '</ol><p>Diese Arbeitsliste wurde bereits eingereicht. Keine automatische Wiederholung. Einzelstatus in der Auftragshistorie.</p></details>')
    html += panel("Entwicklungsaufträge", stats + filter_links(job_filter) + coverage +
                  ("".join(rows) if rows else "<p>Keine Aufträge in dieser Ansicht.</p>"))
    html += legacy_sync_panel(snapshot)
    html += panel("Testhistorie", "<p>" + text(comparison.get("state", "unknown")) +
                  " · " + text(comparison.get("detail", "Keine belegte Vergleichsaussage")) +
                  "</p>" + ("".join(runs) if runs else "<p>Keine Testläufe vorhanden.</p>"))
    html += panel("Planervorschau", "<p>" +
                  ("Planer derzeit nicht erreichbar – keine Empfehlung" if planner.get("unavailable")
                   else ("Host separat bestätigt" if planner.get("host_verified_stable")
                         else "Host noch nicht bestätigt") + " · Rettungsstatus: " +
                        text(planner.get("rescue_state", "unknown"))) + "</p>" +
                  ("".join(plan) if plan else "<p>Keine bestätigten Vorschläge. Kein automatischer Start.</p>"))
    observed = planner.get("host_observation")
    if type(observed) is dict:
        from host_observation import validate
        try:
            observed = validate(observed)
        except (TypeError, ValueError, OverflowError):
            observed = None
    else:
        observed = None
    if observed is not None:
        labels = {"LOW_DISK":"Speicherreserve unter 32 GiB",
                  "LOW_RAM":"Weniger als 4 GiB RAM verfügbar",
                  "MEMORY_PRESSURE":"Speicherdruck erhöht",
                  "IO_PRESSURE":"I/O-Druck erhöht",
                  "ARCHIVE_RUNNING":"Archivprüfung läuft",
                  "JODATA_UNKNOWN":"JoData-Status nicht belastbar",
                  "MEASUREMENTS_UNKNOWN":"Messwerte unvollständig"}
        archive = {"unknown":"Unbekannt", "archive_running":"Archivarbeit läuft",
                   "archive_jobs_done":"Beide Archivaufträge melden DONE",
                   "archive_work_pending":"Archivarbeit noch offen"}
        def number(key, factor=1, suffix=""):
            v = observed[key]
            return "Unbekannt" if v is None else f"{v/factor:.2f}" + suffix
        rows = (item("Freier Systemplattenspeicher", number("free_mib",1024," GiB")) +
                item("Verfügbarer RAM", number("ram_mib",1024," GiB")) +
                item("Speicherdruck (PSI full avg10)", number("memory_psi",1," %")) +
                item("I/O-Druck (PSI full avg10)", number("io_psi",1," %")) +
                item("Swap-Belegung", number("swap_used_pct",1," %")) +
                item("JoData-Archivarbeit", archive[observed["archive"]]))
        reason = " · ".join(labels[r] for r in observed["reasons"])
        html += panel("Ressourcenbeobachtung", rows + "<p>" +
                      text(reason or "Keine beobachtete Grenzwertüberschreitung") +
                      " – keine Host- oder Rettungsfreigabe.</p>")
    import kernel_observation
    try:
        kernel = kernel_observation.validate(planner.get("kernel_observation"))
    except (TypeError, ValueError):
        kernel = kernel_observation.unknown()
    kernel_labels = {
        "OBSERVED_MATCHES":"Meldungen abgeglichen", "PENDING_VERIFICATION":"Abgleich ausstehend",
        "NO_KERNEL_ACTIVITY":"Noch keine Kernelaktivität beobachtet",
        "UNVERIFIED":"Abgleich fehlgeschlagen", "UNAVAILABLE":"Nachweis nicht verfügbar",
        "INACTIVE":"Dienst nicht aktiv", "STARTING":"Dienst startet", "STALE":"Bericht veraltet"}
    kernel_rows = item("Status", kernel_labels[kernel["state"]])
    if kernel["age_seconds"] is not None:
        for key,label in (("age_seconds","Berichtsalter (s)"),("elapsed_seconds","Beobachtungsdauer (s)"),
                          ("windows","Prüfintervalle"),("kernel_compared","Abgeglichene Meldungen"),
                          ("pending","Offene Meldungen"),("sequence_gaps","Sequenzlücken")):
            kernel_rows += item(label,str(kernel[key]))
    html += panel("Kernelüberwachung", kernel_rows +
                  "<p>Nur beobachtete Meldungen der aktuellen Dienstinstanz. "
                  "Kein Nachweis vollständiger Dauerabdeckung und keine Hostfreigabe.</p>")
    import tap_observation
    try:
        tap = tap_observation.validate(planner.get("tap_observation"))
    except (TypeError, ValueError):
        tap = tap_observation.unknown()
    tap_labels = {"HISTORICAL_GUEST_PASS":"Historischer VM-Gasttest erfolgreich",
                  "UNVERIFIED":"Journalnachweis nicht bestätigt",
                  "UNAVAILABLE":"Journalnachweis nicht verfügbar"}
    tap_rows = item("Gasttest", tap_labels[tap["state"]])
    if tap["age_seconds"] is not None:
        tap_rows += item("Alter des Nachweises (s)", str(tap["age_seconds"]))
    import tap_closeout_observation
    try:
        closeout = tap_closeout_observation.validate_display(planner.get("tap_closeout_observation"))
    except (TypeError, ValueError):
        closeout = tap_closeout_observation.unknown()
    if tap["state"]!="HISTORICAL_GUEST_PASS":
        closeout=tap_closeout_observation.unknown()
    closeout_labels={"PASS":"Prüfresultate gemeldet","FAIL":"Abweichung gemeldet",
                     "UNKNOWN":"Unvollständig","UNAVAILABLE":"Nicht bestätigt","STALE":"Bericht veraltet"}
    tap_rows += item("Geschützter Abschlussabgleich",closeout_labels[closeout["state"]])
    if closeout["age_seconds"] is not None:
        for key,label in (("protected_receipts","Prüfbelege"),("original_firewall","Firewall-Abgleich"),
                          ("retained_payload","Paketintegrität"),("resources_absent","Rückbaukontrolle")):
            tap_rows += item(label,{"PASS":"Bestanden","FAIL":"Abweichung","UNKNOWN":"Unbekannt"}[closeout["checks"][key]])
        tap_rows += item("Alter des Abschlussberichts (s)",str(closeout["age_seconds"]))
    try:
        history=tap_closeout_observation.validate_history(planner.get("tap_closeout_history"))
    except (TypeError,ValueError):
        history=tap_closeout_observation.no_history()
    if tap["state"]!="HISTORICAL_GUEST_PASS":
        history=tap_closeout_observation.no_history()
    if closeout["state"]=="STALE" and history["state"]!="UNAVAILABLE":
        history_labels={"HISTORICAL_PASS":"Letzter Abschlussbericht: bestanden",
                        "HISTORICAL_FAIL":"Letzter Abschlussbericht: Abweichung",
                        "HISTORICAL_UNKNOWN":"Letzter Abschlussbericht: unvollständig"}
        tap_rows += item("Historischer Abschluss",history_labels[history["state"]])
        tap_rows += item("Alter des historischen Berichts (s)",str(history["age_seconds"]))
        tap_rows += "<p>Historischer Bericht, keine aktuelle Zustandsbestätigung. Keine erneute Prüfung ausgelöst.</p>"
    html += panel("VM-Prüfnachweise", tap_rows +
                  "<p>Automatische historische Journalbeobachtung und getrennte Prüfergebnisse. Keine aktuelle Netzwerk- oder Ausführungsfreigabe.</p>")
    connection = native_connection if type(native_connection) is dict else {}
    native_state = connection.get("state")
    native_description = {"connected": "Verbunden", "connecting": "Verbindet",
                          "disabled": "Deaktiviert", "errored": "Verbindungsfehler",
                          "unavailable": "Nicht erreichbar"}.get(
                              native_state if type(native_state) is str else "", "Nicht bestätigt")
    html += panel("Codex-Fernzugang", item("Native Verbindung", native_description) +
                  "<p>Lesender Status der bestehenden JoData-Betriebszentrale. "
                  "Der vorhandene Watchdog hält den Dienst verfügbar. "
                  "Eine Verbindung ist keine Freigabe für automatische KI-Aufträge.</p>")
    html += panel("Anbieterstatus", "".join(provider_items) +
                  "<p>Gemini und Codex verwenden die gemeinsame öffentliche Entwicklungsstrecke. "
                  "JoTasks wählt vor dem Start; während eines Auftrags bleibt die Wahl gebunden. "
                  "Der lokale Status ist keine Bestätigung der aktuellen Anbieter-Kontingente. </p>")
    html += "</details>"
    html += "<footer>JoControl · Auftragsannahme durch den vorhandenen JoTasks-Owner.</footer></main>"
    if handoff is not None:
        html += '<script src="/development.js" defer></script>'
    html += "</body></html>"
    return html.encode("utf-8")
