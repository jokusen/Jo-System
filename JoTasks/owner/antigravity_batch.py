"""One explicitly approved development batch in the existing JoTasks owner.

No new queue, process, credentials or scheduler. The parent job is the sole
execution record; existing scoped handoff rows are inert reservations.
Only the existing authenticated local owner may admit the complete batch.
"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import zipfile

import antigravity_native as native
import antigravity_provider as provider
import jocontrol_handoff as handoff
import jocontrol_owner_approval as scope_approval
import jocontrol_work_pilot as pilot
import project_resource_gate
import project_development as permissions
import software_change_issuer_b1b as issuer
from ops.work_pilot import prepare_handoff as capsule
from ops.runner.native_systemd import MAX_BATCH_TASKS

KIND = "native_development_batch_v1"
CONFIG = "antigravity-batch.json"
PREFIX = "native-batch:"
FIELD = "native_batch_id"
DOMAIN = b"jotasks-native-batch-execution-v1\0"
_PREVIEWS = {}
_LOCK = threading.RLock()


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def wire(value):
    return capsule.json_bytes(value)


def digest(value):
    return hashlib.sha256(wire(value)).hexdigest()


def require_runtime():
    """Do not admit a live batch without its matching immutable root release.

    Scratch/source-level regressions do not change the deployment boundary.
    Live execution has no nested bwrap or arbitrary-process fallback.
    """
    if Path(__file__).resolve().is_relative_to(Path("/opt/jotasks-managed")):
        import runner_owner
        runner_owner.native_runtime_ready(owner_source=Path(__file__).resolve().parent)


def read_provider_config(cfg, *, project=False):
    path = Path(cfg)/CONFIG
    fd = os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
             and not info.st_mode & 0o077 and info.st_size <= 8192,
             "NATIVE_CONFIG_NOT_PRIVATE")
        c = json.loads(stream.read(8193), object_pairs_hook=pilot._unique_pairs)
    need(type(c) is dict and set(c) == {"binary","binary_sha256","state","tasks"},
         "NATIVE_CONFIG_SCHEMA")
    if project:
        # Only the generic public-project flow uses a separately preserved
        # exact release. Legacy configuration/grant digests are unchanged.
        from ops.runner.native_runner import PIN
        need(c["binary_sha256"]==PIN,"NATIVE_CONFIG_PIN")
        releases=Path(cfg)/"provider-releases"
        release=releases/PIN
        if release.exists() or release.is_symlink():
            native.private_directory(releases)
            native.private_directory(release)
            candidate=release/"agy"
            info=candidate.lstat()
            need(stat.S_IMODE(info.st_mode)==0o500,"NATIVE_PROJECT_RELEASE_MODE")
            c=c|{"binary":str(candidate)}
    native.verify_binary(c["binary"], c["binary_sha256"])
    native.private_directory(c["state"])
    return c


def read_config(cfg):
    c=read_provider_config(cfg)
    need(type(c["tasks"]) is list and 1 <= len(c["tasks"]) <= MAX_BATCH_TASKS, "NATIVE_BATCH_TASK_COUNT")
    for t in c["tasks"]:
        need(type(t) is dict and set(t) == {"issue","pr","archive"}
             and all(type(t[k]) is int and 1 <= t[k] <= 9999999 for k in ("issue","pr"))
             and type(t["archive"]) is str, "NATIVE_TASK_CONFIG")
        p = Path(t["archive"])
        info = p.lstat()
        need(p.is_absolute() and p.resolve() == p and stat.S_ISREG(info.st_mode)
             and info.st_uid == os.getuid() and not info.st_mode & 0o077,
             "NATIVE_ARCHIVE_NOT_PRIVATE")
    need(len({t["issue"] for t in c["tasks"]}) == len(c["tasks"])
         and len({t["pr"] for t in c["tasks"]}) == len(c["tasks"]), "NATIVE_DUPLICATE_TASK")
    return c


def read_base(gh):
    b = handoff._read(gh, "/branches/"+pilot.TARGET)
    need(b.get("name") == pilot.TARGET and handoff.SHA.fullmatch(b["commit"]["sha"]),
         "NATIVE_BASE_UNVERIFIED")
    return b["commit"]["sha"]


def ordered_tasks(tasks,pulls):
    """Select ready tasks by existing priority/issue ordering.

    Dependencies are completion order, not a source of authority. Every
    prerequisite must be in the same explicitly confirmed plan. No implicit
    inclusion, new GitHub writes, or inference from natural language.
    """
    need(type(tasks) is list and type(pulls) is list
         and 1<=len(tasks)==len(pulls)<=MAX_BATCH_TASKS,"NATIVE_BATCH_TASK_COUNT")
    pending={}
    for task,pull in zip(tasks,pulls):
        info=task["record"]["issue_binding"];number=info["issue"]
        need(number not in pending,"NATIVE_DUPLICATE_TASK")
        pending[number]=(task,pull)
    members=set(pending)
    for task,_ in pending.values():
        deps=task["record"]["issue_binding"].get("depends_on",[])
        need(set(deps)<=members,"NATIVE_DEPENDENCY_NOT_IN_PLAN")
    done=set();order=[];ordered_pulls=[]
    while pending:
        ready=[n for n,(t,_) in pending.items()
               if set(t["record"]["issue_binding"].get("depends_on",[]))<=done]
        need(bool(ready),"NATIVE_DEPENDENCY_CYCLE")
        number=min(ready,key=lambda n:(-pending[n][0]["record"]["issue_binding"]["priority"],n))
        task,pull=pending.pop(number);order.append(task);ordered_pulls.append(pull);done.add(number)
    return order,ordered_pulls


def describe(cfg, *, gh=handoff.limited_gh):
    """Fresh public source/PR pins, no owner changes or execution."""
    c = read_config(cfg)
    base = read_base(gh)
    from ops.runner import native_runner
    need(base==native_runner.BASE,"NATIVE_BASE_REVIEW_REQUIRED")
    tasks, pulls = [], []
    for t in c["tasks"]:
        issue = handoff._read(gh, "/issues/"+str(t["issue"]))
        pull = handoff._read(gh, "/pulls/"+str(t["pr"]))
        candidate = pilot._issue_candidate(issue, base)
        need(candidate is not None, "NATIVE_ISSUE_UNVERIFIED")
        fields = {"issue":str(t["issue"]),"pr":str(t["pr"]),
                  "selection_sha256":candidate["selection_sha256"],"scope_ack":"on"}
        form, record = pilot.describe_registration(fields, issue, pull,
            current_base=base, checked_base=base)
        allowed = record["scope"]["paths"][0]
        branch = record["issue_binding"]["work_branch"]
        need(allowed in provider.CONTEXT and re.fullmatch(
             "pilot/work-task-issue-"+str(t["issue"])+r"(?:-[0-9]{8})?", branch),
             "NATIVE_TASK_SCOPE")
        commit = handoff._read(gh, "/commits/"+record["parent"])
        tree = commit["commit"]["tree"]["sha"]
        need(commit["sha"] == record["parent"] and handoff.SHA.fullmatch(tree),
             "NATIVE_SOURCE_UNVERIFIED")
        raw = capsule.read_file(t["archive"], capsule.check.LIMIT)
        with tempfile.TemporaryDirectory(prefix="native-batch-preview-") as directory:
            archive = Path(directory)/"source.zip"
            archive.write_bytes(raw)
            info = capsule.source_details(archive, {"preparation":{
                "expected_head_sha":record["parent"],"allowed_test_file":allowed},"tree":tree})
            with zipfile.ZipFile(archive) as z:
                marker = z.read("source/docs/work-pilot/issue-"+str(t["issue"])+".md")
                original = z.read("source/"+allowed).decode("utf-8")
        need(0 < len(marker) <= 4096, "NATIVE_TASK_MARKER")
        # Reject a changed root-reviewed base or unexpected source before
        # presenting an execution confirmation to the operator.
        native_runner.validate_source_capsule(raw,{"preparation":{
            "work_branch":branch,"request_id":form["request_id"],
            "expected_head_sha":record["parent"],"allowed_test_file":allowed},
            "tree":tree,"archive_sha256":info["archive_sha256"],
            "task_sha256":provider.digest(marker),"launcher_sha256":info["launcher_sha256"],
            "original":original})
        tasks.append({"form":form,"record":record,"tree":tree,
            "archive_sha256":info["archive_sha256"],"launcher_sha256":info["launcher_sha256"],
            "baseline_tests":info["expected_tests"],"task_sha256":provider.digest(marker),
            "task":marker.decode("utf-8")})
        pulls.append(pull)
    tasks,pulls=ordered_tasks(tasks,pulls)
    need(read_base(gh) == base, "NATIVE_BASE_CHANGED")
    return {"schema":"native-development-batch-v1","base":base,
            "config_sha256":digest(c),"model":provider.MODEL,
            "cost_policy":"NATIVE_SUBSCRIPTION_NO_EXTRA_CREDITS",
            "tasks":tasks}, pulls


def confirmation(plan):
    return "AUSFUEHREN "+digest(plan)[:12]+"; "+"; ".join(
        "FREIGABE #%d %s" % (t["record"]["pr"],t["record"]["scope"]["proposal_sha256"][:12])
        for t in plan["tasks"])


def preview(cfg, session_token, *, gh=handoff.limited_gh,expected_digest=None):
    plan, _ = describe(cfg, gh=gh)
    if expected_digest is not None:
        need(type(expected_digest) is str and hmac.compare_digest(expected_digest,digest(plan)),
             "NATIVE_PREPARED_BATCH_CHANGED")
    session = object()
    previews = [issuer.prepare_approval_preview(scope_approval._proposal(t["record"]["scope"]),
                    expected_base_sha=t["record"]["parent"],trusted_session=session)
                for t in plan["tasks"]]
    with _LOCK:
        stamp = time.monotonic()
        for token, value in list(_PREVIEWS.items()):
            if value[0] <= stamp:
                del _PREVIEWS[token]
        need(session_token in _PREVIEWS or len(_PREVIEWS) < 32, "NATIVE_PREVIEW_LIMIT")
        _PREVIEWS[session_token] = (stamp+120,plan,session,previews)
    return plan, confirmation(plan)


def mac(grant, key):
    return hmac.digest(key, DOMAIN+wire(grant), "sha256").hex()


def permission_policy(plan):
    """First durable permission: exactly the currently supported native plan.

    Do not silently widen this digest when the root runner supports more work.
    No preexisting offline-test permission can authorize native development.
    """
    return digest({"profile":"native-test-development-permission-v1","plan":plan})


def permission_status(db, plan=None):
    with db() as conn:
        generation,active,policy = permissions.project_state(conn,permissions.NATIVE_PERMISSION_PROJECT)
    return {"generation":generation,"active":active==1,
            "matches":active==1 and plan is not None and policy==permission_policy(plan)}


def permission_status_readonly(db_path):
    """Optional dashboard data. Missing DB/schema is unknown, not inactive.

    Use the same read-only connection as JoControl's existing task view.
    Never create a database, migrate it or take the owner write path on GET.
    """
    from contextlib import closing
    from jocontrol_tasks import open_read_only
    try:
        with closing(open_read_only(db_path)) as conn:
            conn.execute("PRAGMA query_only=ON")
            generation,active,policy = permissions.project_state(conn,permissions.NATIVE_PERMISSION_PROJECT)
        need(type(generation) is int and generation>=0 and active in (0,1)
             and type(policy) is str,"NATIVE_PERMISSION_STATUS_INVALID")
        return {"generation":generation,"active":active==1,"matches":False}
    except (OSError,sqlite3.Error,ValueError,TypeError):
        return None


def require_permission(conn, grant):
    # Old explicit one-shot grants retain their original semantics. Standing
    # permissions never widen or replace their once-only execution records.
    if "permission" not in grant:
        return True
    binding=grant["permission"]
    need(type(binding) is dict and set(binding)=={"generation","policy"}
         and type(binding["generation"]) is int and binding["generation"]>0
         and binding["policy"]==permission_policy(grant["plan"]),"NATIVE_PERMISSION_BINDING")
    actual=permissions.project_state(conn,permissions.NATIVE_PERMISSION_PROJECT)
    need(actual==(binding["generation"],1,binding["policy"]),"NATIVE_PERMISSION_REVOKED")
    return True


def change_permission(db,cfg,session_token,*,operation,generation,session_check,
                      origin_verified,at,password=None,password_verifier=None,
                      recent_login_check=None,supplied_digest="",supplied_confirmation="",
                      gh=handoff.limited_gh):
    """Explicit activation or revocation; no task admission/model call here."""
    need(operation in ("activate","revoke") and type(generation) is int and generation>=0
         and session_check() is True and origin_verified is True,"NATIVE_PERMISSION_REQUEST")
    name=permissions.NATIVE_PERMISSION_PROJECT
    if operation=="activate":
        require_runtime()
        with _LOCK:
            saved=_PREVIEWS.pop(session_token,None)
        need(saved is not None and saved[0]>time.monotonic(),"NATIVE_PREVIEW_REQUIRED")
        plan=saved[1]
        fresh,_=describe(cfg,gh=gh)
        need(fresh==plan and hmac.compare_digest(supplied_digest,digest(plan))
             and hmac.compare_digest(supplied_confirmation,confirmation(plan)),
             "NATIVE_CONFIRMATION_MISMATCH")
        if password is None:
            need(callable(recent_login_check) and recent_login_check() is True,
                 "NATIVE_PERMISSION_REAUTH_REQUIRED")
        else:
            issuer._check_password(password,password_verifier)
        policy=permission_policy(plan)
    else:
        need(password is None and not supplied_digest and not supplied_confirmation,
             "NATIVE_PERMISSION_REVOKE_FIELDS")
    with permissions.transaction(db) as conn:
        need(session_check() is True,"NATIVE_SESSION_EXPIRED")
        current,active,old_policy=permissions.project_state(conn,name)
        need(current==generation,"NATIVE_PERMISSION_GENERATION")
        if operation=="activate":
            need(not active,"NATIVE_PERMISSION_ALREADY_ACTIVE")
            for t in plan["tasks"]:
                need(handoff.load(conn,t["form"]["request_id"]) is None,"NATIVE_TASK_ALREADY_REGISTERED")
            conn.execute("""INSERT INTO project_development_permissions VALUES(?,?,1,?,0)
              ON CONFLICT(project) DO UPDATE SET generation=excluded.generation,
                active=1,policy=excluded.policy,revoke_pending=0""",(name,current+1,policy))
            permissions.audit(conn,lambda:at,name,current+1,policy,"activate","native_plan_approved")
        else:
            need(active==1,"NATIVE_PERMISSION_NOT_ACTIVE")
            permissions.lock_project(conn,name,current+1,old_policy)
            permissions.audit(conn,lambda:at,name,current+1,old_policy,"revoke","native_plan_revoked")
    return current+1


def admit(db, cfg, session_token, *, supplied_digest, supplied_confirmation,
          password, password_verifier, session_check, origin_verified, key, at,
          gh=handoff.limited_gh, recent_login_check=None, permission_generation=None):
    """One real authentication for all inert, individually scoped rows.

    The execution consent is a distinct, exact, once-only parent grant.
    A reservation does not declare its predecessors completed.
    """
    require_runtime()
    with _LOCK:
        saved = _PREVIEWS.pop(session_token,None)
    need(saved is not None and saved[0] > time.monotonic(), "NATIVE_PREVIEW_REQUIRED")
    _, plan, session, previews = saved
    fresh, pulls = describe(cfg, gh=gh)
    need(fresh == plan and hmac.compare_digest(supplied_digest,digest(plan))
         and hmac.compare_digest(supplied_confirmation,confirmation(plan))
         and session_check() is True and origin_verified is True, "NATIVE_CONFIRMATION_MISMATCH")
    stamp = int(time.time())
    items = [{"proposal":scope_approval._proposal(t["record"]["scope"]),
              "expected_base_sha":t["record"]["parent"],"confirmation":p["confirmation"],
              "trusted_preview_state":p["trusted_preview_state"]}
             for t,p in zip(plan["tasks"],previews)]
    def scoped_receipts(standing=None):
        return [r["private_receipt"] for r in issuer.issue_batch_receipts(items,
            trusted_now=stamp, trusted_operator_id=issuer.OPERATOR_ID, trusted_key=key,
            session_authenticated=session_check(), csrf_origin_verified=origin_verified,
            password=password, password_verifier=password_verifier, trusted_session=session,
            recent_login_check=recent_login_check,standing_permission_check=standing)]
    binding=None
    if permission_generation is None:
        receipts=scoped_receipts()
    else:
        need(type(permission_generation) is int and permission_generation>0 and password is None,
             "NATIVE_PERMISSION_REQUEST")
        binding={"generation":permission_generation,"policy":permission_policy(plan)}
    need(session_check() is True, "NATIVE_SESSION_EXPIRED")
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        need(session_check() is True,"NATIVE_SESSION_EXPIRED")
        if binding is not None:
            receipts=scoped_receipts(lambda:require_permission(conn,{"plan":plan,"permission":binding}))
        need(conn.execute("SELECT count(*) FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",
                          (KIND,"native_development_plan_v1","native_project_development_v1")).fetchone()[0] == 0, "NATIVE_BATCH_ALREADY_ACTIVE")
        for t in plan["tasks"]:
            need(handoff.load(conn,t["form"]["request_id"]) is None, "NATIVE_TASK_ALREADY_REGISTERED")
        parent = conn.execute("""INSERT INTO jobs(kind,title,priority,status,origin,source_ref,created)
                    VALUES(?, 'Gemini: geordnete Testauftraege', ?, 'queued','jocontrol',?,?)""",
                (KIND,plan["tasks"][0]["record"]["issue_binding"]["priority"],PREFIX+digest(plan),at)).lastrowid
        prepared = []
        for t,pull,receipt in zip(plan["tasks"],pulls,receipts):
            request_id = pilot.reserve_in_transaction(conn,t["form"],t["record"],pull,at)
            scope_approval.consume_in_transaction(conn,request_id=request_id,private_receipt=receipt,
                trusted_key=key,trusted_now=int(time.time()),trusted_operator_id=issuer.OPERATOR_ID,
                current_pull=pull)
            p = pilot.prepare_in_transaction(conn,request_id=request_id,current_pull=pull)
            row = handoff.load(conn,request_id)
            updated = conn.execute("UPDATE jobs SET result=? WHERE id=? AND status='paused' AND result=?",
                (wire(row["record"]|{FIELD:parent,"monitor":False}).decode(),row["id"],row["result"]))
            need(updated.rowcount == 1, "NATIVE_OWNER_CAS")
            prepared.append(p)
        grant = {"plan":plan,"parent_id":parent,"prepared":prepared,"approval_id":secrets.token_hex(16),
                 "action":batch_action(len(prepared))}
        if binding is not None:
            grant["permission"]=binding
            permissions.audit(conn,lambda:at,permissions.NATIVE_PERMISSION_PROJECT,
                binding["generation"],binding["policy"],"admit","native_plan_reserved",parent)
        result = {"grant":grant,"mac":mac(grant,key),"index":0,"phase":"ready","receipts":[]}
        need(conn.execute("UPDATE jobs SET result=? WHERE id=? AND status='queued'",
                          (wire(result).decode(),parent)).rowcount == 1,"NATIVE_OWNER_CAS")
    return parent


def batch_action(count):
    need(type(count) is int and 1<=count<=MAX_BATCH_TASKS,"NATIVE_BATCH_TASK_COUNT")
    # Keep already signed two-task grants compatible without re-signing.
    return ("execute-two-exact-native-test-tasks-once" if count==2
            else "execute-exact-native-test-tasks-once")


def read_state(row, key):
    state = json.loads(row["result"],object_pairs_hook=pilot._unique_pairs)
    grant = state["grant"]
    need(grant["parent_id"] == row["id"] and row["source_ref"] == PREFIX+digest(grant["plan"])
         and grant["action"] == batch_action(len(grant["prepared"]))
         and hmac.compare_digest(state["mac"],mac(grant,key))
         and grant["plan"]["model"] == provider.MODEL
         and grant["plan"]["cost_policy"] == "NATIVE_SUBSCRIPTION_NO_EXTRA_CREDITS"
         and 1 <= len(grant["plan"]["tasks"]) == len(grant["prepared"]) <= MAX_BATCH_TASKS
         and type(state["index"]) is int and 0 <= state["index"] < len(grant["prepared"])
         and type(state.get("receipts")) is list and len(state["receipts"]) == state["index"]
         and state.get("phase") in ("ready","await_ci")
         and ("current" in state) == (state["phase"] == "await_ci"),
         "NATIVE_GRANT_UNVERIFIED")
    return state


def child_row(conn, state, *, index=None, done=False):
    g = state["grant"]
    i = state["index"] if index is None else index
    p = g["prepared"][i]
    row = handoff.load(conn,p["request_id"])
    need(row is not None and row["id"] == p["job_id"]
         and row["record"].get(FIELD) == g["parent_id"]
         and all(row["record"].get(k) == v for k,v in (g["plan"]["tasks"][i]["record"]|{"monitor":False}).items())
         and row["record"].get(pilot.FIELD) == p
         and pilot._scope_audit_matches(row["record"],p["request_id"])
         and row["status"] == ("done" if done else "paused"),"NATIVE_CHILD_CHANGED")
    if done:
        r = state["receipts"][i]
        need(row["record"].get("proof") == r["proof"] and r["proof"]["ci"] == "passed"
             and row["record"].get("native_receipt") == r,"NATIVE_PREDECESSOR_NOT_VERIFIED")
    else:
        need(pilot.export_preparation(row,p["request_id"]) == p,"NATIVE_CHILD_NOT_PREPARED")
    return row


def change_parent(conn,row,state,*,status,at,due=0,outcome=""):
    cur = conn.execute("""UPDATE jobs SET result=?,status=?,due=?,last_outcome=?,
        attempts=CASE WHEN ?='running' THEN 1 ELSE attempts END,
        started=CASE WHEN ?='running' THEN COALESCE(started,?) ELSE started END,
        finished=CASE WHEN ? IN ('done','failed') THEN ? ELSE NULL END
        WHERE id=? AND kind=? AND status=? AND result=?""",
        (wire(state).decode(),status,due,outcome,status,status,at,status,at,
         row["id"],KIND,row["status"],row["result"]))
    need(cur.rowcount == 1,"NATIVE_OWNER_CAS")


def test_run(argv, expected):
    """Only the fixed reviewed no-network launcher may produce this proof."""
    r = subprocess.run(argv,stdin=subprocess.DEVNULL,capture_output=True,timeout=300,
                       env={"PATH":"/usr/bin:/bin","LC_ALL":"C.UTF-8"},check=False)
    need(r.returncode == 0 and len(r.stdout) <= 256*1024 and len(r.stderr) <= 256*1024,
         "NATIVE_FUNCTIONAL_FAILED")
    lines = r.stdout.decode("utf-8").splitlines()
    # Ignore fixture-level output but require the final independently counted
    # successful driver result immediately before the launcher pass marker.
    positions = [i for i,l in enumerate(lines) if l ==
                 "BASELINE_PREFLIGHT_PASS_NO_CLAIM_NO_DISPATCH"
                 or l.startswith("PROJECT_CANDIDATE_PREFLIGHT_PASS_NO_CLAIM_NO_DISPATCH ")]
    need(positions and positions[-1] == len(lines)-1,"NATIVE_FUNCTIONAL_UNCONFIRMED")
    proof = json.loads(lines[positions[-1]-1])
    need(proof == {"tests":expected,"failures":0,"errors":0,"skipped":0,"successful":True},
         "NATIVE_FUNCTIONAL_COUNT")
    need("ISOLATION_PASS" in lines,"NATIVE_ISOLATION_UNCONFIRMED")
    return {"tests":expected,"stdout_sha256":provider.digest(r.stdout),
            "stderr_sha256":provider.digest(r.stderr)}


def baseline_argv(request,archive):
    p = request["preparation"]
    launcher = Path(capsule.check.__file__).resolve()
    need(provider.digest(capsule.read_file(launcher,capsule.check.LIMIT)) ==
         request["launcher_sha256"],"NATIVE_LAUNCHER_CHANGED")
    return ["/usr/bin/python3","-ISB",str(launcher),str(archive),
        "--sha256",request["archive_sha256"],"--head",p["expected_head_sha"],
        "--tree",request["tree"],"--test-file",p["allowed_test_file"],
        "--expected-tests",str(request["baseline_tests"])]


def delivery_client(request):
    """Reuse the reviewed binary pin even in the mapped owner namespace.

    Read-only repository/branch checks before any paid or subscription turn.
    A push permission flag is not a guarantee of later branch write success.
    """
    import runner_owner
    p=request["preparation"]
    need(p["repository"]==handoff.REPO and p["allowed_test_file"] in provider.CONTEXT,
         "NATIVE_DELIVERY_SCOPE")
    client=runner_owner.gh_transport()
    repo=SimpleNamespace(repository=handoff.REPO)
    info=client._api(repo,"")
    need(info.get("full_name")==handoff.REPO and info.get("archived") is False
         and info.get("permissions",{}).get("push") is True,"NATIVE_GITHUB_WRITE_UNAVAILABLE")
    ref=client._api(repo,"git/ref/heads/"+p["work_branch"])
    need(ref["object"]["sha"]==p["expected_head_sha"],"NATIVE_REF_CHANGED")
    return client


RESULT_DOMAIN=b"jotasks-native-reviewed-result-v1\0"
RESULT_LIMIT=2*1024*1024


def checkpoint_directory(db_path):
    parent=native.private_directory(Path(db_path).parent)
    folder=parent/"native-reviewed-results"
    folder.mkdir(mode=0o700,exist_ok=True)
    native.private_directory(folder)
    need(os.access(folder,os.W_OK|os.X_OK),"NATIVE_RESULT_DIRECTORY_NOT_WRITABLE")
    # Persist the new directory entry before a model turn, too.
    fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)
    return folder


def checkpoint_path(db_path,request_id):
    need(type(request_id) is str and re.fullmatch("[a-f0-9]{32}",request_id),
         "NATIVE_RESULT_REQUEST_ID")
    return checkpoint_directory(db_path)/(request_id+".json")


def save_reviewed_result(db_path,cfg,request,binding,candidate,receipt,config_sha256):
    """Durably preserve validated candidate and proofs before any Git write.

    Private, bounded and exclusive. A partial write or an existing file is
    never usable as authorization; no retry or delivery is triggered by it.
    The existing approval key authenticates the exact request and evidence,
    not a new execution grant. No raw model output or credentials are stored.
    """
    import jocontrol_approval_http
    p=request["preparation"]
    need(binding["request_id"]==p["request_id"] and
         binding["request_sha256"]==request["request_sha256"] and
         candidate["source_sha256"]==provider.digest(candidate["content"].encode()) and
         receipt["source_sha256"]==candidate["source_sha256"] and
         receipt["request_sha256"]==request["request_sha256"],
         "NATIVE_RESULT_BINDING")
    value={"schema":"jotasks-native-reviewed-result-v1","binding":binding,
           "preparation":p,"config_sha256":config_sha256,
           "archive_sha256":request["archive_sha256"],"candidate":candidate,
           "receipt":receipt,"delivery_authorized":False,"hardware_action":"NONE"}
    key=jocontrol_approval_http.read_key(cfg)
    raw=wire({"value":value,"mac":hmac.digest(key,RESULT_DOMAIN+wire(value),"sha256").hex()})
    need(len(raw)<=RESULT_LIMIT,"NATIVE_RESULT_CHECKPOINT_SIZE")
    target=checkpoint_path(db_path,p["request_id"])
    # Atomic publication of an fsync'ed file, no overwrite even on collision.
    dirfd=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    temp=".pending-"+secrets.token_hex(16)
    created=False
    try:
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dirfd)
        created=True
        with os.fdopen(fd,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.link(temp,target.name,src_dir_fd=dirfd,dst_dir_fd=dirfd,follow_symlinks=False)
        os.unlink(temp,dir_fd=dirfd);created=False
        os.fsync(dirfd)
    finally:
        if created:os.unlink(temp,dir_fd=dirfd)
        os.close(dirfd)
    return hashlib.sha256(raw).hexdigest()


def publish(request,result,expected_tree,archive,*,client=None,gh=handoff.limited_gh):
    """Fixed one-file GitHub write; exact parent/tree, no force, no merge."""
    p = request["preparation"]
    path = p["allowed_test_file"]
    need(path in provider.CONTEXT and p["repository"] == handoff.REPO,"NATIVE_DELIVERY_SCOPE")
    need(provider.expected_delivery_tree(request,archive,result) == expected_tree,
         "NATIVE_DELIVERY_TREE_CHANGED")
    client = delivery_client(request) if client is None else client
    repo = SimpleNamespace(repository=handoff.REPO)
    api = lambda path,payload=None,method=None: client._api(repo,path,payload,method=method)
    def unchanged():
        pull = handoff._read(gh,"/pulls/"+str(p["work_pr"]))
        need(pilot._official_draft(pull,p["base_sha"]) and pull["head"]["sha"] == p["expected_head_sha"]
             and pull["head"]["ref"] == p["work_branch"] and read_base(gh) == p["base_sha"],
             "NATIVE_DELIVERY_PARENT_CHANGED")
    unchanged()
    raw = result["content"].encode()
    blob = capsule.check.git_hash("blob",raw)
    need(api("git/blobs",{"encoding":"base64","content":base64.b64encode(raw).decode()})["sha"] == blob,
         "NATIVE_BLOB_MISMATCH")
    with zipfile.ZipFile(archive) as z:
        entries = json.loads(z.read("manifest.json"))["files"]
        mode = next(x["mode"] for x in entries if x["path"] == path)
    need(api("git/trees",{"base_tree":request["tree"],"tree":[{"path":path,"mode":mode,
             "type":"blob","sha":blob}]})["sha"] == expected_tree,"NATIVE_REMOTE_TREE_MISMATCH")
    message = "JoTasks native test delivery\n\nJoTasks-Request: "+p["request_id"]+"\nJoTasks-Scope: "+p["scope_sha256"]
    commit = api("git/commits",{"message":message,"tree":expected_tree,
                              "parents":[p["expected_head_sha"]]})
    head = commit["sha"]
    need(handoff.SHA.fullmatch(head) and commit["tree"]["sha"] == expected_tree
         and [x["sha"] for x in commit["parents"]] == [p["expected_head_sha"]],
         "NATIVE_REMOTE_COMMIT_MISMATCH")
    unchanged()
    ref = "git/refs/heads/"+p["work_branch"]
    read_ref = "git/ref/heads/"+p["work_branch"]
    need(api(read_ref)["object"]["sha"] == p["expected_head_sha"],"NATIVE_REF_CHANGED")
    changed = api(ref,{"sha":head,"force":False},method="PATCH")
    need(changed["object"]["sha"] == head and api(read_ref)["object"]["sha"] == head,
         "NATIVE_DELIVERY_UNCERTAIN")
    return head


def verify_runtime_result(binding, request, candidate, result):
    """Check root's bounded result against the independently reviewed bytes."""
    need(type(result) is dict and set(result)=={"binding","stdout","returncode",
         "source_sha256","output_sha256","baseline","functional","semantic"}
         and result["binding"]==binding and result["returncode"]==0
         and result["source_sha256"]==candidate["source_sha256"]
         and result["output_sha256"]==candidate["output_sha256"],"NATIVE_ROOT_RESULT_BINDING")
    from ops.runner import native_systemd
    def proof(value,count,passed):
        need(type(value) is dict and set(value)=={"tests","stdout_sha256","stderr_sha256",
             "passed","failures","errors"}
             and type(value["tests"]) is int and value["tests"]==count
             and value["passed"] is passed
             and native_systemd.valid_failure_counts(value["failures"],value["errors"],passed)
             and all(type(value[k]) is str and re.fullmatch("[0-9a-f]{64}",value[k])
                 for k in ("stdout_sha256","stderr_sha256")),"NATIVE_ROOT_TEST_PROOF")
        return value
    count=request["baseline_tests"];added=len(candidate["methods"])
    baseline=proof(result["baseline"],count,True)
    functional=proof(result["functional"],count+added,True)
    semantic=result["semantic"]
    names=native_systemd.TASKS[candidate["path"]]["mutations"]
    need(type(semantic) is dict and set(semantic)=={"normal","witnesses","source_sha256"}
         and semantic["source_sha256"]==candidate["source_sha256"]
         and type(semantic["witnesses"]) is list and
         all(type(x) is dict for x in semantic["witnesses"]) and
         [x.get("defect") for x in semantic["witnesses"]]==list(names),"NATIVE_ROOT_SEMANTIC_BINDING")
    proof(semantic["normal"],added,True)
    for value in semantic["witnesses"]:
        proof({k:v for k,v in value.items() if k!="defect"},added,False)
    return baseline,functional,semantic


def execute(db_path,cfg,task,p,*,approved_config_sha256,owner_check,runtime_identity,gh=handoff.limited_gh):
    """One admitted root-runner turn; only owner performs GitHub delivery."""
    require_runtime()
    c=read_config(cfg)
    need(digest(c)==approved_config_sha256,"NATIVE_CONFIG_CHANGED")
    t=next(x for x in c["tasks"] if x["issue"]==task["record"]["issue_binding"]["issue"])
    archive=Path(t["archive"])
    request=provider.prepare(db_path,p["request_id"],archive,gh=gh)
    need(request["preparation"]==p and all(request[k]==task[k] for k in
         ("tree","archive_sha256","launcher_sha256","task_sha256","baseline_tests")),
         "NATIVE_APPROVED_SOURCE_CHANGED")
    from ops.runner import native_runner
    import runner_owner
    binding=native_runner.binding(runtime_identity["parent_id"],runtime_identity["index"],
        runtime_identity["approval_id"],p["request_id"],request["request_sha256"])
    client=delivery_client(request)
    target=checkpoint_path(db_path,p["request_id"])
    need(not target.exists() and not target.is_symlink(),"NATIVE_RESULT_ALREADY_SAVED")
    owner_check()
    result=runner_owner.call_native(binding)
    raw=base64.b64decode(result["stdout"],validate=True)
    # Validate against the already pinned immutable request first. Preserve
    # the result even if the later fresh GitHub/source recheck is unavailable.
    candidate=provider.candidate(request,returncode=result["returncode"],
                                 stdout=raw,stderr=b"")
    import antigravity_task_review
    antigravity_task_review.review_methods(request,candidate)
    baseline,functional,semantic=verify_runtime_result(binding,request,candidate,result)
    expected_tree=provider.expected_delivery_tree(request,archive,candidate)
    receipt={"tree":expected_tree,"request_sha256":request["request_sha256"],
             "task_sha256":task["task_sha256"],"source_sha256":candidate["source_sha256"],
             "output_sha256":candidate["output_sha256"],"baseline":baseline,
             "functional":functional,"semantic":semantic}
    checkpoint=save_reviewed_result(db_path,cfg,request,binding,candidate,receipt,
                                    approved_config_sha256)
    need(provider.review(db_path,request,archive,returncode=result["returncode"],
                         stdout=raw,stderr=b"",gh=gh)==candidate
         and provider.prepare(db_path,p["request_id"],archive,gh=gh)==request,
         "NATIVE_BEFORE_DELIVERY_CHANGED")
    need(digest(read_config(cfg))==approved_config_sha256,"NATIVE_CONFIG_CHANGED")
    owner_check()
    head=publish(request,candidate,expected_tree,archive,client=client,gh=gh)
    return receipt|{"head":head,"checkpoint_sha256":checkpoint}


def recover(conn,at):
    # A running parent may have spent a turn or written a ref before interruption.
    # Never reissue it. Queued CI-wait checkpoints can safely be observed again.
    conn.execute("""UPDATE jobs SET status='failed',finished=?,last_outcome='NATIVE_INTERRUPTED_UNCERTAIN'
        WHERE kind=? AND status='running'""",(at,KIND))


def tick(db,db_path,cfg,now,*,gh=handoff.limited_gh,clock=time.time):
    """One existing-owner turn/checkpoint; pending CI never starts another model."""
    with db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE kind=? AND status='queued' AND due<=? ORDER BY priority DESC,id LIMIT 1",
                           (KIND,clock())).fetchone()
        if row is None:
            return False
    state = None
    try:
        require_runtime()
        import jocontrol_approval_http
        key = jocontrol_approval_http.read_key(cfg)
        state = read_state(row,key)
        g = state["grant"]; plan = g["plan"]; i = state["index"]
        p = g["prepared"][i]; task = plan["tasks"][i]
        need(digest(read_config(cfg)) == plan["config_sha256"],"NATIVE_CONFIG_CHANGED")
        need(read_base(gh) == plan["base"],"NATIVE_BASE_CHANGED")
        issue = handoff._read(gh,"/issues/"+str(task["record"]["issue_binding"]["issue"]))
        current = pilot._issue_candidate(issue,plan["base"])
        need(current is not None and current["selection_sha256"] == task["record"]["issue_binding"]["selection_sha256"],
             "NATIVE_ISSUE_CHANGED")
        with db() as conn:
            require_permission(conn,g)
            child = child_row(conn,state)
            for j in range(i):
                child_row(conn,state,index=j,done=True)
        if state["phase"] == "ready":
            if project_resource_gate.reasons():
                with db() as conn:
                    change_parent(conn,row,state,status="queued",at=now(),due=clock()+60,outcome="resources_wait")
                return True
            # A previously completed predecessor must still have its exact
            # successful delivery and CI immediately before a successor starts.
            for j in range(i):
                with db() as conn:
                    prior = child_row(conn,state,index=j,done=True)
                saved = state["receipts"][j]
                pp = g["prepared"][j]
                current_proof = handoff.auto_evidence(
                    prior["record"]|{"request_id":pp["request_id"]},gh,now(),
                    expected_tree=saved["tree"],expected_branch=pp["work_branch"])
                need(current_proof["ci"] == "passed" and
                     current_proof["head"] == saved["proof"]["head"] and
                     current_proof["run"] == saved["proof"]["run"],
                     "NATIVE_PREDECESSOR_CI_CHANGED")
            with db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                require_permission(conn,g)
                child_row(conn,state)
                for j in range(i):
                    child_row(conn,state,index=j,done=True)
                change_parent(conn,row,state|{"phase":"dispatching"},status="running",at=now(),outcome="native_running")
                claimed = conn.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
            row = claimed
            state = json.loads(row["result"])
            def owner_check():
                active_key = jocontrol_approval_http.read_key(cfg)
                need(hmac.compare_digest(state["mac"],mac(g,active_key)),
                     "NATIVE_GRANT_REVOKED")
                with db() as conn:
                    active = conn.execute("SELECT status,result FROM jobs WHERE id=? AND kind=?",
                                          (row["id"],KIND)).fetchone()
                    need(active is not None and active["status"] == "running"
                         and active["result"] == row["result"],"NATIVE_OWNER_CLAIM_CHANGED")
                    require_permission(conn,g)
                    child_row(conn,state)
                    for j in range(i):
                        child_row(conn,state,index=j,done=True)
            receipt = execute(db_path,cfg,task,p,approved_config_sha256=plan["config_sha256"],
                              owner_check=owner_check,runtime_identity={"parent_id":row["id"],
                                  "index":i,"approval_id":g["approval_id"]},gh=gh)
            with db() as conn:
                change_parent(conn,row,state|{"phase":"await_ci","current":receipt},
                              status="queued",at=now(),due=clock()+30,outcome="ci_pending")
            return True
        need(state["phase"] == "await_ci","NATIVE_PHASE_INVALID")
        receipt = state["current"]
        proof = handoff.auto_evidence(child["record"]|{"request_id":p["request_id"]},gh,now(),
                expected_tree=receipt["tree"],expected_branch=p["work_branch"])
        need(proof["head"] == receipt["head"],"NATIVE_CI_HEAD_CHANGED")
        if proof["ci"] == "pending":
            with db() as conn:
                change_parent(conn,row,state,status="queued",at=now(),due=clock()+30,outcome="ci_pending")
            return True
        need(proof["ci"] == "passed","NATIVE_CI_FAILED")
        receipt = receipt|{"proof":proof}
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            require_permission(conn,g)
            fresh_child = child_row(conn,state)
            need(fresh_child["result"] == child["result"],"NATIVE_CHILD_CHANGED")
            updated = conn.execute("""UPDATE jobs SET result=?,status='done',last_outcome='done',finished=?
                   WHERE id=? AND status='paused' AND result=?""",
                (wire(child["record"]|{"proof":proof,"native_receipt":receipt}).decode(),
                 now(),child["id"],child["result"]))
            need(updated.rowcount == 1,"NATIVE_OWNER_CAS")
            next_state = state|{"index":i+1,"receipts":state["receipts"]+[receipt],"phase":"ready"}
            next_state.pop("current",None)
            if i+1 == len(g["prepared"]):
                next_state["phase"] = "done"
                change_parent(conn,row,next_state,status="done",at=now(),outcome="done")
            else:
                change_parent(conn,row,next_state,status="queued",at=now(),outcome="next_ready")
        return True
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
        # Keep the original signed grant and all prior receipts. No retries
        # of an uncertain model or delivery. Ordinary jobs remain runnable.
        reason = str(exc)
        safe = reason if re.fullmatch(r"[A-Z][A-Z0-9_]{2,100}",reason) else "NATIVE_BATCH_BLOCKED"
        failed = (state if type(state) is dict else {"phase":"invalid"})|{"phase":"failed","reason":safe}
        with db() as conn:
            change_parent(conn,row,failed,status="failed",at=now(),outcome=safe)
        return True
