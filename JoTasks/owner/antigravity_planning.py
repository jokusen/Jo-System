"""One advisory Gemini planning turn in the existing authenticated owner.

A plan is private, untrusted proposal data. It grants no source, GitHub,
execution or hardware authority; existing scoped batch admission remains
the only route to development. No second worker or database.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import subprocess
import time

import antigravity_batch as batch
import antigravity_provider as provider
import organizer_policy
from ops.runner import native_runner as runner
from ops.runner import native_systemd as profile

KIND="native_development_plan_v1"
DOMAIN=b"jotasks-native-planning-once-v1\0"
PREFIX=profile.PLAN_PREFIX
MODEL=provider.MODEL

def need(ok,reason):
    if not ok:raise ValueError(reason)

def mac(grant,key):
    return hmac.digest(key,DOMAIN+batch.wire(grant),"sha256").hex()

def text_field(value,limit,*,multiline=False):
    return (type(value) is str and bool(value.strip()) and value.strip()==value
        and len(value.encode("utf-8"))<=limit
        and all(ch.isprintable() or multiline and ch in "\n\t" for ch in value))

def validate_plan(plan):
    """Closed proposal schema, no shell, paths beyond the catalogue or tools."""
    need(type(plan) is dict and set(plan)=={"status","reason","tasks"}
         and plan["status"] in ("ready","unsupported")
         and type(plan["tasks"]) is list,"NATIVE_PLAN_RESPONSE")
    if plan["status"]=="unsupported":
        need(not plan["tasks"] and text_field(plan["reason"],1024, multiline=True),
             "NATIVE_PLAN_RESPONSE")
        return plan
    need(plan["reason"]=="" and 1<=len(plan["tasks"])<=profile.MAX_BATCH_TASKS,
         "NATIVE_PLAN_RESPONSE")
    tasks=plan["tasks"];seen=set();objectives=set()
    for task in tasks:
        need(type(task) is dict and set(task)=={"id","title","objective","test_file","priority","depends_on"}
             and type(task["id"]) is str and re.fullmatch(r"t[1-9][0-9]{0,2}",task["id"])
             and task["id"] not in seen and text_field(task["title"],120)
             and text_field(task["objective"],1024,multiline=True)
             and type(task["test_file"]) is str and task["test_file"] in profile.TASKS
             and type(task["priority"]) is int and 0<=task["priority"]<=100
             and type(task["depends_on"]) is list
             and all(type(d) is str for d in task["depends_on"])
             and len(task["depends_on"])==len(set(task["depends_on"])),
             "NATIVE_PLAN_TASK")
        semantic=(task["test_file"]," ".join(task["objective"].casefold().split()))
        need(semantic not in objectives,"NATIVE_PLAN_DUPLICATE")
        objectives.add(semantic);seen.add(task["id"])
    need(all(set(t["depends_on"])<=seen-{t["id"]} for t in tasks),"NATIVE_PLAN_DEPENDENCY")
    pending={t["id"]:t for t in tasks};done=set();ordered=[]
    while pending:
        ready=[t for t in pending.values() if set(t["depends_on"])<=done]
        need(bool(ready),"NATIVE_PLAN_CYCLE")
        task=min(ready,key=lambda t:(-t["priority"],int(t["id"][1:])))
        ordered.append(task);done.add(task["id"]);del pending[task["id"]]
    return {"status":"ready","reason":"","tasks":ordered}

def decode_result(request,result,binding):
    need(type(result) is dict and set(result)=={"binding","stdout","returncode","output_sha256"}
         and result["binding"]==binding and type(result["returncode"]) is int
         and result["returncode"]==0 and type(result["stdout"]) is str,
         "NATIVE_PLAN_RESULT_BINDING")
    raw=base64.b64decode(result["stdout"],validate=True)
    need(0<len(raw)<=65536 and hashlib.sha256(raw).hexdigest()==result["output_sha256"],
         "NATIVE_PLAN_RESULT_BINDING")
    reply=json.loads(raw,object_pairs_hook=provider._unique)
    need(type(reply) is dict and reply.get("status")=="SUCCESS"
         and type(reply.get("conversation_id")) is str
         and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",reply["conversation_id"])
         and not reply.get("error") and "structured_output" not in reply
         and type(reply.get("response")) is str
         and 0<len(reply["response"].encode())<=8192,"NATIVE_PLAN_MODEL_RESPONSE")
    plan=validate_plan(json.loads(reply["response"],object_pairs_hook=provider._unique))
    return {"plan":plan,"output_sha256":result["output_sha256"],
            "request_sha256":request["request_sha256"],"execution_authorized":False,
            "delivery_authorized":False,"hardware_action":"NONE"}

def read_state(row,key,phase):
    state=json.loads(row["result"],object_pairs_hook=provider._unique)
    grant=state["grant"];request=grant["request"]
    need(row["kind"]==KIND and row["origin"]=="jocontrol"
         and state["phase"]==phase and grant["parent_id"]==row["id"]
         and grant["action"]=="one-advisory-gemini-plan"
         and grant["model"]==MODEL and grant["cost_policy"]=="NATIVE_SUBSCRIPTION_NO_EXTRA_CREDITS"
         and type(grant["approval_id"]) is str and profile.ID.fullmatch(grant["approval_id"])
         and row["source_ref"]==PREFIX+request["request_id"]
         and request==profile.planning_request(request["goal"],request["request_id"])
         and hmac.compare_digest(state["mac"],mac(grant,key)),"NATIVE_PLAN_GRANT")
    return state

def admit(db,cfg,goal,request_id,*,session_check,origin_verified,key,at):
    """One explicit authenticated POST consents to this exact private goal."""
    need(session_check() is True and origin_verified is True,"NATIVE_PLAN_AUTH")
    batch.require_runtime()
    need(type(request_id) is str and profile.ID.fullmatch(request_id),"NATIVE_PLAN_INPUT")
    # Domain separate planning claims from issue-derived development IDs.
    request_id=hashlib.sha256((PREFIX+request_id).encode("ascii")).hexdigest()[:32]
    request=profile.planning_request(goal,request_id)
    advice=organizer_policy.hybrid_advice(goal)
    # Risk advice remains advisory; the model has no authority even if no
    # flags are found. Unsupported requests can return a proposal refusal.
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        need(session_check() is True,"NATIVE_PLAN_AUTH")
        prior=conn.execute("SELECT * FROM jobs WHERE source_ref=?",(PREFIX+request_id,)).fetchone()
        if prior is not None:
            saved=json.loads(prior["result"]);grant=saved["grant"]
            need(grant["request"]==request and hmac.compare_digest(saved["mac"],mac(grant,key)),
                 "NATIVE_PLAN_DUPLICATE_REQUEST")
            return prior["id"]
        need(not conn.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",
                              (KIND,batch.KIND,"native_project_development_v1")).fetchone(),"NATIVE_PLAN_BUSY")
        parent=conn.execute("""INSERT INTO jobs(kind,title,priority,status,origin,source_ref,created)
            VALUES(?, 'Gemini: Entwicklungsauftrag planen', ?, 'queued','jocontrol',?,?)""",
            (KIND,advice.suggested_priority,PREFIX+request_id,at)).lastrowid
        grant={"parent_id":parent,"approval_id":secrets.token_hex(16),
               "action":"one-advisory-gemini-plan","model":MODEL,
               "cost_policy":"NATIVE_SUBSCRIPTION_NO_EXTRA_CREDITS","request":request}
        state={"grant":grant,"mac":mac(grant,key),"phase":"ready"}
        need(conn.execute("UPDATE jobs SET result=? WHERE id=? AND status='queued'",
                         (batch.wire(state).decode(),parent)).rowcount==1,"NATIVE_PLAN_CAS")
        return parent

def change(conn,row,state,status,at,outcome,due=0):
    need(conn.execute("""UPDATE jobs SET result=?,status=?,due=?,last_outcome=?,
        attempts=CASE WHEN ?='running' THEN 1 ELSE attempts END,
        started=CASE WHEN ?='running' THEN COALESCE(started,?) ELSE started END,
        finished=CASE WHEN ? IN ('done','failed') THEN ? ELSE NULL END
        WHERE id=? AND kind=? AND status=? AND result=?""",
        (batch.wire(state).decode(),status,due,outcome,status,status,at,status,at,
         row["id"],KIND,row["status"],row["result"])).rowcount==1,"NATIVE_PLAN_CAS")

def recover(conn,at):
    conn.execute("""UPDATE jobs SET status='failed',finished=?,last_outcome='NATIVE_PLAN_INTERRUPTED'
        WHERE kind=? AND status='running'""",(at,KIND))

def tick(db,cfg,now,*,clock=time.time,call=None):
    """Existing owner consumes exactly one advisory turn; no auto-replay."""
    import jocontrol_approval_http
    with db() as conn:
        row=conn.execute("SELECT * FROM jobs WHERE kind=? AND status='queued' AND due<=? ORDER BY priority DESC,id LIMIT 1",
                         (KIND,clock())).fetchone()
        if row is None:return False
    state=None
    try:
        batch.require_runtime()
        key=jocontrol_approval_http.read_key(cfg)
        if json.loads(row["result"]).get("phase")=="prepare_ready":
            import antigravity_preparation as prep
            state,plan=prep.verify_auth(row,key,"prepare_ready")
            need(row["attempts"]==1,"NATIVE_PREP_STATE")
            if batch.project_resource_gate.reasons():
                with db() as conn:change(conn,row,state,"queued",now(),"resources_wait",clock()+60)
                return True
            with db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                change(conn,row,state|{"phase":"preparing"},"running",now(),"public_preparation")
                row=conn.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
            state,plan=prep.verify_auth(row,key,"preparing")
            return prep.prepare(db,cfg,row,state,plan,now,key)
        state=read_state(row,key,"ready")
        need(row["attempts"]==0,"NATIVE_PLAN_ALREADY_CONSUMED")
        if batch.project_resource_gate.reasons():
            with db() as conn:change(conn,row,state,"queued",now(),"resources_wait",clock()+60)
            return True
        grant=state["grant"];request=grant["request"]
        binding=runner.plan_binding(row["id"],grant["approval_id"],request["request_id"],request["request_sha256"])
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            change(conn,row,state|{"phase":"dispatching"},"running",now(),"native_planning")
            row=conn.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
        state=json.loads(row["result"])
        if call is None:
            import runner_owner
            call=runner_owner.call_native
        evidence=decode_result(request,call(binding),binding)
        # Recheck the exact consumed grant before persisting the result.
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            active=conn.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
            need(active["status"]=="running" and active["result"]==row["result"],"NATIVE_PLAN_CAS")
            read_state(active,jocontrol_approval_http.read_key(cfg),"dispatching")
            change(conn,row,state|{"phase":"review","evidence":evidence},"done",now(),"plan_review_ready")
        return True
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
        reason=str(exc)
        safe=reason if re.fullmatch(r"NATIVE_[A-Z0-9_]{2,80}",reason) else "NATIVE_PLAN_REJECTED"
        with db() as conn:
            change(conn,row,(state or {})|{"phase":"failed","reason":safe},"failed",now(),safe)
        return True

def summary(raw):
    """Read-only display adapter: show proposal data, never MAC/raw reply."""
    try:
        if len(raw.encode())>64*1024:return None
        state=json.loads(raw,object_pairs_hook=provider._unique)
        request=state["grant"]["request"]
        if request!=profile.planning_request(request["goal"],request["request_id"]):return None
        evidence=state.get("evidence")
        plan=validate_plan(evidence["plan"]) if evidence else None
        phase=state["phase"]
        result={"goal":request["goal"],"plan":plan,"phase":phase,
                "plan_sha256":batch.digest(plan) if plan is not None else None,
                "execution_authorized":False}
        if phase=="prepared":
            result["prepared_batch_sha256"]=state["prepared_batch_sha256"]
            result["prepared_tasks"]=[{"issue":t["issue"],"pr":t["pr"]} for t in state["prepared_tasks"]]
        if phase in ("preparing","prepare_failed"):
            # Expose only validated identifiers and fixed event names. An
            # intent is not proof of success, even after owner recovery.
            log=state.get("preparation_log",[])
            known={t["id"] for t in plan["tasks"]}
            result["public_progress"]=[]
            for entry in log:
                if entry.get("task") in known and entry.get("event") in ("issue_created","pr_created"):
                    field="issue" if entry["event"]=="issue_created" else "pr"
                    number=entry.get(field)
                    if type(number) is int and 1<=number<=9999999:
                        result["public_progress"].append({"task":entry["task"],field:number})
            if log:
                last=log[-1]
                if last.get("event") in ("config_switch_intent","config_installed"):
                    result["config_event"]=last["event"]
                elif last.get("task") in known and last.get("event") in (
                        "issue_intent","blob_intent","tree_intent","commit_intent","ref_intent","pr_intent"):
                    result["pending_write"]={"task":last["task"],"event":last["event"]}
        return result
    except (ValueError,TypeError,KeyError,AttributeError):return None
