"""Prepare explicitly reviewed public test-task drafts in the existing owner.

No model call, new execution grant, merge, or hardware action. Each public
write has a durable intent; uncertain writes are never automatically repeated.
"""
import base64
import hmac
import io
import json
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import zipfile

import antigravity_batch as batch
import antigravity_planning as planning
from ops.runner import native_runner as runner
from ops.work_pilot import prepare_handoff as capsule

DOMAIN=b"jotasks-native-public-preparation-v1\0"
REPO=SimpleNamespace(repository=runner.REPO)

def need(ok,reason):
    if not ok:raise ValueError(reason)

def mac(auth,key):
    return hmac.digest(key,DOMAIN+batch.wire(auth),"sha256").hex()

def reviewed(row,key,phase):
    state=planning.read_state(row,key,phase)
    e=state["evidence"]
    plan=planning.validate_plan(e["plan"])
    need(plan==e["plan"] and plan["status"]=="ready"
         and e["request_sha256"]==state["grant"]["request"]["request_sha256"]
         and e["execution_authorized"] is False and e["delivery_authorized"] is False
         and e["hardware_action"]=="NONE","NATIVE_PREP_REVIEW")
    return state,plan

def admit(db,cfg,job_id,plan_sha,*,key,session_check,origin_verified,at):
    """One explicit consent to publish the displayed plan, NOT to run code."""
    need(type(job_id) is int and job_id>0 and session_check() is True
         and origin_verified is True,"NATIVE_PREP_AUTH")
    batch.require_runtime()
    config=batch.read_config(cfg)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT * FROM jobs WHERE id=? AND kind=?",(job_id,planning.KIND)).fetchone()
        need(row is not None and row["status"]=="done" and row["attempts"]==1
             and session_check() is True,"NATIVE_PREP_STATE")
        state,plan=reviewed(row,key,"review")
        need(hmac.compare_digest(batch.digest(plan),plan_sha),"NATIVE_PREP_PLAN_CHANGED")
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",
                          (planning.KIND,batch.KIND,"native_project_development_v1")).fetchone(),"NATIVE_PLAN_BUSY")
        auth={"parent_id":job_id,"request_id":state["grant"]["request"]["request_id"],
              "plan_sha256":plan_sha,"evidence_sha256":batch.digest(state["evidence"]),
              "old_config_sha256":batch.digest(config),"base":runner.BASE,
              "action":"prepare-public-test-drafts-once","execution_authorized":False}
        state|={"phase":"prepare_ready","preparation_auth":auth,"preparation_mac":mac(auth,key),
                "preparation_log":[]}
        planning.change(c,row,state,"queued",at,"public_preparation_queued")
    return job_id

def verify_auth(row,key,phase):
    state,plan=reviewed(row,key,phase);a=state["preparation_auth"]
    need(a=={"parent_id":row["id"],"request_id":state["grant"]["request"]["request_id"],
             "plan_sha256":batch.digest(plan),"evidence_sha256":batch.digest(state["evidence"]),
             "old_config_sha256":a["old_config_sha256"],"base":runner.BASE,
             "action":"prepare-public-test-drafts-once","execution_authorized":False}
         and hmac.compare_digest(state["preparation_mac"],mac(a,key)),"NATIVE_PREP_GRANT")
    return state,plan

def source_request(raw,manifest,issue,allowed,marker,launcher,original):
    branch="pilot/work-task-issue-"+str(issue)
    return {"preparation":{"work_branch":branch,"request_id":batch.pilot.issue_request_id(issue),
             "expected_head_sha":manifest["head"],"allowed_test_file":allowed},
            "tree":manifest["tree"],"archive_sha256":runner.sha(raw),
            "task_sha256":runner.sha(marker),"launcher_sha256":runner.sha(launcher),
            "original":original.decode("utf-8")}

def template(config):
    """Reuse only bytes proven to be the immutable root-reviewed public base."""
    task=config["tasks"][0];raw=capsule.read_file(task["archive"],capsule.check.LIMIT)
    issue=task["issue"];marker="docs/work-pilot/issue-"+str(issue)+".md"
    allowed=next(iter(batch.provider.CONTEXT))
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        # Validate ZIP size/member bounds before reading anything.
        infos=z.infolist()
        need(0<len(infos)<=1500 and len({i.filename for i in infos})==len(infos)
             and sum(i.file_size for i in infos)<=runner.ARCHIVE_LIMIT,"NATIVE_PREP_TEMPLATE")
        m=json.loads(z.read("manifest.json"),object_pairs_hook=batch.pilot._unique_pairs)
        launcher=z.read("work_source_preflight.py")
        request=source_request(raw,m,issue,allowed,z.read("source/"+marker),
                               launcher,z.read("source/"+allowed))
        runner.validate_source_capsule(raw,request)
        need(launcher==capsule.read_file(capsule.check.__file__,capsule.check.LIMIT),
             "NATIVE_PREP_LAUNCHER_CHANGED")
        entries=[x for x in m["files"] if x["path"]!=marker]
        files={x["path"]:z.read("source/"+x["path"]) for x in entries}
    need(runner.source_tree(entries)==runner.BASE_TREE,"NATIVE_PREP_BASE_TREE")
    return entries,files,launcher

def marker_bytes(task):
    return ("# "+task["title"]+"\n\n"+task["objective"]+
            "\n\nScope: "+task["test_file"]+
            "\nRequired existing profile witnesses: "+", ".join(runner.profile.TASKS[task["test_file"]]["mutations"])+
            ".\nAdd only regression test methods. No hardware action.\n").encode("utf-8")

def archive_bytes(base,task,number,head):
    entries,files,launcher=base;path="docs/work-pilot/issue-"+str(number)+".md"
    marker=marker_bytes(task);need(path not in files and len(marker)<=4096,"NATIVE_PREP_MARKER")
    item={"path":path,"mode":"100644","size":len(marker),"sha256":runner.sha(marker),
          "blob":runner.git_hash("blob",marker)}
    entries=sorted([*entries,item],key=lambda x:x["path"]);tree=runner.source_tree(entries)
    m={"schema":"jotasks-work-source-capsule-v1","repository":runner.REPO,
       "head":head,"tree":tree,"files":entries}
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED) as z:
        def add(name,data,mode):
            info=zipfile.ZipInfo(name,date_time=(2026,1,1,0,0,0))
            info.create_system=3;info.external_attr=(stat.S_IFREG|mode)<<16
            info.compress_type=zipfile.ZIP_DEFLATED;z.writestr(info,data)
        for e in entries:add("source/"+e["path"],marker if e["path"]==path else files[e["path"]],int(e["mode"][-3:],8))
        add("manifest.json",batch.wire(m),0o644);add("work_source_preflight.py",launcher,0o644)
    raw=out.getvalue()
    runner.validate_source_capsule(raw,source_request(raw,m,number,task["test_file"],marker,launcher,files[task["test_file"]]))
    return raw,tree

def write_private(path,raw):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
    runner.sync_dir(path.parent)

def git_api(client,path,payload=None,*,absent=False):
    return client._api(REPO,path,payload,absent=absent)

def check_base(client):
    ref=git_api(client,"git/ref/heads/"+runner.TARGET)
    need(ref["object"]["sha"]==runner.BASE,"NATIVE_PREP_BASE_CHANGED")

def prepare_one(client,base,task,dependencies,folder,checkpoint):
    """Fixed public objects only. No raw goal, provider response or local path."""
    body=batch.pilot.ISSUE_MARKER+batch.wire({"base_sha":runner.BASE,"priority":task["priority"],
        "test_file":task["test_file"],"depends_on":dependencies}).decode()
    def write(path,payload,event):
        check_base(client)
        checkpoint(task["id"],event+"_intent",{})
        return git_api(client,path,payload)
    issue=write("issues",{"title":task["title"],"body":body,"labels":[batch.pilot.ISSUE_LABEL]},"issue")
    number=issue["number"];need(type(number) is int and 1<=number<=9999999,"NATIVE_PREP_ISSUE")
    checkpoint(task["id"],"issue_created",{"issue":number})
    issue=git_api(client,"issues/"+str(number))
    candidate=batch.pilot._issue_candidate(issue,runner.BASE)
    need(candidate is not None and issue["title"]==task["title"] and issue["body"]==body
         and candidate["issue"]==number,"NATIVE_PREP_ISSUE")
    branch="pilot/work-task-issue-"+str(number)
    need(git_api(client,"git/ref/heads/"+branch,absent=True) is None,"NATIVE_PREP_BRANCH_EXISTS")
    path="docs/work-pilot/issue-"+str(number)+".md";marker=marker_bytes(task)
    blob=runner.git_hash("blob",marker)
    _,tree=archive_bytes(base,task,number,runner.BASE) # prevalidate full resulting tree
    need(write("git/blobs",{"encoding":"base64","content":base64.b64encode(marker).decode()},"blob")["sha"]==blob,
         "NATIVE_PREP_BLOB")
    need(write("git/trees",{"base_tree":runner.BASE_TREE,"tree":[{"path":path,"mode":"100644","type":"blob","sha":blob}]},"tree")["sha"]==tree,
         "NATIVE_PREP_TREE")
    commit=write("git/commits",{"message":"Prepare scoped test task #"+str(number),
                  "tree":tree,"parents":[runner.BASE]},"commit")
    head=commit["sha"];need(type(head) is str and runner.HEX40.fullmatch(head) and head!=runner.BASE,"NATIVE_PREP_COMMIT")
    checkpoint(task["id"],"commit_created",{"issue":number,"head":head,"tree":tree})
    actual=git_api(client,"commits/"+head)
    need(actual["sha"]==head and actual["commit"]["tree"]["sha"]==tree
         and [p["sha"] for p in actual["parents"]]==[runner.BASE]
         and [(f["filename"],f["status"]) for f in actual["files"]]==[(path,"added")],"NATIVE_PREP_COMMIT")
    ref=write("git/refs",{"ref":"refs/heads/"+branch,"sha":head},"ref")
    need(ref["ref"]=="refs/heads/"+branch and ref["object"]["sha"]==head,"NATIVE_PREP_REF")
    checkpoint(task["id"],"ref_created",{"issue":number,"branch":branch,"head":head})
    need(git_api(client,"git/ref/heads/"+branch)["object"]["sha"]==head,"NATIVE_PREP_REF")
    pr=write("pulls",{"title":"Testauftrag #"+str(number)+": "+task["title"][:90],
                       "head":branch,"base":runner.TARGET,"draft":True,
                       "body":"Scoped test task #"+str(number)+". Preparation only. No execution or merge authority."},"pr")
    pr_number=pr["number"];need(type(pr_number) is int and 1<=pr_number<=9999999,"NATIVE_PREP_PR")
    checkpoint(task["id"],"pr_created",{"issue":number,"pr":pr_number,"head":head})
    pull=git_api(client,"pulls/"+str(pr_number))
    need(pull["number"]==pr_number and batch.pilot._official_draft(pull,runner.BASE)
         and pull["head"]["sha"]==head and pull["head"]["ref"]==branch,"NATIVE_PREP_PR")
    raw,actual_tree=archive_bytes(base,task,number,head)
    need(actual_tree==tree,"NATIVE_PREP_TREE")
    archive=folder/("issue-"+str(number)+".zip");write_private(archive,raw)
    checkpoint(task["id"],"archive_verified",{"issue":number,"pr":pr_number,"archive_sha256":runner.sha(raw),"head":head,"tree":tree})
    return {"issue":number,"pr":pr_number,"archive":str(archive)}

def prepare(db,cfg,row,state,plan,now,key,*,client=None,gh=batch.handoff.limited_gh):
    """Same worker, all writes outside SQLite transactions, durable CAS log."""
    cfg=Path(cfg);auth=state["preparation_auth"]
    config=batch.read_config(cfg)
    need(batch.digest(config)==auth["old_config_sha256"],"NATIVE_PREP_CONFIG_CHANGED")
    base=template(config)
    if client is None:
        import runner_owner
        client=runner_owner.gh_transport()
    repo=git_api(client,"")
    need(repo.get("id")==990000000006 and repo.get("full_name")==runner.REPO
         and repo.get("archived") is False and repo.get("permissions",{}).get("push") is True,"NATIVE_PREP_REPO")
    check_base(client)
    root=cfg/"native-prepared";root.mkdir(mode=0o700,exist_ok=True)
    batch.native.private_directory(root)
    folder=root/auth["request_id"];folder.mkdir(mode=0o700)
    runner.sync_dir(root);batch.native.private_directory(folder)
    current=[row]
    def checkpoint(task,event,details):
        # The intent is committed before the caller sends a write to GitHub.
        entry={"task":task,"event":event,**details}
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            verify_auth(current[0],key,"preparing")
            state["preparation_log"].append(entry)
            planning.change(c,current[0],state,"running",now(),"public_preparation")
            current[0]=c.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
    try:
        by_id={};tasks=[]
        for task in plan["tasks"]:
            spec=prepare_one(client,base,task,[by_id[d] for d in task["depends_on"]],folder,checkpoint)
            by_id[task["id"]]=spec["issue"];tasks.append(spec)
        proposed=config|{"tasks":tasks}
        write_private(folder/batch.CONFIG,batch.wire(proposed))
        prepared,_=batch.describe(folder,gh=gh)
        need(prepared["config_sha256"]==batch.digest(proposed)
             and prepared["base"]==runner.BASE
             and [t["record"]["issue_binding"]["issue"] for t in prepared["tasks"]]==list(by_id.values()),
             "NATIVE_PREP_FINAL_PLAN")
        for task,spec,checked in zip(plan["tasks"],tasks,prepared["tasks"]):
            observed=checked["record"]["issue_binding"]
            expected=next(e for e in state["preparation_log"] if
                          e["task"]==task["id"] and e["event"]=="archive_verified")
            need(checked["form"]["title"]==task["title"]
                 and observed["priority"]==task["priority"]
                 and observed.get("depends_on",[])==sorted(by_id[d] for d in task["depends_on"])
                 and checked["record"]["scope"]["paths"]==[task["test_file"]]
                 and checked["record"]["pr"]==spec["pr"]==expected["pr"]
                 and checked["record"]["parent"]==expected["head"]
                 and checked["tree"]==expected["tree"]
                 and checked["archive_sha256"]==expected["archive_sha256"]
                 and checked["task"]==marker_bytes(task).decode("utf-8"),
                 "NATIVE_PREP_FINAL_PLAN")
        need(batch.digest(batch.read_config(cfg))==auth["old_config_sha256"],"NATIVE_PREP_CONFIG_CHANGED")
        # Save old config; publish the fully verified new config atomically.
        write_private(folder/"previous-config.json",batch.wire(config))
        pending=folder/"install-config.pending";write_private(pending,batch.wire(proposed))
        checkpoint("all","config_switch_intent",{"config_sha256":batch.digest(proposed)})
        check_base(client)
        need(batch.digest(batch.read_config(cfg))==auth["old_config_sha256"],"NATIVE_PREP_CONFIG_CHANGED")
        os.replace(pending,cfg/batch.CONFIG);runner.sync_dir(cfg);runner.sync_dir(folder)
        need(batch.read_config(cfg)==proposed,"NATIVE_PREP_CONFIG_CHANGED")
        checkpoint("all","config_installed",{"config_sha256":batch.digest(proposed),"batch_sha256":batch.digest(prepared)})
        with db() as c:
            planning.change(c,current[0],state|{"phase":"prepared","prepared_tasks":tasks,
                "prepared_batch_sha256":batch.digest(prepared)},"done",now(),"native_drafts_ready")
    except Exception:
        # Persist only known facts. Never repeat an uncertain POST or delete
        # its remote objects. Preserve all prior evidence and the old config.
        with db() as c:
            planning.change(c,current[0],state|{"phase":"prepare_failed","reason":"NATIVE_PREP_UNCONFIRMED"},
                            "failed",now(),"NATIVE_PREP_UNCONFIRMED")
    return True
