"""Transactional schedule adapter; independent host receipt required."""
import time
import project_schedule as plan
import project_host_evidence as host_evidence
import project_scoped_evidence as scoped_evidence
import project_pinned_launcher as pinned_launcher
import project_resource_gate as resources

PREFIX = "project-schedule-v1:"
PROFILE = "jotasks-scheduled-offline-v1"

def trusted_host_evidence():
    # Only independently issued local root-owned evidence; no producer here.
    return host_evidence.read()

def now_epoch():
    return int(time.time())

def evidence(now):
    v = trusted_host_evidence()
    if (type(v) is not tuple or len(v) != 3 or v[:2] != (True, "inactive")
            or v[0] is not True or not plan.integer(v[2], 1)
            or not 0 <= now-v[2] <= plan.MAX_EVIDENCE_AGE):
        return None
    return v

def admission_evidence(key,project,generation,policy,now):
    if project.parallel:
        if not pinned_launcher.available():return None
        stamp=scoped_evidence.read(key,generation,policy)
        if not plan.integer(stamp,1) or not 0<=now-stamp<=scoped_evidence.MAX_AGE:
            return None
        return stamp
    return evidence(now)

def schedule_for(key, project, generation, policy):
    return plan.Schedule(key, generation, policy, *project.schedule)

def history(conn, schedule):
    ids = {PREFIX+schedule.request_id(i): i for i in range(schedule.slots)}
    marks = conn.execute("""SELECT outcome FROM project_development_audit
        WHERE project=? AND generation=? AND policy=? AND event='schedule_slot' LIMIT 9""",
        (schedule.project,schedule.generation,schedule.policy)).fetchall()
    slots = [int(x[0]) for x in marks if x[0] in tuple(str(i) for i in range(schedule.slots+1))]
    if len(slots) != len(marks) or len(set(slots)) != len(slots):
        raise ValueError("SCHEDULE_HISTORY")
    consumed, job_ids = set(), set()
    for ref, slot in ids.items():
        row = conn.execute("""SELECT j.id,j.kind,j.origin,p.project,p.generation,p.policy
            FROM jobs j LEFT JOIN project_development_jobs p ON p.job_id=j.id
            WHERE j.source_ref=?""", (ref,)).fetchone()
        if row is not None:
            if tuple(row)[1:] != ("project_development_check_v1","project_development",
                                 schedule.project,schedule.generation,schedule.policy):
                raise ValueError("SCHEDULE_HISTORY")
            receipt = conn.execute("""SELECT count(*) FROM project_development_audit
                WHERE job_id=? AND project=? AND generation=? AND policy=?
                AND event='decision' AND outcome='schedule_allowed'""",
                (row[0],schedule.project,schedule.generation,schedule.policy)).fetchone()[0]
            if receipt != 1 or slot not in slots:
                raise ValueError("SCHEDULE_HISTORY")
            consumed.add(ref[len(PREFIX):])
            job_ids.add(row[0])
    receipts = conn.execute("""SELECT job_id FROM project_development_audit
        WHERE project=? AND generation=? AND policy=? AND event='decision'
        AND outcome='schedule_allowed' LIMIT 8""",
        (schedule.project,schedule.generation,schedule.policy)).fetchall()
    if len(receipts) != len(job_ids) or {r[0] for r in receipts} != job_ids:
        raise ValueError("SCHEDULE_HISTORY")
    return frozenset(consumed), max(slots, default=-1)

def mark(conn, audit, stamp, schedule, slot, previous):
    if slot > previous:
        audit(conn,stamp,schedule.project,schedule.generation,schedule.policy,
              "schedule_slot",str(slot))

def tick(conn, owner, key, project, permission, *, audit, kind, origin, case):
    generation, active, policy = permission
    if not active or not owner.fixed_test_allowed(key,project,generation,policy,permission,eligible_job=True):
        return None
    schedule = schedule_for(key,project,generation,policy)
    if not schedule.valid():
        return None
    now = now_epoch()
    if now < schedule.begins:
        return None
    slot = min((now-schedule.begins)//plan.INTERVAL,schedule.slots)
    consumed, previous = history(conn,schedule)
    if previous > slot:
        return None
    mark(conn,audit,owner.now,schedule,slot,previous)
    if slot >= schedule.slots:
        return None
    host = admission_evidence(key,project,generation,policy,now)
    if host is None or owner.unresolved(conn,key):
        return None
    count = conn.execute("""SELECT count(*) FROM project_development_jobs p
        JOIN jobs j ON p.job_id=j.id WHERE p.project=?
        AND j.status IN ('queued','running','paused')""",(key,)).fetchone()[0]
    if project.parallel:
        observation = plan.ScopedObservation(schedule.digest(),generation,True,policy,
            True,host,resources.reasons(),count,consumed,slot,not owner.audit_blocked)
        verdict = plan.preview_scoped(schedule,observation,now)
    else:
        observation = plan.Observation(schedule.digest(),generation,True,policy,
            host[0],host[1],host[2],resources.reasons(),count,consumed,slot,not owner.audit_blocked)
        verdict = plan.preview(schedule,observation,now)
    if verdict["reason"] != "candidate":
        return None
    # Recheck the window and independent evidence after resource sampling.
    current = now_epoch()
    if (current-schedule.begins)//plan.INTERVAL != slot or admission_evidence(key,project,generation,policy,current) is None:
        return None
    job_id = conn.execute("""INSERT INTO jobs(kind,title,origin,source_ref,created)
        VALUES(?,?,?,?,?)""",(kind,"Zeitgesteuerte Offline-Prüfung",origin,
        PREFIX+verdict["request_id"],owner.now())).lastrowid
    conn.execute("""INSERT INTO project_development_jobs
        (job_id,project,generation,policy,case_name,input_value)
        VALUES(?,?,?,?,?,NULL)""",(job_id,key,generation,policy,case))
    audit(conn,owner.now,key,generation,policy,"decision","schedule_allowed",job_id)
    return job_id

def claim_status(conn, key, project, generation, policy, ref, now):
    if project.schedule is None:
        return "denied"
    schedule = schedule_for(key,project,generation,policy)
    if not schedule.valid() or now<schedule.begins:
        return "denied"
    slot=(now-schedule.begins)//plan.INTERVAL
    if slot>=schedule.slots or ref != PREFIX+schedule.request_id(slot):
        return "denied"
    consumed, previous = history(conn,schedule)
    if previous != slot or ref[len(PREFIX):] not in consumed:
        return "denied"
    return "eligible" if admission_evidence(key,project,generation,policy,now) is not None else "wait"
