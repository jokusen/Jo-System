"""Fixed UID1000 helper for the existing root runner's native pilot.

Reads the existing signed owner journal and reconstructs input; never runs
model or candidate code. Root receives only bounded public task data, not the
approval key, provider credentials or a user-selected command.
"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time

# The installed owner release is immutable and root-owned. -I excludes
# caller-controlled import paths.
CODE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(CODE))
import antigravity_batch as batch
import antigravity_native as native
import antigravity_provider as provider
import antigravity_task_review as review
import jocontrol_approval_http as approval
from ops.work_pilot import prepare_handoff as capsule

CFG=Path("/home/jo-operator/.config/jotasks-reference")
DB=Path("/home/jo-operator/.local/share/jotasks-reference/jobs.sqlite3")
STATE=Path("/home/jo-operator/.local/share/jotasks-antigravity-provider")
PIN="043f28fec0cb2dcf11e48e3789bef1c3588ed820a852bb0f02ddcd666132c9b9"
BINARY_SIZE=377484264


def need(ok,reason):
    if not ok:raise ValueError(reason)


def planning_journal(binding):
    import antigravity_planning as planning
    need(os.getuid()==os.geteuid()==1000,"HELPER_UID")
    key=approval.read_key(CFG)
    from contextlib import closing
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True,timeout=2)) as conn:
        conn.row_factory=sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        row=conn.execute("SELECT * FROM jobs WHERE id=?",(binding["parent_id"],)).fetchone()
        need(row is not None and row["status"]=="running" and row["attempts"]==1,"NATIVE_PLAN_GRANT")
        import antigravity_project as project
        if row["kind"]==project.KIND:
            state=project.load(row,key)
            request,expected=project.turn_request(row,state)
            need(binding==expected,"NATIVE_PLAN_REQUEST")
            generic=True
        else:
            need(row["kind"]==planning.KIND,"NATIVE_PLAN_GRANT")
            state=planning.read_state(row,key,"dispatching");grant=state["grant"];request=grant["request"]
            need(binding==planning.runner.plan_binding(row["id"],grant["approval_id"],
                 request["request_id"],request["request_sha256"]),"NATIVE_PLAN_REQUEST")
            generic=False
    if generic and request.get("provider") in ("codex","copilot","mistral"):
        return None,request
    config=batch.read_provider_config(CFG,project=True) if generic else batch.read_config(CFG)
    need(config["binary_sha256"]==PIN and Path(config["state"])==STATE,"NATIVE_CONFIG_PIN")
    return config,request


def journal(binding):
    need(os.getuid()==os.geteuid()==1000,"HELPER_UID")
    key=approval.read_key(CFG)
    from contextlib import closing
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True,timeout=2)) as conn:
        conn.row_factory=sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        row=conn.execute("SELECT * FROM jobs WHERE id=? AND kind=?",
                         (binding["parent_id"],batch.KIND)).fetchone()
        need(row is not None and row["status"]=="running" and row["attempts"]==1,
             "NATIVE_PARENT_NOT_RUNNING")
        state=json.loads(row["result"])
        need(state["phase"]=="dispatching" and state["index"]==binding["index"],
             "NATIVE_PARENT_PHASE")
        # The existing validator accepts only queued checkpoint phases;
        # use its exact signature/plan checks on this read-only projection.
        batch.read_state(dict(row)|{"result":batch.wire(state|{"phase":"ready"}).decode()},key)
        grant=state["grant"]
        batch.require_permission(conn,grant)
        need(grant["approval_id"]==binding["approval_id"] and
             grant["prepared"][state["index"]]["request_id"]==binding["request_id"],
             "NATIVE_PARENT_BINDING")
        batch.child_row(conn,state)
        for i in range(state["index"]):batch.child_row(conn,state,index=i,done=True)
        prior=None
        if state["index"]>0:
            previous=state["index"]-1
            prior={"schema":binding["schema"],"parent_id":binding["parent_id"],"index":previous,
                   "approval_id":binding["approval_id"],
                   "request_id":grant["prepared"][previous]["request_id"],
                   "request_sha256":state["receipts"][previous]["request_sha256"]}
    config=batch.read_config(CFG)
    need(batch.digest(config)==grant["plan"]["config_sha256"]
         and config["binary_sha256"]==PIN and Path(config["state"])==STATE,
         "NATIVE_CONFIG_PIN")
    task=grant["plan"]["tasks"][state["index"]]
    p=grant["prepared"][state["index"]]
    spec=next(x for x in config["tasks"] if x["issue"]==task["record"]["issue_binding"]["issue"])
    return config,task,p,Path(spec["archive"]),prior


def prepare(binding):
    config,task,p,archive,prior=journal(binding)
    request=provider.prepare(DB,p["request_id"],archive)
    need(request["request_sha256"]==binding["request_sha256"]
         and request["preparation"]==p and all(request[k]==task[k] for k in
            ("tree","archive_sha256","task_sha256","launcher_sha256","baseline_tests")),
         "NATIVE_SOURCE_PIN")
    # The fresh official work commit must be a direct child of the reviewed
    # base. This read runs as UID1000 and is not caller-controlled transport.
    commit=capsule.handoff._read(capsule.handoff.limited_gh,"/commits/"+p["expected_head_sha"])
    need(commit["sha"]==p["expected_head_sha"] and commit["commit"]["tree"]["sha"]==request["tree"]
         and [x["sha"] for x in commit["parents"]]==[p["base_sha"]],"NATIVE_SOURCE_PIN")
    raw=capsule.read_file(archive,capsule.check.LIMIT)
    need(provider.digest(raw)==request["archive_sha256"],"NATIVE_ARCHIVE_CHANGED")
    return request,raw,prior


def review_candidate(request,raw,reply):
    """Review data as UID1000; return only fixed reason codes on rejection."""
    from ops.runner import native_systemd as profile
    try:
        candidate=provider.candidate(request,returncode=0,stdout=reply,stderr=b"")
        methods=review.review_methods(request,candidate)
        import io,zipfile
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            target=review.PROFILES[candidate["path"]][0]
            mutations=review.mutations(candidate["path"],z.read("source/"+target).decode("utf-8"))
        return {"candidate":candidate,"methods":methods,"mutations":dict(mutations)}
    except json.JSONDecodeError:
        return {"error":"NATIVE_CANDIDATE_JSON_INVALID"}
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,StopIteration) as exc:
        # Never return the exception itself or any model-derived detail.
        return {"error":profile.fixed_error(exc,profile.CANDIDATE_ERRORS,
                                           "NATIVE_CANDIDATE_REJECTED")}


def main():
    need(len(sys.argv)==2 and sys.argv[1] in ("prepare","check","binary","candidate","relay","relay-codex","relay-copilot","relay-mistral"),
         "HELPER_OPERATION")
    op=sys.argv[1]
    if op in ("relay","relay-codex","relay-copilot","relay-mistral"):
        # Root provides a fixed, already staged short socket directory.
        # This process is trusted transport only and has no model code.
        need(os.getuid()==os.geteuid()==1000,"HELPER_UID")
        directory=Path(sys.stdin.readline(256).strip())
        need(directory.parent.parent==Path("/run/jotasks-runner") and
             directory.name=="egress" and directory.parent.name.startswith("native-")
             and len(directory.parent.name)==39,"RELAY_STAGE")
        from ops.runner import native_systemd as profile
        hosts={"relay-codex":profile.CODEX_HOSTS,"relay-copilot":profile.COPILOT_HOSTS,"relay-mistral":profile.MISTRAL_HOSTS,"relay":native.HOSTS}[op]
        with native.relay(native.private_directory(directory),hosts=hosts):
            print("RELAY_READY",flush=True)
            while sys.stdin.read(1):pass
        return
    line=sys.stdin.buffer.readline(4097)
    need(0<len(line)<=4096,"HELPER_BINDING_SIZE")
    binding=json.loads(line)
    from ops.runner import native_runner as runner
    runner.validate(binding)
    if binding["schema"]==runner.profile.PLAN_SCHEMA:
        config,request=planning_journal(binding)
        if op=="check":print('{"active":true}',flush=True)
        elif op=="prepare":print(json.dumps({"request":request},separators=(",",":")),flush=True)
        elif op=="binary":
            need(config is not None,"NATIVE_PROJECT_PROVIDER")
            path=native.verify_binary(config["binary"],PIN)
            need(path.stat().st_size==BINARY_SIZE,"BINARY_SIZE")
            with path.open("rb") as f:shutil.copyfileobj(f,sys.stdout.buffer,1024*1024)
        else:raise ValueError("NATIVE_PLAN_REQUEST")
        return
    if op=="check":
        journal(binding)
        print('{"active":true}',flush=True)
    elif op=="binary":
        config,_,_,_,_=journal(binding)
        path=native.verify_binary(config["binary"],PIN)
        need(path.stat().st_size==BINARY_SIZE,"BINARY_SIZE")
        with path.open("rb") as f:shutil.copyfileobj(f,sys.stdout.buffer,1024*1024)
    elif op=="prepare":
        request,raw,prior=prepare(binding)
        print(json.dumps({"request":request,"archive":base64.b64encode(raw).decode("ascii"),"predecessor":prior},
                         separators=(",",":")),flush=True)
    else:
        request,raw,prior=prepare(binding)
        reply=sys.stdin.buffer.read(65537)
        need(0<len(reply)<=65536,"NATIVE_REPLY_SIZE")
        result=review_candidate(request,raw,reply)
        print(json.dumps(result,separators=(",",":")),flush=True)

if __name__=="__main__":main()
