"""Detached HTML rendering of existing JoControl dashboard status fields.

Not an HTTP server, login or alternate owner. Local snapshot only; no forms,
links to private repositories, scripts, live provider or device actions.
"""
from html import escape
import argparse
import os
from pathlib import Path
import sys
import tempfile
from .jocontrol_tasks import tasks_snapshot,STATES,JOB_FILTERS
from .jocontrol_provider_health import STATES as PROVIDER_STATES


def text(value):
    return escape(str(value if value is not None else ""),quote=True)


def panel(title,contents):
    return '<section class="panel"><h2>'+text(title)+'</h2>'+contents+'</section>'


def item(title,description,extra=""):
    return ('<article class="job"><strong>'+text(title)+'</strong>'
            '<div class="meta">'+text(description)+'</div>'+extra+'</article>')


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



def development_focus_panel(snapshot,state_labels):
    """Show the current parent first; stored details are not delivery authority."""
    job=snapshot.get("current_development")
    if type(job) is not dict:
        return ""
    kind=job.get("kind")
    if kind not in ("native_development_plan_v1","native_development_batch_v1",
                    "native_project_development_v1"):
        return ""
    status=job.get("status")
    label=state_labels.get(status,"Unbekannt") if type(status) is str else "Unbekannt"
    body=item("#"+str(job.get("id","?"))+" · "+str(job.get("title","")),
              label+" · Priorität "+str(job.get("priority","?"))+
              " · Letzter Lauf: "+str(job.get("last_outcome","")))
    if "native_plan" in job and kind=="native_development_plan_v1":
        detail=job["native_plan"]
        if type(detail) is dict and detail.get("execution_authorized") is False:
            plan=detail.get("plan")
            if type(plan) is dict and plan.get("status") in ("ready","unsupported"):
                body+="<p>"+text(detail.get("goal",""))+"</p>"
                if plan.get("status")=="unsupported":
                    body+="<p>Gespeicherter Plan nicht unterstützt: "+text(plan.get("reason",""))+"</p>"
                elif type(plan.get("tasks")) is list:
                    for task in plan["tasks"][:30]:
                        if type(task) is dict:
                            body+=item(str(task.get("id",""))+" · "+str(task.get("title","")),
                                       str(task.get("objective","")))
                body+="<p>Gespeicherter Vorschlag, kein Startrecht.</p>"
            else:
                body+="<p>Planbeleg nicht verfügbar.</p>"
        else:
            body+="<p>Planbeleg nicht verfügbar.</p>"
    elif "native_batch" in job and kind=="native_development_batch_v1":
        detail=job["native_batch"]
        if type(detail) is dict:
            complete,reported,total=(detail.get(k) for k in ("completed","reported_completed","total"))
            if (all(type(v) is int for v in (complete,reported,total))
                    and 0<=complete<=reported<=total<=30 and total>0
                    and type(detail.get("deliveries")) is list and len(detail["deliveries"])==complete):
                body+="<p>"+text("Formal passende Lieferbelege: "+str(complete)+" von "+str(total))+"</p>"
                body+="<p>"+text("Owner meldet: "+str(reported))+". Kein aktueller GitHub-Nachweis.</p>"
            else:
                body+="<p>Lieferbelege nicht verfügbar. Kein aktueller GitHub-Nachweis.</p>"
        else:
            body+="<p>Lieferbelege nicht verfügbar. Kein aktueller GitHub-Nachweis.</p>"
    elif kind=="native_project_development_v1":
        body+="<p>Projektauftrag aus der Kopie. Separate Fachdetails nicht eingelesen.</p>"
    else:
        body+="<p>Private Plan-/Batchdetails nicht ausgewählt.</p>"
    return panel("Aktueller Entwicklungsauftrag · Kopie",body)


def render(snapshot,*,native_connection=None):
    if (type(snapshot) is not dict or snapshot.get("source")!="jotasks_sqlite_read_only"
            or snapshot.get("snapshot_only") is not True or type(snapshot.get("counts")) is not dict
            or type(snapshot.get("jobs")) is not list):
        raise ValueError("INVALID_DEVELOPMENT_SNAPSHOT")
    counts=snapshot["counts"]
    state_labels=dict(zip(STATES,("Läuft","Geplant","Pausiert","Erledigt","Fehler","Abgebrochen")))
    def count(value):
        return str(value) if type(value) is int and value>=0 else "?"
    totals=" · ".join(label+": "+count(counts.get(key)) for key,label in state_labels.items())
    summary=("<p>"+text(totals)+"</p><p>"+text("Gesamt: "+count(snapshot.get("total"))
             +" (alle Aufträge) · Unbekannt: "+count(snapshot.get("unknown_count")))+"</p>")
    rows=[]
    for job in snapshot["jobs"][:30]:
        if type(job) is not dict:
            continue
        status=job.get("status")
        label=state_labels.get(status,"Unbekannt") if type(status) is str else "Unbekannt"
        heading="#"+str(job.get("id","?"))+" · "+str(job.get("title",""))
        desc=(str(job.get("kind",""))+" · "+label+" · Priorität "+str(job.get("priority","?"))
              +" · Letzter Lauf: "+str(job.get("last_outcome","")))
        sync=job.get("legacy_sync_state")
        extra=""
        if type(sync) is str and sync in LEGACY_SYNC_LABELS:
            extra='<p class="meta">'+text("GitHub-Rückmeldung: "+LEGACY_SYNC_LABELS[sync][0])+'</p>'
        if "project_review" in job:
            project=job["project_review"]
            if (type(project) is dict and project.get("decision")=="REGISTERED_PAUSED_NO_AUTHORITY"
                    and status=="paused" and type(job.get("attempts")) is int and job["attempts"]==0):
                desc="pausiert · Projektumfang registriert, kein Startrecht"
                extra+='<p class="meta">'+text(project.get("repository"))+" · Issue #"+text(project.get("issue"))+                       " · Arbeits-PR #"+text(project.get("work_pr"))+" · "+text(project.get("test_file"))+"</p>"
                if project.get("scope_audit")=="recorded":
                    extra+="<p>Lokaler Umfangsnachweis gespeichert. Keine Ausführungsfreigabe.</p>"
                elif project.get("scope_audit")=="available":
                    extra+="<p>Lokaler Umfangsnachweis nicht gespeichert.</p>"
            else:
                extra+='<p class="meta">Projektprüfung nicht verifizierbar. Kein Startrecht.</p>'
        rows.append(item(heading,desc,extra))
    page="Seite "+count(snapshot.get("job_page"))+" von "+count(snapshot.get("job_page_count"))
    jobs=panel("Aufträge",'<p>'+text(page)+'</p>'+("".join(rows) or "<p>Keine Aufträge in dieser Auswahl.</p>"))
    history=snapshot.get("test_history")
    test_body="<p>Testverlauf nicht verfügbar.</p>"
    if type(history) is dict and history.get("available") is True:
        comparison=history.get("comparison")
        test_body=("<p>"+text(comparison.get("detail","Nicht verifizierbar"))+"</p>"
                   if type(comparison) is dict else "<p>Vergleich nicht verifizierbar.</p>")
        if type(comparison) is dict and comparison.get("runtime_notice"):
            test_body+="<p>"+text(comparison["runtime_notice"])+"</p>"
        runs=history.get("runs")
        if type(runs) is list:
            for run in runs[:12]:
                if type(run) is dict:
                    test_body+=item("Test #"+str(run.get("id","?")),
                        "Bestanden: "+count(run.get("passed"))+" · Fehler: "+count(run.get("failed"))
                        +" · Errors: "+count(run.get("errors"))+" · Übersprungen: "+count(run.get("skipped")))
    connection=native_connection if type(native_connection) is dict else {}
    pstate=connection.get("state")
    labels={"connected":"Verbunden","connecting":"Verbindet","disabled":"Deaktiviert",
            "errored":"Fehler","unavailable":"Nicht verfügbar","unknown":"Nicht bestätigt"}
    checked=connection.get("checked")
    if type(checked) is not int or not 0<=checked<=1e12:
        checked=None
        pstate="unknown"
    pstate=labels[pstate] if type(pstate) is str and pstate in PROVIDER_STATES else "Nicht bestätigt"
    provider=panel("Übergebene Provider-Beobachtung","<p>"+text(pstate)+" · Zeitpunkt: "
        +text(checked)+"</p><p>Gespeicherte Beobachtung, keine Ausführungsfreigabe.</p>")
    return ('<!doctype html><html lang="de"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            '<title>JoControl · Datenbankkopie</title>'
            '<style>body{font:16px system-ui;background:#111820;color:#eee;margin:20px;max-width:1000px}'
            '.panel{background:#202b36;padding:16px;margin:12px 0;border-radius:12px}'
            '.job{padding:10px 0;border-bottom:1px solid #49535d;overflow-wrap:anywhere}'
            '.meta{color:#ced9e4;font-size:.92em}</style></head><body><main>'
            '<h1>JoControl · Auftragsübersicht</h1><p>Lesender Stand einer Datenbankkopie; '
            'kein aktueller Dienst-, GitHub- oder Ausführungsnachweis.</p><p>Ausgelesen: '
            +text(snapshot.get("as_of"))+'</p>'+development_focus_panel(snapshot,state_labels)+panel("Warteschlange",summary)+jobs+
            legacy_sync_panel(snapshot)+panel("Testverlauf",test_body)+provider+'</main></body></html>')


def write_report(destination,snapshot,*,native_connection=None):
    raw=render(snapshot,native_connection=native_connection).encode("utf-8")
    target=Path(destination)
    fd,name=tempfile.mkstemp(prefix=".jocontrol-",suffix=".tmp",dir=target.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(name,target)  # Publish a complete new local file; never overwrite.
    finally:
        os.unlink(name)
    return target


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--filter",choices=tuple(JOB_FILTERS),default="all")
    parser.add_argument("--page",type=int,default=1)
    parser.add_argument("--include-advisory-plans",action="store_true",
                        help="private current legacy plan/batch details from the given copy")
    args=parser.parse_args(argv)
    try:
        write_report(args.output,tasks_snapshot(args.snapshot,job_filter=args.filter,page=args.page,
                                               include_advisory_plans=args.include_advisory_plans))
    except (OSError,ValueError,RuntimeError,TypeError):
        print("JoControl-Datenbankbericht konnte nicht erstellt werden.",file=sys.stderr)
        return 2
    print("Private lokale JoControl-Auftragsübersicht erstellt.")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
