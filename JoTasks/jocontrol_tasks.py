"""Read-only projection of the original JoControl task/report queries.

Requires a caller-selected stable, closed SQLite snapshot. No live service
probe, raw result text, provider delivery authorization, database writer,
or private default path. No returned receipt is current GitHub evidence.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import math
import re
import sqlite3
import stat
import time

from .jocontrol_trends import summarize
from .sqlite_snapshot import check_standalone_snapshot
from . import project_owner_review as project_owner
from . import advisory_plan
from .project_scope_review import validate_pins

MAX_JOBS=30
MAX_JOB_PAGE=999_999_999
MAX_TEST_RUNS=12
MAX_SYNC_ATTENTION=10
MAX_QUERY_SECONDS=5
DEVELOPMENT_KINDS=("native_development_plan_v1","native_development_batch_v1","native_project_development_v1")
STATES=("running","queued","paused","done","failed","cancelled")
LEGACY_SYNC_SCOPE = "j.origin='github' AND j.status IN ('done','failed')"
LEGACY_SYNC_STATES = ("unsent", "uncertain", "label_pending", "complete",
                      "invalid_ref", "unknown")
LEGACY_SYNC_STATE_SQL = """CASE WHEN COALESCE((""" + LEGACY_SYNC_SCOPE + """),0)=0
    THEN NULL
    WHEN j.source_ref IS NULL OR typeof(j.source_ref)!='text'
      OR length(j.source_ref) NOT BETWEEN 8 AND 23
      OR substr(j.source_ref,1,7)!='github:'
      OR substr(j.source_ref,8,1) NOT GLOB '[1-9]'
      OR substr(j.source_ref,8) GLOB '*[^0-9]*'
      OR instr(j.source_ref,char(0))!=0 THEN 'invalid_ref'
    WHEN typeof(j.github_synced)!='integer' THEN 'unknown'
    WHEN j.github_synced=0 THEN 'unsent'
    WHEN j.github_synced=-1 THEN 'uncertain'
    WHEN j.github_synced=-2 THEN 'label_pending'
    WHEN j.github_synced=1 THEN 'complete'
    ELSE 'unknown' END"""
# Match the former JoControl filters, including failed attempts of recurring jobs.
JOB_FILTERS = {
    "all": "1",
    "queued": "j.status IN ('running','queued','paused')",
    "failed": "(j.status='failed' OR j.last_outcome='failed')",
    "done": "j.status='done'",
    "paused": "j.status='paused'",
    "cancelled": "j.status='cancelled'",
}


def _identity(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
        raise ValueError("Regular standalone SQLite snapshot required")
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def open_read_only(db_path):
    path=Path(db_path)
    _identity(path)
    path=check_standalone_snapshot(path)
    conn=sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True,timeout=.5)
    try:
        conn.row_factory=sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        deadline=time.monotonic()+MAX_QUERY_SECONDS
        conn.set_progress_handler(lambda: int(time.monotonic()>deadline),1000)
        return conn
    except BaseException:
        conn.close()
        raise


def _table(conn,name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? AND rootpage>0",(name,)
    ).fetchone() is not None


def _text(value,length,default=""):
    return value[:length] if type(value) is str else default


def _int(value,minimum=0,maximum=10**18):
    if type(value) is not int or not minimum<=value<=maximum:
        raise ValueError("Invalid snapshot integer")
    return value


def _numeric(value):
    return value if type(value) in (int,float) and -1e15<=value<=1e15 and math.isfinite(value) else None


def _job(row):
    state=row["status"]
    data={"id":_int(row["id"],1),"title":_text(row["title"],120),
          "kind":_text(row["kind"],64),"status":state if state in STATES else "unknown",
          "priority":_int(row["priority"],0,100),"origin":_text(row["origin"],32),
          "created":_text(row["created"],64,None),"started":_text(row["started"],64,None),
          "finished":_text(row["finished"],64,None),"due":_numeric(row["due"]),
          "repeat_seconds":_int(row["repeat_seconds"]),"attempts":_int(row["attempts"]),
          "last_outcome":_text(row["last_outcome"],32)}
    if row["legacy_sync_state"] in LEGACY_SYNC_STATES:
        data["legacy_sync_state"]=row["legacy_sync_state"]
    return data


def _development_focus(conn, job_columns, include_advisory_plans):
    """Original focus selection, in the same consistent read transaction."""
    # The current development parent is independent of historical
    # priority, filtering and pagination. Never expose its raw grant.
    result_column="NULL AS focus_result"
    if include_advisory_plans and "result" in job_columns:
        # Only the existing public advisory/batch formats. The active
        # project-decomposition result format remains with its specialist.
        # Apply the original parser's byte limits before fetching the value.
        result_column="""CASE WHEN typeof(j.result)='text' AND
              ((j.kind='native_development_plan_v1' AND length(CAST(j.result AS BLOB))<=65536)
                OR (j.kind='native_development_batch_v1' AND length(CAST(j.result AS BLOB))<=4194304))
              THEN j.result ELSE NULL END AS focus_result"""
    focus=conn.execute(
        """SELECT j.id,substr(j.title,1,120) AS title,j.kind,j.status,j.priority,
                  substr(j.last_outcome,1,100) AS last_outcome,"""+result_column+
        """ FROM jobs j WHERE j.origin='jocontrol' AND j.kind IN (?, ?, ?)
            ORDER BY CASE WHEN j.status IN ('queued','running') THEN 0 ELSE 1 END,
                     j.id DESC LIMIT 1""",DEVELOPMENT_KINDS).fetchone()
    if focus is None:
        return None
    status=focus["status"]
    data={"id":_int(focus["id"],1),"title":_text(focus["title"],120),
          "kind":focus["kind"],"status":status if status in STATES else "unknown",
          "priority":_int(focus["priority"],0,100),
          "last_outcome":_text(focus["last_outcome"],100)}
    if include_advisory_plans:
        raw=focus["focus_result"]
        if focus["kind"]=="native_development_plan_v1":
            data["native_plan"]=advisory_plan.summary(raw)
        elif focus["kind"]=="native_development_batch_v1":
            data["native_batch"]=advisory_plan.native_batch_summary(raw)
    return data


def tasks_snapshot(db_path: Path,*,job_filter="all",page=1,project_pins=None,
                   include_advisory_plans=False):
    """Project one bounded read snapshot, not an installed owner state."""
    if type(include_advisory_plans) is not bool:
        raise ValueError("Keine eindeutige Plananzeige-Auswahl")
    if type(page) is not int or not 1<=page<=MAX_JOB_PAGE:
        raise ValueError("Ungültige Auftragsseite")
    if type(job_filter) is not str or job_filter not in JOB_FILTERS:
        raise ValueError("Ungültiger Auftragsfilter")
    registry={}
    if project_pins is not None:
        if type(project_pins) is not dict or len(project_pins)>64:
            raise ValueError("Invalid trusted project pin registry")
        for repo_id,pins in project_pins.items():
            verified=validate_pins(pins)
            if type(repo_id) is not int or repo_id!=verified["repository_id"]:
                raise ValueError("Project pin registry mismatch")
            registry[repo_id]=verified
    try:
        path=Path(db_path)
        identity=_identity(path)
        path=path.resolve(strict=True)
        conn=open_read_only(path)
        try:
            conn.execute("BEGIN")
            if not _table(conn,"jobs"):
                raise ValueError("Missing real jobs table")
            counts=dict.fromkeys(STATES,0)
            unknown_count=0
            for row in conn.execute(
                    "SELECT CASE WHEN status IN ('running','queued','paused','done','failed','cancelled') "
                    "THEN status ELSE 'unknown' END AS state,COUNT(*) AS n FROM jobs GROUP BY state"):
                if row["state"] in STATES:
                    counts[row["state"]]=_int(row["n"])
                else:
                    unknown_count+=_int(row["n"])
            matched_total=_int(conn.execute(
                "SELECT COUNT(*) FROM jobs j WHERE "+JOB_FILTERS[job_filter]
            ).fetchone()[0])
            page_count=max(1,(matched_total+MAX_JOBS-1)//MAX_JOBS)
            page=min(page,page_count)
            offset=(page-1)*MAX_JOBS
            history_present=_table(conn,"job_runs")
            # A view or virtual table with that name is not an authoritative history.
            if not history_present and conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='job_runs'").fetchone():
                raise ValueError("Untrusted history object")
            test_runs=[]
            if history_present:
                test_runs=[dict(r) for r in conn.execute(
                    """SELECT id,job_id,attempt,substr(kind,1,128) AS kind,
                              substr(status,1,128) AS status,substr(started,1,128) AS started,
                              substr(finished,1,128) AS finished,passed,failed,errors,skipped,duration_ms,
                              substr(git_revision,1,128) AS git_revision,
                              substr(suite_signature,1,128) AS suite_signature,
                              substr(provenance,1,128) AS provenance
                       FROM job_runs WHERE kind='jolight_cpu_smoke'
                       ORDER BY finished DESC,id DESC LIMIT ?""",(MAX_TEST_RUNS,)
                )]
            job_columns={row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
            current_development=_development_focus(conn,job_columns,include_advisory_plans)
            sync_available={"source_ref","github_synced"}<=job_columns
            sync_state=(LEGACY_SYNC_STATE_SQL if sync_available else
                        "CASE WHEN "+LEGACY_SYNC_SCOPE+" THEN 'unknown' ELSE NULL END")
            legacy_sync={"available":sync_available}
            if sync_available:
                sync_counts=dict.fromkeys(LEGACY_SYNC_STATES,0)
                for entry in conn.execute(
                    "SELECT "+sync_state+" AS phase,COUNT(*) AS n FROM jobs j"
                    " WHERE "+LEGACY_SYNC_SCOPE+" GROUP BY phase"):
                    sync_counts[entry["phase"]]=_int(entry["n"])
                attention=[{"id":_int(entry["id"],1),"phase":entry["phase"]} for entry in conn.execute(
                    "SELECT id,"+sync_state+" AS phase FROM jobs j WHERE "+LEGACY_SYNC_SCOPE
                    +" AND ("+sync_state+") IN ('uncertain','invalid_ref','unknown')"
                    +" ORDER BY id LIMIT ?",(MAX_SYNC_ATTENTION,)
                )]
                legacy_sync.update(counts=sync_counts,attention=attention,
                    attention_total=sum(sync_counts[k] for k in ("uncertain","invalid_ref","unknown")))
            # Default never reads raw owner results. The authenticated local
            # caller may supply independently reviewed project pins to get
            # only the original minimal verified paused-project summary.
            project_columns="NULL AS project_ref,NULL AS project_result"
            project_params=()
            if registry and {"source_ref","result"}<=job_columns:
                patterns=tuple("manual-work-v2:"+str(repo_id)+":*" for repo_id in sorted(registry))
                condition=("j.kind='manual_work_handoff_v1' AND j.status='paused' "
                           "AND j.attempts=0 AND j.origin='jocontrol' AND ("+
                           " OR ".join("j.source_ref GLOB ?" for _ in patterns)+")")
                project_columns=("CASE WHEN "+condition+" THEN substr(j.source_ref,1,128) END AS project_ref,"
                    "CASE WHEN "+condition+" THEN substr(j.result,1,"+
                    str(project_owner.MAX_OWNER_REVIEW_BYTES+1)+") END AS project_result")
                project_params=patterns+patterns
            rows=conn.execute(
                """SELECT j.id,substr(j.title,1,120) AS title,substr(j.kind,1,64) AS kind,
                          CASE WHEN j.status IN ('running','queued','paused','done','failed','cancelled')
                               THEN j.status ELSE 'unknown' END AS status,
                          j.priority,substr(j.origin,1,32) AS origin,
                          substr(j.created,1,64) AS created,substr(j.started,1,64) AS started,
                          substr(j.finished,1,64) AS finished,j.due,j.repeat_seconds,
                          j.attempts,substr(j.last_outcome,1,32) AS last_outcome,"""+sync_state+
                " AS legacy_sync_state,"+project_columns+" FROM jobs j WHERE "+JOB_FILTERS[job_filter]+
                """ ORDER BY CASE j.status WHEN 'running' THEN 0
                        WHEN 'queued' THEN 1 WHEN 'paused' THEN 2 ELSE 3 END,
                        j.priority DESC,j.id DESC LIMIT ? OFFSET ?""",(*project_params,MAX_JOBS,offset))
            jobs=[]
            for row in rows:
                item=_job(row)
                ref=row["project_ref"]
                match=re.fullmatch(r"manual-work-v2:([1-9][0-9]{0,17}):[a-f0-9]{32}",ref) if type(ref) is str else None
                if match is not None and int(match[1]) in registry:
                    item["project_review"]=project_owner.stored_review_summary(
                        row["project_result"],ref,status=item["status"],attempts=item["attempts"],
                        origin=item["origin"],job_id=item["id"],pins=registry[int(match[1])])
                jobs.append(item)
        finally:
            conn.close()
        check_standalone_snapshot(path)
        if _identity(path)!=identity:
            raise ValueError("Snapshot changed")
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError) as exc:
        raise RuntimeError("JoTasks-Datenbankkopie nicht lesbar oder nicht stabil") from exc
    # Return only bounded, validated historical fields. Raw result, source_ref,
    # owner receipt, private repository links and correction inputs are omitted.
    cleaned=[]
    for row in test_runs:
        cleaned.append({key:(_text(value,128,None) if key in
            ("kind","status","started","finished","git_revision","suite_signature","provenance")
            else value if value is None or type(value) is int and 0<=value<=10**18 else "invalid")
            for key,value in row.items()})
    return {"current_development":current_development,
            "as_of":datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source":"jotasks_sqlite_read_only","snapshot_only":True,
            "worker_online":None,"worker":{"state":"unknown","substate":""},
            "total":sum(counts.values())+unknown_count,"unknown_count":unknown_count,
            "matched_total":matched_total,"job_page":page,"job_page_count":page_count,
            "counts":counts,"jobs":jobs,"legacy_github_sync":legacy_sync,
            "test_history":{"available":history_present,"runs":cleaned,
                            "comparison":summarize(cleaned),"limited":len(cleaned)==MAX_TEST_RUNS},
            "limited":matched_total>len(jobs)}
