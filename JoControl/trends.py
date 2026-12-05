"""Read-only comparison of JoTasks synthetic CPU test runs.

A failure transition is only a confirmed regression when test inputs have
matching signatures and reported test totals match (or the new run crashed).
Performance shifts are advisory because machine load varies.
"""
def _total(run):
    values=(run.get("passed"),run.get("failed"),run.get("errors"),run.get("skipped"))
    if any(type(v) is not int for v in values):
        return None
    return sum(values)

def summarize(runs):
    if not runs:
        return {"state":"no_history","detail":"Noch keine Testläufe aufgezeichnet."}
    latest=runs[0]
    if latest["provenance"] != "measured":
        return {"state":"legacy","detail":"Nur letzter Altbericht verfügbar; Code-/Testsuite-Version unbekannt."}
    measured=[r for r in runs if r.get("provenance")=="measured"]
    if len(measured)<2:
        return {"state":"baseline","detail":"Erste versionsgeprüfte Messung. Vergleich erst nach einem weiteren Testlauf."}
    previous=measured[1]
    if not latest.get("git_revision") or not previous.get("git_revision"):
        return {"state":"incomparable","detail":"Quellrevision fehlt oder Arbeitsverzeichnis verändert. Kein verlässlicher Vergleich."}
    if not latest.get("suite_signature") or latest["suite_signature"] != previous.get("suite_signature"):
        return {"state":"incomparable","detail":"Testsuite geändert oder Signatur fehlt. Keine zuverlässige Regressionsaussage."}
    current_total=_total(latest)
    old_total=_total(previous)
    if current_total is not None and old_total is not None and current_total != old_total:
        return {"state":"incomparable","detail":"Testanzahl verändert. Kein Vergleich ohne neue Baseline."}
    if previous["status"]=="done" and latest["status"]!="done":
        state="regression"
        detail="Neuer Lauf fehlgeschlagen; der letzte vergleichbare Lauf war erfolgreich."
    elif previous["status"]=="done" and latest["status"]=="done" and (
        (type(latest.get("passed")) is int and type(previous.get("passed")) is int
         and latest["passed"] < previous["passed"]) or
        (type(latest.get("skipped")) is int and type(previous.get("skipped")) is int
         and latest["skipped"] > previous["skipped"])):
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
    slow=type(duration) is int and type(old_duration) is int and old_duration>0 and (
        duration-old_duration >= max(600,round(old_duration*.4)))
    return {"state":state, "detail":detail,
            "previous_id":previous["id"],"current_id":latest["id"],
            "runtime_notice":("Laufzeit deutlich gestiegen; nur Hinweis, kein Beweis für eine Code-Regression."
                              if slow else ""),
            "duration_delta_ms":duration-old_duration if type(duration) is int and type(old_duration) is int else None}
