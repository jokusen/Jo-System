# SPDX-License-Identifier: EUPL-1.2
"""Read-only aggregate JoData overview. No queue, network, grants or device commands."""
from pathlib import Path
from datetime import date,datetime,timezone
import argparse,json,os,stat
from html import escape
from contextlib import contextmanager

# Fixed original report contract; never open a live queue or database.
_LIMITS={"dauerbetrieb.json":4*1024**2,"zentrale_live.json":512*1024,
         "jodata-planning.local.json":8192,"media-review-input.local.json":1024*1024}

def _unique(pairs):
    obj=dict(pairs)
    if len(obj)!=len(pairs):raise ValueError("duplicate key")
    return obj

def _constant(value):raise ValueError("non-finite JSON")

def _when(now):
    if now is None:return datetime.now(timezone.utc)
    if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset() is None:raise ValueError("aware evaluation time required")
    return now.astimezone(timezone.utc)

@contextmanager
def _private_root(root):
    # Walk the explicit POSIX path by directory descriptors, never follow links.
    if os.name!="posix" or not all(hasattr(os,n) for n in ("O_NOFOLLOW","O_DIRECTORY","O_NONBLOCK","getuid")):
        raise ValueError("POSIX private reports required")
    root=Path(os.path.abspath(root));flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    fd=os.open(root.anchor,flags)
    try:
        for part in root.parts[1:]:
            child=os.open(part,flags,dir_fd=fd);os.close(fd);fd=child
        info=os.fstat(fd)
        if info.st_uid!=os.getuid() or info.st_mode&0o022:raise ValueError("untrusted report directory")
        yield fd
    finally:os.close(fd)
GIB=1024**3
STATES=("READY","RUNNING","CONTINUE","DONE","WAIT_MEDIA","WAIT_APPROVAL","WAIT_PROOF","WAIT_RESOURCES","RETRY")
def integer(v):
    return v if type(v) is int and 0<=v<=2**63-1 else None
def read_report(root,name,limit,now,max_age,*,require_timestamp=True):
    try:
        if type(name) is not str or name not in _LIMITS or type(limit) is not int or not 1<=limit<=_LIMITS[name]:
            return None,{"state":"unavailable"}
        if require_timestamp is not (name!="media-review-input.local.json"):
            return None,{"state":"unavailable"}
        with _private_root(root) as directory:
            fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=directory)
            with os.fdopen(fd,"rb") as f:
                before=os.fstat(f.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.getuid() or before.st_mode&0o077
                        or before.st_nlink!=1 or not 1<=before.st_size<=limit):return None,{"state":"unavailable"}
                raw=f.read(limit+1);after=os.fstat(f.fileno())
            identity=lambda v:(v.st_dev,v.st_ino,v.st_mode,v.st_uid,v.st_nlink,v.st_size,v.st_mtime_ns,v.st_ctime_ns)
            current=os.stat(name,dir_fd=directory,follow_symlinks=False)
            if len(raw)!=before.st_size or len(raw)>limit or identity(before)!=identity(after) or identity(before)!=identity(current):
                return None,{"state":"unavailable"}
        d=json.loads(raw,object_pairs_hook=_unique,parse_constant=_constant)
        if not isinstance(d,dict):return None,{"state":"unavailable"}
        if not require_timestamp:return d,{"state":"configured"}
        stamp=d.get("updated") or d.get("created_utc")
        t=datetime.fromisoformat(stamp)
        if t.tzinfo is None:return None,{"state":"unavailable"}
        age=(now-t).total_seconds()
        if age<0:return None,{"state":"unavailable"}
        return d,{"state":"fresh" if age<=max_age else "stale","as_of":t.isoformat(),"age_seconds":int(age)}
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):return None,{"state":"unavailable"}
def planning_review(root,now):
    d,source=read_report(root,"jodata-planning.local.json",8192,now,3600)
    if d is None or d.get("schema")!="jodata-planning-review-v1":return None
    def date(value):
        try:
            t=datetime.fromisoformat(value)
            if t.tzinfo is None or (now-t).total_seconds()<0 or t>datetime.fromisoformat(source["as_of"]):return None
            return t.isoformat()
        except (ValueError,TypeError,OverflowError):return None
    cap=d.get("capacity");v7=d.get("v7")
    out={"capacity":None,"v7":None,"source":source}
    if isinstance(cap,dict) and date(cap.get("as_of")):
        vals={k:integer(cap.get(k)) for k in ("allocated_bytes","admission_ceiling_bytes","old_export_bytes","old_export_count")}
        if all(v is not None for v in vals.values()) and vals["admission_ceiling_bytes"]>0:
            out["capacity"]={"as_of":date(cap["as_of"]),**vals}
    if isinstance(v7,dict) and date(v7.get("as_of")) and v7.get("status")=="PREPARED_NOT_AUTHORIZED" and v7.get("activation_authorized") is False:
        vals={k:integer(v7.get(k)) for k in ("software_tests","lifecycle_tests","rollback_fixtures")}
        if all(v is not None for v in vals.values()):
            out["v7"]={"as_of":date(v7["as_of"]),"status":"PREPARED_NOT_AUTHORIZED",**vals,"independent_restore_pending":v7.get("independent_restore_pending") if type(v7.get("independent_restore_pending")) is bool else None,"actual_boot_test":v7.get("actual_boot_test") if type(v7.get("actual_boot_test")) is bool else None}
    return out


def _daily_work(raw,source):
    """Use only the owner's booked deltas; the day is its local calendar day."""
    if not isinstance(raw,dict):return None
    try:
        day=raw.get("day")
        parsed=date.fromisoformat(day)
        stamp=datetime.fromisoformat(source["as_of"]).astimezone(timezone.utc)
        if parsed.isoformat()!=day or abs((parsed-stamp.date()).days)>1:return None
    except (ValueError,TypeError,KeyError,OverflowError):return None
    return {"day":day,**{k:integer(raw.get(k)) for k in
            ("inventoried","confirmed","classified","reclaimed_bytes")}}


def _resource_wait_counts(jobs):
    """Recognize exact owner reason codes; never copy private diagnostic text."""
    mapping={"20-GiB-Zwischenspeicherbudget erreicht; keine automatische Loeschung":"cache_budget_waiting",
             "IO_PRESSURE":"io_waiting","IO_PRESSURE_UNKNOWN":"io_unknown_waiting"}
    counts=dict(cache_budget_waiting=0,io_waiting=0,io_unknown_waiting=0,other_resource_waiting=0)
    for row in jobs:
        if row["state"]!="WAIT_RESOURCES":continue
        p=row.get("progress")
        reasons=[p[k] for k in ("reason","resource_wait") if k in p] if isinstance(p,dict) else []
        # Some owner paths preserve previous progress. Contradictory or
        # malformed reason fields do not establish which resource is blocked.
        key="other_resource_waiting"
        if reasons and all(isinstance(v,str) and v==reasons[0] for v in reasons):
            key=mapping.get(reasons[0],key)
        counts[key]+=1
    return counts


def overview(root,now=None):
    """Aggregate the known private report files from an explicit root only."""
    now=_when(now)
    q,qs=read_report(root,"dauerbetrieb.json",4*1024**2,now,900)
    cat,cs=read_report(root,"zentrale_live.json",512*1024,now,3600)
    out={"as_of":now.isoformat(),"queue_source":qs,"catalog_source":cs,"storage":None,"jobs":None,"cleanup":None,"photos":None,"audio":None,"backup":None,"catalog":None,"daily_work":None}
    out["planning"]=planning_review(root,now)
    if cat is not None:
        inv=cat.get("inventory")
        if isinstance(inv,dict):
            out["catalog"]={"files":integer(inv.get("files")),"complete":inv.get("all_known_scopes_complete") is True,"whole_machine":inv.get("not_a_whole_machine_scan") is False}
    if q is None or not isinstance(q.get("jobs"),list) or len(q["jobs"])>256:return out
    jobs={}
    for row in q["jobs"]:
        if not isinstance(row,dict) or not isinstance(row.get("name"),str) or not 1<=len(row["name"])<=512 or row.get("state") not in STATES or row["name"] in jobs:return out
        jobs[row["name"]]=row
    def progress(name):
        row=jobs.get(name,{})
        p=row.get("progress")
        return row,p if isinstance(p,dict) else {}
    now_s=int(now.timestamp())
    overdue=[r for r in jobs.values() if integer(r.get("due")) is not None and r["due"]<=now_s and r["state"]!="RUNNING"]
    out["jobs"]={"total":len(jobs),"states":{s:sum(r["state"]==s for r in jobs.values()) for s in STATES},"overdue":len(overdue),**_resource_wait_counts(jobs.values())}
    out["daily_work"]=_daily_work(q.get("daily_work"),qs)
    reserve,p=progress("nvme-reserve")
    finished=integer(reserve.get("last_finished"))
    age=int(now.timestamp())-finished if finished is not None else None
    out["storage"]={"free_bytes":integer(p.get("available_bytes")),"normal_gib":integer(p.get("normal_gib")),"critical_gib":integer(p.get("critical_gib")),"age_seconds":age if age is not None and age>=0 else None,"fresh":qs["state"]=="fresh" and integer(p.get("available_bytes")) is not None and age is not None and 0<=age<=900}
    row,p=progress("dubletten-ausfuehrung");blocked=p.get("blocked")
    out["cleanup"]={"state":row.get("state"),"removed":integer(p.get("removed")),"bytes":integer(p.get("allocated_removed_bytes")),"cycle":integer(p.get("cycle")),"interrupted":integer(blocked.get("INTERRUPTED_RECEIPT")) if isinstance(blocked,dict) else None}
    planned=None
    for key,name in (("photos","medien-foto-pruefung"),("audio","medien-audio-pruefung")):
        row,p=progress(name)
        out[key]={"state":row.get("state"),**{k:integer(p.get(k)) for k in ("total","cursor","verified","compared","blocked","stale")}}
        if row.get("state")=="READY" and type(row.get("attempts")) is int and row.get("attempts")==0 and out[key]["total"] is None:
            if planned is None:
                planned,_=read_report(root,"media-review-input.local.json",1024*1024,now,0,require_timestamp=False)
                planned=planned or {}
            items=planned.get(key)
            if planned.get("schema")=="jodata-media-review-v1" and isinstance(items,list) and len(items)<=(300 if key=="photos" else 100):
                out[key]["total"]=len(items)
                out[key]["cursor"]=out[key]["verified"]=out[key]["compared"]=out[key]["blocked"]=0
                out[key]["planned_only"]=True
    cloud=[r for n,r in jobs.items() if n.startswith("projekt-cloud/")]
    proven=[r for r in cloud if r["state"]=="DONE" and isinstance(r.get("progress"),dict) and r["progress"].get("external_verified") is True and r["progress"].get("restore_verified") is True]
    archives=[r for n,r in jobs.items() if n.startswith("projekt-db-archiv/") or n=="projekt-kontrollarchiv"]
    out["backup"]={"cloud_total":len(cloud),"cloud_verified":len(proven),"cloud_partial":sum(r["progress"].get("coverage")=="PARTIAL" for r in proven),"archive_waiting":sum(r["state"] in ("WAIT_RESOURCES","WAIT_PROOF","RETRY") for r in archives)}
    return out

# Original JoHome data-card layout, rendered locally without its server, login,
# refresh timer or API. No input report content is inserted as arbitrary HTML.
_LABELS={"READY":"Bereit","RUNNING":"Läuft","CONTINUE":"Wird fortgesetzt","DONE":"Etappe fertig",
         "WAIT_MEDIA":"Wartet auf Medium","WAIT_APPROVAL":"Wartet auf Freigabe","WAIT_PROOF":"Wartet auf Nachweis",
         "WAIT_RESOURCES":"Wartet auf Ressourcen","RETRY":"Neuer Versuch geplant"}
_STAMP_STATE={"fresh":"Bericht aktuell","stale":"Bericht veraltet / historische Werte","unavailable":"Nicht verfügbar"}


def _obj(value):return value if isinstance(value,dict) else {}
def _n(value):return str(value) if integer(value) is not None else "unbekannt"
def _gib(value):return f"{value/GIB:.2f} GiB" if integer(value) is not None else "unbekannt"
def _dated(value):
    try:
        stamp=datetime.fromisoformat(value)
        if stamp.tzinfo is not None:return stamp.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except (ValueError,TypeError,OverflowError):pass
    return "Zeitpunkt unbekannt"

def _source(value):
    value=_obj(value);status=_STAMP_STATE.get(value.get("state"),"Nicht verfügbar")
    try:
        stamp=datetime.fromisoformat(value.get("as_of"))
        if stamp.tzinfo is not None:status+=" · "+stamp.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except (ValueError,TypeError,OverflowError):pass
    return status


def render_html(data):
    """Render only the aggregate, in the original card order, no network/JS."""
    def card(title,value,detail):
        return '<article class="card"><h3>'+escape(title)+'</h3><strong>'+escape(value)+'</strong><p>'+escape(detail)+'</p></article>'
    q=_obj(data.get("queue_source"));c=_obj(data.get("catalog_source"));s=_obj(data.get("storage"));cl=_obj(data.get("cleanup"));b=_obj(data.get("backup"));cat=_obj(data.get("catalog"));plan=_obj(data.get("planning"));cap=_obj(plan.get("capacity"));v7=_obj(plan.get("v7"));jobs=_obj(data.get("jobs"))
    cards=[card("Freier SSD-Speicher",_gib(s.get("free_bytes")),"Normalreserve: "+_n(s.get("normal_gib"))+" GiB · "+("aktuell" if s.get("fresh") is True and q.get("state")=="fresh" else "nicht aktuell")),
           card("Dubletten · aktuelle Charge",_n(cl.get("removed")),"Bereinigt: "+_gib(cl.get("bytes"))+" · gesperrte Sonderfälle: "+_n(cl.get("interrupted")))]
    for key,label,field in (("photos","Foto-Prüfung","verified"),("audio","Musikvergleich","compared")):
        v=_obj(data.get(key));cards.append(card(label,_n(v.get(field))+" / "+_n(v.get("total")),_LABELS.get(v.get("state"),"Keine Daten")+(" · Nur geplant" if v.get("planned_only") is True else "")+" · kein Löschbeleg"))
    cards.extend([card("Cloud-Sicherungsnachweise",_n(b.get("cloud_verified"))+" / "+_n(b.get("cloud_total")),_n(b.get("cloud_partial"))+" Teilnachweise · "+_n(b.get("archive_waiting"))+" Archivaufträge warten"),
                  card("Dateikatalog",_n(cat.get("files")),_source(c)+(" · bekannte Bereiche vollständig" if cat.get("complete") is True else " · Vollständigkeit nicht belegt"))])
    planning=[card("Sicherungsspeicher · letzter Prüfbericht",_gib(cap.get("allocated_bytes"))+" / "+_gib(cap.get("admission_ceiling_bytes")),"Historischer Prüfbericht · "+_dated(cap.get("as_of"))+" · "+_n(cap.get("old_export_count"))+" Alt-Exporte · "+_gib(cap.get("old_export_bytes"))+" Kandidaten, keine Freigabe"),
              card("HDD-Wechsel · V7","Vorbereitet" if v7.get("status")=="PREPARED_NOT_AUTHORIZED" else "unbekannt","Dokumentierter Stand · "+_dated(v7.get("as_of"))+" · "+_n(v7.get("software_tests"))+" Softwaretests · "+_n(v7.get("lifecycle_tests"))+" Lebenszyklus-Tests · "+_n(v7.get("rollback_fixtures"))+" Rückbauproben · Keine Aktivierungsfreigabe"+ (" · unabhängiger Restore offen" if v7.get("independent_restore_pending") is True else "")+(" · echter Neustart nicht belegt" if v7.get("actual_boot_test") is not True else " · dokumentierter Neustart"))]
    daily=_obj(data.get("daily_work"))
    daily_cards=[card("Inventur · neue Einträge",_n(daily.get("inventoried")),"Vom Owner gebucht"),
                 card("SHA-256 · bestätigte Dateien",_n(daily.get("confirmed")),"Vom Owner gebucht"),
                 card("Inhaltsprüfung · klassifiziert",_n(daily.get("classified")),"Vom Owner gebucht"),
                 card("Gebuchte Transport-/Exportbereinigung",_gib(daily.get("reclaimed_bytes")),"Nicht gesamte Speicherfreigabe")]
    daily_day=escape(daily.get("day","unbekannt"))
    counts=_obj(jobs.get("states"));listed="".join("<li>"+escape(label)+": "+_n(counts[key])+"</li>" for key,label in _LABELS.items() if integer(counts.get(key)) is not None and counts[key]>0)
    return '''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>JoHome · JoData</title><style>body{font:16px system-ui,sans-serif;color:#142238;background:#f1f5f9;max-width:1000px;margin:auto;padding:1rem} .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:1rem}.card{background:white;border:1px solid #d5deea;border-radius:12px;padding:1rem;overflow-wrap:anywhere}h3{margin:0 0 .65rem}strong{font-size:1.55rem}p{line-height:1.4}.notice{padding:1rem;background:#fff3d4;border-radius:10px}</style></head><body><main><h1>JoData · Systemübersicht</h1><p class="notice">Warteschlange: '''+escape(_source(q))+'''</p><div class="grid">'''+"".join(cards)+'''</div><h2>Gebuchte Tagesarbeit</h2><p>Lokaler Tag des Berichts: ''' + daily_day + ''' · ''' + escape(_source(q)) + '''. Fehlende Zähler sind unbekannt; keine Schätzung aus Auftragsfortschritt.</p><div class="grid">''' + "".join(daily_cards) + '''</div><h2>Speicherplanung</h2><div class="grid">'''+"".join(planning)+'''</div><h2>Auftragsstatus</h2><p>'''+_n(jobs.get("total"))+''' Aufträge · '''+_n(jobs.get("overdue"))+''' fällig · '''+_n(jobs.get("cache_budget_waiting"))+''' warten am Zwischenspeicherlimit · ''' + _n(jobs.get("io_waiting")) + ''' wegen I/O-Druck · ''' + _n(jobs.get("io_unknown_waiting")) + ''' I/O-Zustand unbekannt · ''' + _n(jobs.get("other_resource_waiting")) + ''' sonstiger/ungeklärter Ressourcenbedarf</p><ul>'''+listed+'''</ul><p class="notice">Nur lesend · Keine Lösch- oder Freigabefunktion. Teilnachweise sind keine vollständige Datensicherung. Musikähnlichkeit ist kein Qualitätsnachweis.</p></main></body></html>'''


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports",required=True,type=Path,help="explicit private local report directory")
    parser.add_argument("--html",action="store_true",help="render offline HTML to stdout instead of JSON")
    args=parser.parse_args(argv);report=overview(args.reports)
    print(render_html(report) if args.html else json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2))
    return 0


if __name__=="__main__":raise SystemExit(main())
