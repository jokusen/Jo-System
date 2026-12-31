"""Non-authorizing bridge to the existing owner reservation.

Only the isolated journal fixture is written. No schema migration, queue
mutation, receipt publication, process launch or signal is implemented.
Caller holds the existing owner lock and transaction; synthetic observations
remain fixture inputs, never independent process evidence.
"""
import hashlib
import json

import project_development as owner_code
import project_prelaunch_contract as contract
import project_prelaunch_journal as journal
import project_schedule as schedule
import project_schedule_owner as scheduler
import project_regression as regression
import project_pinned_launcher as launcher
import project_resource_gate as resources
import resource_tick_lock as tick_lock


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _derive(conn, owner, job, window, now, boot_now, *, expiry=None):
    journal._transaction(conn)
    require(type(owner) is owner_code.Owner and not owner.audit_blocked
            and owner.configuration is not None, "OWNER_UNAVAILABLE")
    require(schedule.integer(job, 1) and schedule.integer(now, 1)
            and schedule.integer(boot_now, 1) and scheduler.now_epoch() == now
            and owner_code.boot_id() == owner.boot, "OWNER_CLOCK")
    require(type(window) is tick_lock.TickWindow and window.ready(),
            "RESOURCE_WINDOW")
    row = conn.execute("""SELECT j.status,j.attempts,j.source_ref,
        p.project,p.generation,p.policy,p.unit,p.boot,p.case_name,p.input_value,p.retry_id
        FROM jobs j JOIN project_development_jobs p ON p.job_id=j.id
        WHERE j.id=? AND j.kind=? AND j.origin=?""",
        (job,owner_code.KIND,owner_code.ORIGIN)).fetchone()
    require(row is not None, "RESERVATION_MISSING")
    status,attempts,ref,key,generation,policy,unit,boot,case,value,retry = row
    require((status,attempts,boot,case,value,retry) ==
            ("running",1,owner.boot,regression.CASE,None,None)
            and contract.matches(contract.UNIT,unit), "RESERVATION_INVALID")
    project = owner.configuration.projects.get(key)
    require(type(project) is owner_code.Project and project.parallel is True
            and project.regression is True and project.fixed_test is True
            and project.schedule is not None, "PROJECT_SCOPE")
    permission = conn.execute("""SELECT generation,active,policy,revoke_pending
        FROM project_development_permissions WHERE project=?""",(key,)).fetchone()
    require(permission is not None and tuple(permission)==(generation,1,policy,0)
            and owner.fixed_test_allowed(key,project,generation,policy,
                tuple(permission[:3]),eligible_job=True), "OWNER_PERMISSION")
    receipt = conn.execute("""SELECT count(*) FROM project_development_audit
        WHERE job_id=? AND project=? AND generation=? AND policy=?
        AND event='start' AND outcome='authorized'""",
        (job,key,generation,policy)).fetchone()
    require(receipt==(1,) or tuple(receipt)==(1,), "RESERVATION_AUDIT")
    require(scheduler.claim_status(conn,key,project,generation,policy,ref,now)
            == "eligible", "SCHEDULE_OR_EVIDENCE")
    slot_schedule=scheduler.schedule_for(key,project,generation,policy)
    slot=(now-slot_schedule.begins)//schedule.INTERVAL
    require(0<=slot<slot_schedule.slots
            and ref==scheduler.PREFIX+slot_schedule.request_id(slot),
            "SLOT_BINDING")
    require(not resources.reasons(), "RESOURCE_PRESSURE")
    # Reconstruct the existing exact command; never execute it. This bridge
    # runs before dispatch only: sandbox_argv rejects an existing scratch path.
    argv=owner_code.sandbox_argv(unit,project,candidate=(regression.CASE,None))
    require(type(argv) is list and argv and all(type(x) is str for x in argv),
            "ARGV_BINDING")
    digest=hashlib.sha256(json.dumps(argv,separators=(",",":")).encode()).hexdigest()
    require(window.ready() and not resources.reasons()
            and owner_code.boot_id()==owner.boot and scheduler.now_epoch()==now
            and scheduler.claim_status(conn,key,project,generation,policy,ref,now)
            =="eligible","FINAL_OWNER_RECHECK")
    # A model deadline, NOT the expiry of a real receipt or approval.
    limit=min(now+contract.MAX_AGE,slot_schedule.begins+(slot+1)*schedule.INTERVAL)
    if expiry is None:
        expiry=(limit,boot_now+(limit-now))
    wall,mono=expiry
    require(schedule.integer(wall,1) and schedule.integer(mono,1)
            and now<wall<=limit and boot_now<mono<=boot_now+contract.MAX_AGE
            and abs((wall-now)-(mono-boot_now))<=2,"REVIEW_EXPIRED")
    intent=contract.Intent(job,ref[len(scheduler.PREFIX):],key,generation,policy,
        boot,unit,regression.SOURCE_DIGEST,launcher.SHA256,digest,wall,mono)
    require(intent.valid(),"INTENT_INVALID")
    return intent


def reserve(conn, owner, job, window, *, now, boot_now):
    """Reserve a review fixture against the actual durable owner reservation."""
    intent=_derive(conn,owner,job,window,now,boot_now)
    journal.reserve(conn,intent)
    return intent


def _recheck(conn, owner, intent, window, now, boot_now, expected_phase):
    # Reject a caller's incorrect identity without retiring someone else's row.
    row=journal._row(conn,intent)
    require(row[3]==expected_phase,"REVIEW_PHASE")
    try:
        current=_derive(conn,owner,intent.job,window,now,boot_now,
            expiry=(intent.expires_at,intent.expires_boot))
        require(current==intent,"OWNER_INTENT_CHANGED")
    except (OSError,ValueError,TypeError,OverflowError):
        result=journal.cancel(conn,intent,"CANCELLED")
        return {**result,"owner_result":"OWNER_RECHECK_DENIED"}
    return None


def observe(conn, owner, intent, window, sample, *, now, boot_now):
    denial=_recheck(conn,owner,intent,window,now,boot_now,"RESERVED")
    if denial is not None:return denial
    return journal.observe(conn,intent,sample,now=now,boot_now=boot_now,
                           boot=owner.boot,revoked=False)


def retire(conn, owner, intent, window, sample, *, now, boot_now):
    denial=_recheck(conn,owner,intent,window,now,boot_now,"OBSERVED")
    if denial is not None:return denial
    return journal.retire_review(conn,intent,sample,now=now,boot_now=boot_now,
                                 boot=owner.boot,revoked=False)


def retire_protected_fixture(conn,owner,intent,window,sample,*,run,uid,now,boot_now):
    """Test the protected handoff with the real pre-dispatch owner checks.

    No live held-workload support: the existing argv/scratch checks remain
    unchanged, and the private fixture reader cannot publish a real receipt.
    """
    denial=_recheck(conn,owner,intent,window,now,boot_now,"OBSERVED")
    if denial is not None:return denial
    return journal.retire_protected_fixture(conn,intent,sample,run=run,uid=uid,
                now=now,boot_now=boot_now,boot=owner.boot,revoked=False)


def register_signed_fixture(conn,owner,intent,window,challenge,*,now,boot_now):
    """Pre-dispatch owner review; no live bootstrap or issuance."""
    denial=_recheck(conn,owner,intent,window,now,boot_now,"OBSERVED")
    if denial is not None:return denial
    return journal.register_signed_fixture(conn,intent,challenge)


def retire_signed_fixture(conn,owner,intent,window,sample,*,challenge,raw,now,boot_now):
    """Existing owner permission/resource checks remain mandatory."""
    denial=_recheck(conn,owner,intent,window,now,boot_now,"OBSERVED")
    if denial is not None:return denial
    return journal.retire_signed_fixture(conn,intent,sample,challenge=challenge,raw=raw,
                now=now,boot_now=boot_now,boot=owner.boot,revoked=False)
