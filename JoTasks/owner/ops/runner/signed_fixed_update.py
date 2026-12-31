"""Fixed signed update entry point for the existing managed transaction.

No service or sudo rule is installed by this module. A separately managed,
root-owned policy and independent Ed25519 public key are mandatory. Never
execute the package's transaction.py, import its source as root, or trust
GitHub CI alone as release authority. The first live invocation requires
separate attended provisioning and acceptance of this fixed code.
"""
from contextlib import contextmanager
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time

# The initial live scope is ordinary presentation, not authorization,
# provider routing, security policy, trusted updater, CI or root code.
SCOPE = frozenset({"jocontrol_view.py", "tests/test_jocontrol_plans_a3.py",
                   "tests/test_jocontrol_workflow_a2.py"})
POLICY_DIR = Path("/etc/jotasks-updater")
POLICY_SCHEMA = "jotasks-fixed-update-policy-v1"
DECISION_SCHEMA = "jotasks-fixed-update-decision-v1"
DOMAIN = b"JoTasks fixed update decision v1\0"
HEX = re.compile(r"[0-9a-f]{64}\Z")
HEAD = re.compile(r"[0-9a-f]{40}\Z")
WIRE_MAX = 65 * 1024 * 1024


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def modules():
    # The live entry only calls this after checking its immutable root-owned
    # source directory. Normal imports in unit tests remain unprivileged.
    from ops.runner import fixed_update_handoff as handoff
    from ops.runner import upgrade as engine
    from ops.runner import review_managed_release as release
    import managed_update_intake as intake
    import project_signed_review as crypto
    return handoff, engine, release, intake, crypto


def authority(packet, decision_raw, policy_raw, public_key, *, now):
    """Pure signature/scope check. NOT an install capability on its own."""
    handoff, _, _, intake, crypto = modules()
    snapshot = handoff.decode(packet)
    evidence = intake.decode_evidence(snapshot.evidence)
    canonical = intake.canonical
    p = canonical(policy_raw, {"schema", "enabled", "key_sha256", "scope"})
    need(p["schema"] == POLICY_SCHEMA and p["enabled"] is True
         and type(p["scope"]) is list and p["scope"] == sorted(set(p["scope"]))
         and bool(p["scope"]) and set(p["scope"]) <= SCOPE,
         "FIXED_UPDATE_POLICY_SCOPE_OR_REVOKED")
    crypto.validate_key(public_key, p["key_sha256"])
    d = canonical(decision_raw, {"schema", "policy_sha256", "packet_sha256",
        "previous_head", "target_head", "issued_at", "expires_at", "signature"})
    need(d["schema"] == DECISION_SCHEMA and d["policy_sha256"] == crypto.digest(policy_raw)
         and d["packet_sha256"] == crypto.digest(packet)
         and d["previous_head"] == evidence["previous_head"]
         and d["target_head"] == evidence["target_head"]
         and evidence["schema"] == "jotasks-current-release-evidence-v1"
         and evidence["base"] == evidence["previous_head"]
         and HEAD.fullmatch(d["previous_head"]) and HEAD.fullmatch(d["target_head"])
         and d["previous_head"] != d["target_head"]
         and type(now) is int and type(d["issued_at"]) is int and type(d["expires_at"]) is int
         and 0 < d["issued_at"] <= now < d["expires_at"]
         and type(d["signature"]) is str and re.fullmatch(r"[a-f0-9]{128}",d["signature"])
         and type(evidence["changed_owner_files"]) is list
         and evidence["changed_owner_files"] == sorted(set(evidence["changed_owner_files"]))
         and bool(evidence["changed_owner_files"])
         and set(evidence["changed_owner_files"]) <= set(p["scope"]),
         "FIXED_UPDATE_DECISION_BINDING")
    crypto.verify_signature(public_key, DOMAIN+crypto.encode({k:v for k,v in d.items()
                              if k!="signature"}), bytes.fromhex(d["signature"]))
    return snapshot


def input_envelope(raw):
    """Bounded canonical data, no shell arguments or input paths."""
    _, _, release, _, crypto = modules()
    need(type(raw) is bytes and 0 < len(raw) <= WIRE_MAX,"FIXED_UPDATE_INPUT_SIZE")
    obj=json.loads(raw,object_pairs_hook=release.review.unique)
    need(type(obj) is dict and set(obj)=={"packet","decision"}
         and all(type(v) is str for v in obj.values())
         and crypto.encode(obj)==raw,"FIXED_UPDATE_INPUT")
    packet=base64.b64decode(obj["packet"],validate=True)
    decision=base64.b64decode(obj["decision"],validate=True)
    need(len(decision)<=4096,"FIXED_UPDATE_DECISION_SIZE")
    return packet,decision


def protected_config(engine, review):
    engine.protected(POLICY_DIR)
    policy=review.read_regular(POLICY_DIR/"policy.json",uid=0)
    key=review.read_regular(POLICY_DIR/"release-key.der",uid=0)
    need(len(policy)<=4096 and len(key)==44,"FIXED_UPDATE_CONFIG")
    return policy,key


def stage_manifest(snapshot, stage, engine, *, uid):
    """The existing transaction's manifest, derived solely from packet bytes.

    Called after authority and preflight, under the cooperative lock. The
    stage is exclusive and is never deleted on error. Recovery can derive
    exactly the same manifest without reissuing authority or replaying writes.
    """
    _, _, _, intake, _ = modules()
    m=intake.validate(snapshot)
    need(stage.name==m["head"],"FIXED_UPDATE_STAGE")
    m["files"]={name:{**meta,"source":str(stage/"payload"/name)}
                for name,meta in m["files"].items()}
    return m


def claim_stage(snapshot, packet, decision, parent, engine, *, uid):
    _, _, _, _, crypto = modules()
    stage=parent/json.loads(snapshot.manifest)["head"]
    m=stage_manifest(snapshot,stage,engine,uid=uid)
    stage.mkdir(mode=0o700)  # O_EXCL directory claim, no retry after uncertainty.
    engine.fsync_dir(parent)
    for name,data in snapshot.payload:
        path=stage/"payload"/name
        cursor=stage
        for part in path.relative_to(stage).parts[:-1]:
            cursor=cursor/part
            cursor.mkdir(mode=0o700,exist_ok=True)
            engine.protected(cursor,uid,stage)
            need(stat.S_IMODE(cursor.lstat().st_mode)==0o700,"FIXED_UPDATE_STAGE_MODE")
        engine.atomic(path,data,uid,0o400)
    engine.atomic(stage/"packet.json",packet,uid,0o400)
    engine.atomic(stage/"decision.json",decision,uid,0o400)
    engine.atomic(stage/"handoff.json",crypto.encode({"packet_sha256":crypto.digest(packet),
                  "decision_sha256":crypto.digest(decision),
                  "target_head":m["head"]}),uid,0o400)
    engine.fsync_dir(stage)
    need(engine.ManagedTransaction(m,stage).verify_payload()==dict(snapshot.payload),
         "FIXED_UPDATE_STAGE_READBACK")
    return stage,m


@contextmanager
def resource_window(engine, fixed_source):
    """Share the existing advisory JoData lock, not a new task scheduler."""
    lock=engine.HOME/"JoData/berichte/dauerbetrieb.lock"
    need(lock.resolve(strict=True)==lock,"FIXED_UPDATE_LOCK_PATH")
    parent=lock.parent.lstat()
    need(stat.S_ISDIR(parent.st_mode) and parent.st_uid==1000
         and not parent.st_mode&0o022,"FIXED_UPDATE_LOCK_PARENT")
    fd=os.open(lock,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    def valid():
        s=os.fstat(fd)
        return (stat.S_ISREG(s.st_mode) and s.st_uid==1000 and s.st_nlink==1
                and stat.S_IMODE(s.st_mode)==0o600 and s.st_size==0
                and os.path.samestat(s,lock.lstat())
                and os.path.samestat(parent,lock.parent.lstat()))
    def ready():
        need(valid(),"FIXED_UPDATE_LOCK_CHANGED")
        code=("import sys;sys.path.insert(0,"+repr(str(fixed_source))+");"
              "import resource_tick_lock as r,project_resource_gate as g,"
              "resource_workload_guard as w,time,shutil,json;"
              "print(json.dumps([r.queue_reason(r.QUEUE,time.time()),w.reason(),"
              "list(g.reasons()),shutil.disk_usage('/').free]))")
        result=json.loads(engine.command(["/usr/bin/python3","-I","-B","-c",code],user=True))
        need(result[0] is None and result[1] is None and result[2]==[]
             and type(result[3]) is int and result[3]>=34*1024**3,
             "FIXED_UPDATE_RESOURCES_BUSY")
        engine.pending_software()
        need(valid(),"FIXED_UPDATE_LOCK_CHANGED")
    try:
        need(valid(),"FIXED_UPDATE_LOCK_CHANGED")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        ready()
        yield ready
    finally:
        os.close(fd)


def remote_readers(engine, release):
    # Existing read-only GitHub credential is not release authority. Run
    # its CLI under UID1000, never root, with the established fixed env.
    def get(path):
        return json.loads(engine.command(["/usr/bin/gh","api","--hostname","github.com",path],
                                        user=True,timeout=25),object_pairs_hook=release.review.unique)
    def logs(job):
        need(release.integer(job),"FIXED_UPDATE_CI_JOB")
        return engine.command(["/usr/bin/gh","api","--hostname","github.com",
             "repos/"+release.REPO+"/actions/jobs/"+str(job)+"/logs"],user=True,timeout=25)
    return get,logs


def verify_profile(snapshot,engine,release):
    # The frozen smoke profile is not chosen by the signed release.
    # It must match the installed root registry, including its fingerprint.
    _,_,_,_,crypto=modules()
    raw=release.review.read_regular(engine.INSTALL/"profiles.json",uid=0)
    registry=json.loads(raw,object_pairs_hook=release.review.unique)
    m=json.loads(snapshot.manifest)
    need(type(registry) is dict and registry.get("schema")=="jotasks-ci-profiles-v1"
         and registry.get("profiles")==[m["profile"]]
         and crypto.digest(crypto.encode(m["profile"]))==m["profile_sha256"],
         "FIXED_UPDATE_PROFILE_CHANGED")


def dispatch(packet,decision,fixed_source):
    handoff,engine,release,_,_=modules()
    need(os.getuid()==os.geteuid()==0,"FIXED_UPDATE_ROOT_REQUIRED")
    engine.protected(fixed_source)
    policy,key=protected_config(engine,release.review)
    snapshot=authority(packet,decision,policy,key,now=int(time.time()))
    verify_profile(snapshot,engine,release)
    owner=(engine.OPT/"owner").resolve(strict=True)
    engine.protected(owner)
    m=json.loads(snapshot.manifest)
    parent=engine.STATE/"upgrades"
    engine.protected(parent)
    stage=parent/m["head"]
    need(not stage.exists() and not stage.is_symlink(),"FIXED_UPDATE_ALREADY_CLAIMED")
    need(owner.name==m["previous_owner_head"],"FIXED_UPDATE_PREDECESSOR_CHANGED")
    get,logs=remote_readers(engine,release)
    # The signature permits the exact bytes; fresh observations must still
    # match, and actual local root/claim checks are done by the old engine.
    handoff.verify_current(snapshot,owner,engine.INSTALL,get,logs)
    with resource_window(engine,fixed_source) as ready:
        need((engine.OPT/"owner").resolve(strict=True)==owner,"FIXED_UPDATE_PREDECESSOR_CHANGED")
        handoff.verify_current(snapshot,owner,engine.INSTALL,get,logs)
        need(protected_config(engine,release.review)==(policy,key),"FIXED_UPDATE_POLICY_CHANGED")
        need(authority(packet,decision,policy,key,now=int(time.time()))==snapshot,
             "FIXED_UPDATE_AUTHORITY_CHANGED")
        ready()
        # Claim only after all guards. A failed or interrupted claim is
        # retained for explicit reconciliation; no automatic retry.
        stage,m=claim_stage(snapshot,packet,decision,parent,engine,uid=0)
        ready()
        verify_profile(snapshot,engine,release)
        need(protected_config(engine,release.review)==(policy,key),"FIXED_UPDATE_POLICY_CHANGED")
        authority(packet,decision,policy,key,now=int(time.time()))
        engine.ManagedTransaction(m,stage).install()


def read_stage_packet(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as stream:
        st=os.fstat(stream.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1
             and stat.S_IMODE(st.st_mode)==0o400 and 0<st.st_size<=WIRE_MAX,
             "FIXED_UPDATE_RECOVERY_PACKET")
        raw=stream.read(WIRE_MAX+1)
        end=os.fstat(stream.fileno())
        need(len(raw)==st.st_size and os.path.samestat(st,end)
             and st.st_ctime_ns==end.st_ctime_ns
             and os.path.samestat(st,path.lstat()),"FIXED_UPDATE_RECOVERY_PACKET")
    return raw


def recover(head,fixed_source):
    """Explicit local administrator recovery, never a new installation.

    Revocation cannot prevent rollback. Retain the previous transaction and
    its journal. Refuse to stop services if another version is now active.
    """
    handoff,engine,release,_,crypto=modules()
    need(os.getuid()==os.geteuid()==0 and HEAD.fullmatch(head),"FIXED_UPDATE_ROOT_REQUIRED")
    stage=engine.STATE/"upgrades"/head
    engine.protected(stage)
    raw=read_stage_packet(stage/"packet.json")
    decision=release.review.read_regular(stage/"decision.json",uid=0)
    record=engine.private_json(stage/"handoff.json")
    need(record=={"packet_sha256":crypto.digest(raw),"decision_sha256":crypto.digest(decision),
                  "target_head":head},"FIXED_UPDATE_RECOVERY_BINDING")
    snapshot=handoff.decode(raw)
    m=stage_manifest(snapshot,stage,engine,uid=0)
    current=(engine.OPT/"owner").resolve(strict=True)
    need(current in (engine.OPT/"releases"/head,engine.OPT/"releases"/m["previous_owner_head"]),
         "FIXED_UPDATE_RECOVERY_FOREIGN_OWNER")
    tx=engine.ManagedTransaction(m,stage)
    need(tx.verify_payload()==dict(snapshot.payload),"FIXED_UPDATE_STAGE_READBACK")
    # Require the actual transaction's durable state, not just a staged packet.
    engine.private_json(tx.record)
    with resource_window(engine,fixed_source) as ready:
        need((engine.OPT/"owner").resolve(strict=True)==current,"FIXED_UPDATE_PREDECESSOR_CHANGED")
        ready()
        tx.recover()


def inbox_bytes(path, *, uid):
    """Fixed inbox data; never follow links or open a worker-selected path."""
    path=Path(path)
    need(path.parent.resolve(strict=True)==path.parent,"FIXED_UPDATE_INBOX_PARENT")
    parent=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        info=os.fstat(parent)
        need(stat.S_ISDIR(info.st_mode) and info.st_uid==uid and not info.st_mode&0o022,
             "FIXED_UPDATE_INBOX_PARENT")
        try:
            fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,
                       dir_fd=parent)
        except FileNotFoundError:
            return None
        with os.fdopen(fd,"rb") as stream:
            st=os.fstat(stream.fileno())
            need(stat.S_ISREG(st.st_mode) and st.st_uid==uid and st.st_nlink==1
                 and stat.S_IMODE(st.st_mode)==0o600 and 0<st.st_size<=WIRE_MAX,
                 "FIXED_UPDATE_INBOX_METADATA")
            raw=stream.read(WIRE_MAX+1)
            end=os.fstat(stream.fileno())
            named=os.stat(path.name,dir_fd=parent,follow_symlinks=False)
            need(len(raw)==st.st_size and os.path.samestat(st,end)
                 and st.st_ctime_ns==end.st_ctime_ns==named.st_ctime_ns
                 and os.path.samestat(st,named)
                 and os.path.samestat(info,path.parent.lstat()),
                 "FIXED_UPDATE_INBOX_CHANGED")
        return raw
    finally:
        os.close(parent)


def unit_texts(fixed):
    need(fixed.parent==Path("/opt/jotasks-managed/releases") and HEAD.fullmatch(fixed.name),
         "FIXED_UPDATE_SOURCE_REQUIRED")
    entry=fixed/"ops/runner/signed_fixed_update.py"
    return {
        "jotasks-update.service":(
            "[Unit]\nDescription=JoTasks signed fixed update transaction\n"
            "ConditionPathExists=/etc/jotasks-updater/policy.json\n"
            "ConditionPathExists=/home/jo-operator/.local/share/jotasks-reference/signed-update.json\n"
            "After=network-online.target\nWants=network-online.target\n"
            "[Service]\nType=oneshot\nUMask=0077\nPrivateTmp=yes\n"
            "TimeoutStartSec=infinity\nExecStart=/usr/bin/python3 -I -B "+str(entry)
            +" --install-inbox\n"),
        "jotasks-update.timer":(
            "[Unit]\nDescription=Check the signed JoTasks update inbox\n"
            "[Timer]\nOnCalendar=*:0/5\nPersistent=false\n"
            "Unit=jotasks-update.service\n[Install]\nWantedBy=timers.target\n")}


def provision(public_key,fixed):
    """One local administrator setup, only with an external public key.

    No signer is created here. Do not copy fixture keys, allow an existing
    inbox or overwrite another installation. The timer is the single
    privileged *one-shot* trigger, not a second development owner.
    """
    _,engine,release,_,crypto=modules()
    need(os.getuid()==os.geteuid()==0 and os.isatty(0) and os.isatty(1)
         and os.environ.get("SUDO_UID")=="1000","FIXED_UPDATE_LOCAL_ADMIN_REQUIRED")
    pin=crypto.digest(public_key)
    crypto.validate_key(public_key,pin)
    need((engine.OPT/"owner").resolve(strict=True)==fixed,"FIXED_UPDATE_BOOTSTRAP_NOT_CURRENT")
    engine.protected(POLICY_DIR.parent)
    units=Path("/etc/systemd/system");engine.protected(units)
    texts=unit_texts(fixed)
    inbox=engine.DATA/"signed-update.json"
    need(not POLICY_DIR.exists() and not POLICY_DIR.is_symlink()
         and not inbox.exists() and not inbox.is_symlink()
         and all(not (units/n).exists() and not (units/n).is_symlink() for n in texts),
         "FIXED_UPDATE_PROVISION_EXISTS")
    # Keep the protected policy disabled until the files and units exist.
    policy={"schema":POLICY_SCHEMA,"enabled":False,"key_sha256":pin,"scope":sorted(SCOPE)}
    POLICY_DIR.mkdir(mode=0o755)
    POLICY_DIR.chmod(0o755)
    engine.fsync_dir(POLICY_DIR.parent)
    engine.atomic(POLICY_DIR/"release-key.der",public_key,0,0o644)
    engine.atomic(POLICY_DIR/"policy.json",crypto.encode(policy),0,0o644)
    for name,value in texts.items():
        engine.atomic(units/name,value.encode(),0,0o644)
    need(protected_config(engine,release.review)==(crypto.encode(policy),public_key)
         and all((units/n).read_text()==v for n,v in texts.items()),"FIXED_UPDATE_PROVISION_READBACK")
    engine.rootctl("daemon-reload")
    # An explicit local command with the independent public key authorizes
    # only this fixed signed-packet receiver. No unsigned update can pass.
    policy["enabled"]=True
    engine.atomic(POLICY_DIR/"policy.json",crypto.encode(policy),0,0o644)
    try:
        engine.rootctl("enable","--now","jotasks-update.timer")
        need(engine.rootctl("is-active","jotasks-update.timer")=="active","FIXED_UPDATE_TIMER_NOT_ACTIVE")
    except BaseException:
        policy["enabled"]=False
        engine.atomic(POLICY_DIR/"policy.json",crypto.encode(policy),0,0o644)
        raise
    print(json.dumps({"fixed_source":str(fixed),"policy_sha256":crypto.digest(crypto.encode(policy)),
                      "key_sha256":pin,"scope":policy["scope"],"signer_created":False,
                      "timer_active":True},sort_keys=True))


def disable():
    _,engine,release,_,crypto=modules()
    need(os.getuid()==os.geteuid()==0 and os.isatty(0) and os.isatty(1)
         and os.environ.get("SUDO_UID")=="1000","FIXED_UPDATE_LOCAL_ADMIN_REQUIRED")
    raw,key=protected_config(engine,release.review)
    policy=json.loads(raw)
    need(policy.get("schema")==POLICY_SCHEMA,"FIXED_UPDATE_POLICY")
    policy["enabled"]=False
    engine.atomic(POLICY_DIR/"policy.json",crypto.encode(policy),0,0o644)
    # Stop ONLY the timer. A transaction already inside cutover is not killed.
    engine.rootctl("disable","--now","jotasks-update.timer")


def main():
    # No import from mutable caller directories. Invoke only from a pinned,
    # installed root-owned release with /usr/bin/python3 -I -B.
    need(os.getuid()==os.geteuid()==0 and sys.flags.isolated and sys.dont_write_bytecode,"FIXED_UPDATE_ROOT_REQUIRED")
    fixed=Path(__file__).resolve().parents[2]
    need(fixed.parent==Path("/opt/jotasks-managed/releases") and HEAD.fullmatch(fixed.name),
         "FIXED_UPDATE_SOURCE_REQUIRED")
    for path in (fixed/"ops/runner",fixed/"ops",fixed,*fixed.parents):
        s=path.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,
             "FIXED_UPDATE_SOURCE_CUSTODY")
    sys.path.insert(0,str(fixed))
    # All executable modules must remain part of the immutable root-owned
    # source tree; no mutable bytecode, symlink or writable child is allowed.
    _,_,release,_,_=modules()
    release.review.tree(fixed,0)
    os.umask(0o077)
    if sys.argv[1:]==["--install-signed"]:
        packet,decision=input_envelope(sys.stdin.buffer.read(WIRE_MAX+1))
        dispatch(packet,decision,fixed)
    elif sys.argv[1:]==["--install-inbox"]:
        _,engine,release,_,_=modules()
        raw_policy,_=protected_config(engine,release.review)
        if json.loads(raw_policy).get("enabled") is not True:
            print("FIXED_UPDATE_DISABLED");return
        raw=inbox_bytes(engine.DATA/"signed-update.json",uid=1000)
        if raw is not None:
            packet,decision=input_envelope(raw)
            try:
                dispatch(packet,decision,fixed)
            except ValueError as exc:
                # A spent exact target is not a request for another attempt.
                if str(exc)=="FIXED_UPDATE_ALREADY_CLAIMED":
                    print(str(exc));return
                raise
    elif len(sys.argv)==3 and sys.argv[1]=="--provision-key":
        need(re.fullmatch(r"[a-f0-9]{88}",sys.argv[2]) is not None,"FIXED_UPDATE_PUBLIC_KEY")
        provision(bytes.fromhex(sys.argv[2]),fixed)
    elif sys.argv[1:]==["--disable"]:
        disable()
    elif len(sys.argv)==3 and sys.argv[1]=="--rollback" and HEAD.fullmatch(sys.argv[2]):
        need(os.isatty(0) and os.isatty(1),"FIXED_UPDATE_RECOVERY_ATTENDED")
        recover(sys.argv[2],fixed)
    else:
        raise ValueError("FIXED_UPDATE_OPERATION")


if __name__=="__main__":
    main()
