"""Existing JoControl comparison of saved, synthetic CPU test executions.

Status transitions describe the reported comparable test runs, not proof of
a code cause, execution authority, live CI or a performance guarantee.
"""
import re

_SHA40=re.compile(r"[0-9a-f]{40}\Z")
_SHA64=re.compile(r"[0-9a-f]{64}\Z")
_FIELDS=("passed","failed","errors","skipped")


def _number(value,maximum=10**9):
    return type(value) is int and 0<=value<=maximum


def _total(run):
    values=[run.get(key) for key in _FIELDS]
    if not all(_number(v,1_000_000) for v in values):
        return None
    return sum(values)


def _valid(run):
    if (type(run) is not dict or type(run.get("id")) is not int or run["id"]<1
            or run.get("kind")!="jolight_cpu_smoke" or run.get("provenance")!="measured"
            or run.get("status") not in ("done","failed")
            or not set(_FIELDS)<=run.keys()
            or type(run.get("git_revision")) is not str or not _SHA40.fullmatch(run["git_revision"])
            or type(run.get("suite_signature")) is not str or not _SHA64.fullmatch(run["suite_signature"])):
        return False
    total=_total(run)
    if run["status"]=="done":
        return total is not None and total>0 and run["failed"]==run["errors"]==0
    return ((total is not None and total>0) or all(run.get(k) is None for k in _FIELDS))


def summarize(runs):
    if not isinstance(runs,list) or len(runs)>12 or any(type(r) is not dict for r in runs):
        return {"state":"incomparable","detail":"Testverlauf nicht verifizierbar."}
    if not runs:
        return {"state":"no_history","detail":"Noch keine Testläufe aufgezeichnet."}
    latest=runs[0]
    if latest.get("provenance")=="legacy_last":
        return {"state":"legacy","detail":"Nur letzter Altbericht verfügbar; Code-/Testsuite-Version unbekannt."}
    if latest.get("provenance")!="measured":
        return {"state":"incomparable","detail":"Herkunft des Testnachweises nicht bestätigt."}
    if not _valid(latest):
        return {"state":"incomparable","detail":"Aktueller Testnachweis nicht verifizierbar."}
    measured=[r for r in runs if r.get("provenance")=="measured"]
    if len(measured)<2:
        return {"state":"baseline","detail":"Erste versionsgeprüfte Messung. Vergleich erst nach einem weiteren Testlauf."}
    previous=measured[1]
    if not _valid(previous) or latest["id"]==previous["id"]:
        return {"state":"incomparable","detail":"Vorheriger unabhängiger Testnachweis nicht verifizierbar."}
    if latest["suite_signature"]!=previous["suite_signature"]:
        return {"state":"incomparable","detail":"Testsuite geändert oder Signatur fehlt. Keine zuverlässige Regressionsaussage."}
    current_total=_total(latest)
    old_total=_total(previous)
    if current_total is not None and old_total is not None and current_total!=old_total:
        return {"state":"incomparable","detail":"Testanzahl verändert. Kein Vergleich ohne neue Baseline."}
    if previous["status"]=="done" and latest["status"]!="done":
        state="regression"
        detail="Neuer Lauf fehlgeschlagen; der letzte vergleichbare Lauf war erfolgreich."
    elif previous["status"]=="done" and latest["status"]=="done" and (
            latest["passed"]<previous["passed"] or latest["skipped"]>previous["skipped"]):
        state="regression"
        detail="Weniger bestandene oder mehr übersprungene Tests bei gleicher Testsuite."
    elif previous["status"]!="done" and latest["status"]=="done":
        state="recovered"
        detail="Fehler des vorherigen vergleichbaren Laufs ist nicht mehr aufgetreten."
    elif latest["status"]!="done":
        state="failed"
        detail="Beide vergleichbaren Läufe enthalten Fehler."
    else:
        state="stable"
        detail="Keine neue Testfehlermeldung gegenüber dem vorherigen vergleichbaren Lauf."
    duration=latest.get("duration_ms")
    old_duration=previous.get("duration_ms")
    valid_duration=_number(duration) and _number(old_duration)
    slow=valid_duration and old_duration>0 and duration-old_duration>=max(600,round(old_duration*.4))
    return {"state":state,"detail":detail,"previous_id":previous["id"],"current_id":latest["id"],
            "runtime_notice":("Laufzeit deutlich gestiegen; nur Hinweis, kein Beweis für eine Code-Regression."
                              if slow else ""),
            "duration_delta_ms":duration-old_duration if valid_duration else None}
