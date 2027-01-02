"""One fixed native task turn in the existing root runner.

Only the current verified owner may request it. The reviewed public base and test
profiles are pinned; user-controlled DB, configuration and model data are
parsed as UID1000 by the installed immutable helper, not executed as root.
Root creates and removes its own isolated stages. No arbitrary exec, mount
or file-transfer interface. Durable claims prevent replay after uncertainty.
"""
import base64
import binascii
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import stat
import subprocess
import time
import zipfile

try:
    from . import native_systemd as profile, isolation
except ImportError:  # root installed flat layout
    import native_systemd as profile
    import isolation

SCHEMA="jotasks-native-turn-v1"
ROOT=Path("/run/jotasks-runner")
STATE=Path("/var/lib/jotasks-runner")
INSTALL=Path("/usr/local/lib/jotasks-runner")
OWNER=Path("/opt/jotasks-managed/owner")
PROVIDER=Path("/home/jo-operator/.local/share/jotasks-antigravity-provider")
PIN="043f28fec0cb2dcf11e48e3789bef1c3588ed820a852bb0f02ddcd666132c9b9"
SIZE=377484264
BASE="2f9c9374094862b610f6ecdaed9ea0fc265b3796"
# Root still pins the approved public base tree and fixed test profiles.
# Individual issue/PR/capsule hashes are bound by the existing signed owner
# grant and independently checked against this immutable source policy.
BASE_TREE="7b1d6309a4916e9f19849d609b5650d92b9030f7"
TARGET="integration/reference-fixture"
REPO="jo-reference-owner/JoTasks"
RETIRED_REQUESTS=("06c1d0344394cd8044729c3b3864d802","3817cb387399a278d3901e290116fbb8",
                  "a9fc7ecd9e8b6d7bea44ea2057c64291","b3d158b25d098de79acd09dd1cf59299")
ARCHIVE_LIMIT=16*1024*1024
HEX40=re.compile("[0-9a-f]{40}\\Z")
HEX32=re.compile("[0-9a-f]{32}\\Z")
HEX64=re.compile("[0-9a-f]{64}\\Z")
SAFE_PATH=re.compile("[A-Za-z0-9._/-]+\\Z")
PHASES=("baseline","native-generate","candidate","normal","mutation-0","mutation-1","mutation-2")
ENV={"PATH":"/usr/bin:/bin","HOME":"/home/jo-operator","LANG":"C.UTF-8",
     "XDG_RUNTIME_DIR":"/run/user/1000","DBUS_SESSION_BUS_ADDRESS":"unix:path=/run/user/1000/bus",
     "PYTHONDONTWRITEBYTECODE":"1"}
ROOT_ENV={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"}


def need(ok,reason):
    if not ok:raise ValueError(reason)


def wire(v):
    return json.dumps(v,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False).encode("ascii")


def sha(raw):return hashlib.sha256(raw).hexdigest()


def validate(b, *, historical_cleaned=False):
    need(type(b) is dict and set(b)=={"schema","parent_id","index","approval_id","request_id","request_sha256"}
         and b["schema"] in (SCHEMA,profile.PLAN_SCHEMA)
         and type(b["parent_id"]) is int and b["parent_id"]>0
         and type(b["index"]) is int
         and (b["index"]==0 if b["schema"]==profile.PLAN_SCHEMA else 0<=b["index"]<profile.MAX_BATCH_TASKS)
         and all(type(b[k]) is str and HEX32.fullmatch(b[k]) for k in ("approval_id","request_id"))
         and type(b["request_sha256"]) is str and HEX64.fullmatch(b["request_sha256"])
         and (b["request_id"] not in RETIRED_REQUESTS or historical_cleaned is True),
         "NATIVE_TURN_BINDING")
    return b


def binding(parent_id,index,approval_id,request_id,request_sha256):
    return validate(dict(schema=SCHEMA,parent_id=parent_id,index=index,approval_id=approval_id,
                         request_id=request_id,request_sha256=request_sha256))


def plan_binding(parent_id,approval_id,request_id,request_sha256):
    return validate(dict(schema=profile.PLAN_SCHEMA,parent_id=parent_id,index=0,
                         approval_id=approval_id,request_id=request_id,request_sha256=request_sha256))


def claim_id(b):
    validate(b)
    # A different approval cannot replay an already consumed exact task.
    return b["request_id"]


def stage_id(b,phase):
    need(phase in PHASES,"NATIVE_TURN_PHASE")
    return sha(wire([claim_id(b),phase]))[:32]


def protected(path,mode_mask=0o022):
    s=Path(path).lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&mode_mask,"NATIVE_ROOT_CUSTODY")


def claims():
    protected(STATE,0o077)
    p=STATE/"native-turns"
    p.mkdir(mode=0o700,exist_ok=True)
    protected(p,0o077)
    return p


def claim_path(b):return claims()/(claim_id(b)+".json")


def sync_dir(p):
    fd=os.open(p,os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def write_claim(path,value,*,create=False):
    data=wire(value)
    target=path if create else path.with_suffix(".tmp")
    fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
    if not create:os.replace(target,path)
    sync_dir(path.parent)


def read_claim(path,*,uid=0):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        need(stat.S_ISREG(s.st_mode) and s.st_uid==uid and not s.st_mode&0o077
             and s.st_nlink==1 and s.st_size<=4096,"NATIVE_CLAIM_CUSTODY")
        v=json.loads(f.read(4097))
    need(type(v) is dict and set(v)=={"binding","phase"}
         and v["phase"] in ("CLAIMED","COMPLETE_CLEANED","FAILED_CLEANED","CLEANUP_PENDING"),
         "NATIVE_CLAIM_SCHEMA")
    validate(v["binding"],historical_cleaned=v["phase"] in ("COMPLETE_CLEANED","FAILED_CLEANED"))
    need(path.name==v["binding"]["request_id"]+".json","NATIVE_CLAIM_SCHEMA")
    return v


def stage_for(run_id):
    need(type(run_id) is str and HEX32.fullmatch(run_id),"NATIVE_STAGE_ID")
    return ROOT/("native-"+run_id)


def stop_stage(run_id):
    """Stop only an exact internally derived unit; never delete active mounts."""
    stage=stage_for(run_id)
    unit="jotasks-native-"+run_id+".service"
    subprocess.run(["/usr/bin/systemctl","stop",unit],env=ROOT_ENV,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20)
    cp=subprocess.run(["/usr/bin/systemctl","show",unit,"-p","ActiveState","-p","MainPID","-p","ControlGroup"],
                      env=ROOT_ENV,capture_output=True,text=True,timeout=10)
    fields=dict(l.split("=",1) for l in cp.stdout.splitlines() if "=" in l)
    need(fields.get("ActiveState") in ("inactive","failed") and fields.get("MainPID")=="0",
         "NATIVE_UNIT_STILL_ACTIVE")
    group=fields.get("ControlGroup","")
    if group:
        need(group.startswith("/") and ".." not in Path(group).parts,
             "NATIVE_UNIT_CGROUP")
        events=Path("/sys/fs/cgroup")/group.lstrip("/")/"cgroup.events"
        if events.exists():
            need("populated 0" in events.read_text().splitlines(),"NATIVE_UNIT_CGROUP_ACTIVE")
    if stage.exists() or stage.is_symlink():
        protected(ROOT);protected(stage)
        mountpoints=[l.split()[4] for l in Path("/proc/self/mountinfo").read_text().splitlines()]
        need(not any(m==str(stage) or m.startswith(str(stage)+"/") for m in mountpoints),
             "NATIVE_STAGE_MOUNTED")
        need(shutil.rmtree.avoids_symlink_attacks,"NATIVE_SAFE_CLEANUP_UNAVAILABLE")
        shutil.rmtree(stage)


def idle():
    folder=claims()
    need(not list(folder.glob("*.tmp")),"NATIVE_CLAIM_UNCERTAIN")
    for p in folder.iterdir():
        need(re.fullmatch(r"[0-9a-f]{32}\.json",p.name),"NATIVE_UNKNOWN_CLAIM")
        need(read_claim(p)["phase"] in ("COMPLETE_CLEANED","FAILED_CLEANED"),
             "NATIVE_CLEANUP_UNCONFIRMED")
    need(not list(ROOT.glob("native-*")),"NATIVE_ORPHAN_STAGE")
    return True


def reap():
    """Called by the existing root daemon on startup/stop, never replays work."""
    folder=claims()
    need(not list(folder.glob("*.tmp")),"NATIVE_CLAIM_UNCERTAIN")
    for p in folder.iterdir():
        need(re.fullmatch("[0-9a-f]{32}\\.json",p.name),"NATIVE_UNKNOWN_CLAIM")
        state=read_claim(p)
        if state["phase"] in ("COMPLETE_CLEANED","FAILED_CLEANED"):continue
        for phase in PHASES:stop_stage(stage_id(state["binding"],phase))
        write_claim(p,state|{"phase":"FAILED_CLEANED"})
    need(not list(ROOT.glob("native-*")),"NATIVE_ORPHAN_STAGE")
    cache=STATE/"native-binary"
    if cache.exists() or cache.is_symlink():
        protected(cache,0o077)
        pending=cache/"agy.pending"
        if pending.exists() or pending.is_symlink():
            s=pending.lstat()
            need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1
                 and s.st_size<=SIZE,"NATIVE_PENDING_BINARY_CUSTODY")
            pending.unlink();sync_dir(cache)
    return True


def installed_helper():
    target=(OWNER/"ops/runner/native_owner_helper.py").resolve(strict=True)
    need(target.is_relative_to(Path("/opt/jotasks-managed/releases")),"NATIVE_HELPER_LOCATION")
    for p in (target.parent,*target.parent.parents):
        protected(p)
    s=target.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&0o022,
         "NATIVE_HELPER_CUSTODY")
    return str(target)


def helper_process(op,*,stdout=subprocess.PIPE):
    need(op in ("prepare","check","binary","candidate","relay","relay-codex","relay-copilot","relay-mistral"),"NATIVE_HELPER_OP")
    return subprocess.Popen(["/usr/bin/python3","-ISB",installed_helper(),op],
        user=1000,group=1000,extra_groups=[],env=ENV,stdin=subprocess.PIPE,
        stdout=stdout,stderr=subprocess.PIPE)


def helper(op,b,raw=b""):
    """Read bounded UID1000 data, never a user-controlled file as root."""
    message=wire(b)+b"\n"+raw
    need(len(message)<=69632,"NATIVE_HELPER_INPUT")
    with helper_process(op) as proc:
        buffers={"stdout":bytearray(),"stderr":bytearray()}
        limits={"stdout":8*1024*1024,"stderr":65536}
        remaining=memoryview(message);deadline=time.monotonic()+180
        try:
            with selectors.DefaultSelector() as sel:
                for key in buffers:
                    stream=getattr(proc,key);os.set_blocking(stream.fileno(),False)
                    sel.register(stream,selectors.EVENT_READ,key)
                os.set_blocking(proc.stdin.fileno(),False)
                sel.register(proc.stdin,selectors.EVENT_WRITE,"stdin")
                while sel.get_map():
                    left=deadline-time.monotonic();need(left>0,"NATIVE_HELPER_TIMEOUT")
                    for event,_ in sel.select(min(left,1)):
                        stream=event.fileobj;key=event.data
                        if key=="stdin":
                            try:n=os.write(stream.fileno(),remaining[:16384])
                            except BrokenPipeError:n=len(remaining)
                            except BlockingIOError:continue
                            remaining=remaining[n:]
                            if not remaining:sel.unregister(stream);stream.close()
                        else:
                            try:block=os.read(stream.fileno(),16384)
                            except BlockingIOError:continue
                            if not block:sel.unregister(stream);continue
                            buffers[key].extend(block)
                            need(len(buffers[key])<=limits[key],"NATIVE_HELPER_OUTPUT_LIMIT")
            need(proc.wait(timeout=5)==0,"NATIVE_HELPER_FAILED")
        except BaseException:proc.kill();proc.wait();raise
    result=json.loads(buffers["stdout"])
    if op=="candidate" and type(result) is dict and set(result)=={"error"}:
        code=result["error"]
        need(type(code) is str and code in profile.CANDIDATE_ERRORS,"NATIVE_HELPER_FAILED")
        raise ValueError(code)
    return result


def check_active(b):
    need(helper("check",b)=={"active":True},"NATIVE_OWNER_REVOKED")


def issue_number(preparation):
    branch=preparation["work_branch"]
    m=re.fullmatch(r"pilot/work-task-issue-([1-9][0-9]{0,6})(?:-[0-9]{8})?",branch)
    need(m is not None,"NATIVE_PREPARED_PIN")
    number=m[1]
    expected=sha(("jocontrol-work-issue-v1:"+REPO+":"+number).encode("ascii"))[:32]
    need(preparation["request_id"]==expected,"NATIVE_PREPARED_PIN")
    return number


def git_hash(kind,raw):
    return hashlib.sha1(kind.encode()+b" "+str(len(raw)).encode()+b"\0"+raw).hexdigest()


def source_tree(entries):
    # Same Git object format as the existing source-capsule verifier.
    root={}
    for item in entries:
        parts=item["path"].split("/")
        node=root
        for part in parts[:-1]:
            node=node.setdefault(part,{})
            need(type(node) is dict,"NATIVE_ARCHIVE_TREE")
        need(parts[-1] not in node,"NATIVE_ARCHIVE_TREE")
        node[parts[-1]]=(item["mode"],item["blob"])
    def digest(node):
        data=bytearray()
        for name,value in sorted(node.items(),key=lambda x:x[0]+("/" if type(x[1]) is dict else "")):
            mode,blob=("40000",digest(value)) if type(value) is dict else value
            data.extend(mode.encode()+b" "+name.encode()+b"\0"+bytes.fromhex(blob))
        return git_hash("tree",bytes(data))
    return digest(root)


def valid_source_path(name):
    return (type(name) is str and 0<len(name)<=512 and SAFE_PATH.fullmatch(name)
            and len(name.split("/"))<=32
            and all(part not in ("",".","..",".git") for part in name.split("/")))


def validate_source_capsule(raw,request):
    """Independent root-side byte/tree check before any staging or claim.

    Only the approved base tree plus a single bounded task marker is allowed.
    No repository code is imported or executed by root. ZIP metadata is
    bounded before decompression; the archive's embedded launcher is data.
    """
    need(type(raw) is bytes and 0<len(raw)<=ARCHIVE_LIMIT
         and sha(raw)==request["archive_sha256"],"NATIVE_ARCHIVE_PIN")
    marker="docs/work-pilot/issue-"+issue_number(request["preparation"])+".md"
    def unique(pairs):
        value=dict(pairs)
        need(len(value)==len(pairs),"NATIVE_ARCHIVE_MANIFEST")
        return value
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        infos=z.infolist();names=[x.filename for x in infos]
        need(0<len(names)<=1500 and len(names)==len(set(names))
             and all(valid_source_path(n) for n in names)
             and sum(x.file_size for x in infos)<=ARCHIVE_LIMIT
             and all(not x.flag_bits&1 and not x.is_dir() and stat.S_ISREG(x.external_attr>>16)
                 and x.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED) for x in infos),
             "NATIVE_ARCHIVE_MEMBERS")
        m=json.loads(z.read("manifest.json"),object_pairs_hook=unique)
        need(type(m) is dict and set(m)=={"schema","repository","head","tree","files"}
             and m["schema"]=="jotasks-work-source-capsule-v1" and m["repository"]==REPO
             and m["head"]==request["preparation"]["expected_head_sha"]
             and m["tree"]==request["tree"] and type(m["files"]) is list
             and 0<len(m["files"])<=1498,"NATIVE_ARCHIVE_MANIFEST")
        paths=[]
        for item in m["files"]:
            need(type(item) is dict and set(item)=={"path","mode","size","sha256","blob"}
                 and valid_source_path(item["path"]) and item["mode"] in ("100644","100755")
                 and type(item["size"]) is int and 0<=item["size"]<=ARCHIVE_LIMIT
                 and type(item["sha256"]) is str and HEX64.fullmatch(item["sha256"])
                 and type(item["blob"]) is str and HEX40.fullmatch(item["blob"]),
                 "NATIVE_ARCHIVE_MANIFEST")
            paths.append(item["path"])
        need(paths==sorted(set(paths)) and set(names)=={"manifest.json","work_source_preflight.py"}|
             {"source/"+p for p in paths},"NATIVE_ARCHIVE_MEMBERS")
        selected=[x for x in m["files"] if x["path"]==marker]
        need(len(selected)==1 and selected[0]["mode"]=="100644"
             and 0<selected[0]["size"]<=4096 and selected[0]["sha256"]==request["task_sha256"]
             and source_tree(m["files"])==request["tree"]
             and source_tree([x for x in m["files"] if x["path"]!=marker])==BASE_TREE,
             "NATIVE_ARCHIVE_BASE_TREE")
        need(set(profile.CORE)|{request["preparation"]["allowed_test_file"]}<=set(paths),
             "NATIVE_ARCHIVE_BASE_TREE")
        for item in m["files"]:
            data=z.read("source/"+item["path"])
            need(len(data)==item["size"] and sha(data)==item["sha256"]
                 and git_hash("blob",data)==item["blob"],"NATIVE_SOURCE_BYTES")
        need(sha(z.read("work_source_preflight.py"))==request["launcher_sha256"]
             and z.read("source/"+request["preparation"]["allowed_test_file"])==request["original"].encode(),
             "NATIVE_ARCHIVE_PIN")


def validate_prepared(b,prepared):
    need(type(prepared) is dict and set(prepared)=={"request","archive","predecessor"},"NATIVE_PREPARED_SCHEMA")
    r=prepared["request"];p=r["preparation"]
    need(type(r["prompt"]) is str and 0<len(r["prompt"].encode())<=120*1024
         and r["input_sha256"]==sha(r["prompt"].encode())
         and r["execution_authorized"] is False and r["provider_dispatch"]=="NONE"
         and r["request_sha256"]==sha(wire({k:v for k,v in r.items() if k!="request_sha256"})),
         "NATIVE_PREPARED_DIGEST")
    allowed=p["allowed_test_file"]
    need(r["request_sha256"]==b["request_sha256"] and p["request_id"]==b["request_id"]
         and type(p["work_pr"]) is int and 1<=p["work_pr"]<=9999999
         and type(p["expected_head_sha"]) is str and HEX40.fullmatch(p["expected_head_sha"])
         and p["expected_head_sha"]!=BASE and p["base_sha"]==BASE and p["repository"]==REPO
         and p["target_branch"]==TARGET and p["test_profile"]=="jotasks-stdlib-simulated"
         and type(p["scope_sha256"]) is str and HEX64.fullmatch(p["scope_sha256"])
         and p["claim_branch"]=="pilot/work-claim-"+b["request_id"]
         and p["execution_authorized"] is False and p["provider_dispatch"]=="NONE"
         and type(r["tree"]) is str and HEX40.fullmatch(r["tree"])
         and all(type(r[k]) is str and HEX64.fullmatch(r[k]) for k in ("archive_sha256","task_sha256","launcher_sha256"))
         and allowed in profile.TASKS and r["class"]==profile.TASKS[allowed]["class"]
         and r["baseline_tests"]==profile.TASKS[allowed]["baseline"],
         "NATIVE_PREPARED_PIN")
    issue_number(p)
    raw=base64.b64decode(prepared["archive"],validate=True)
    validate_source_capsule(raw,r)
    prior=prepared["predecessor"]
    if b["index"]==0:need(prior is None,"NATIVE_PREDECESSOR_CLAIM")
    else:
        validate(prior)
        need(prior["index"]==b["index"]-1 and prior["parent_id"]==b["parent_id"]
             and prior["approval_id"]==b["approval_id"] and prior["request_id"]!=b["request_id"],
             "NATIVE_PREDECESSOR_CLAIM")
    return r,raw,prior


def root_file(path,raw,mode=0o444):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
    with os.fdopen(fd,"wb") as f:f.write(raw);os.fchmod(f.fileno(),mode)


def trusted_source(path,limit=256*1024):
    path=Path(path).resolve(strict=True)
    need(path.is_relative_to(INSTALL) or path.is_relative_to(Path("/opt/jotasks-managed/releases")),
         "NATIVE_TRUSTED_SOURCE_PATH")
    s=path.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&0o022
         and s.st_size<=limit,"NATIVE_TRUSTED_SOURCE_CUSTODY")
    return path.read_bytes()


def binary_cache(b):
    """One exact immutable disk cache; never load the 377 MB ELF into RAM."""
    folder=STATE/"native-binary"
    folder.mkdir(mode=0o700,exist_ok=True);protected(folder,0o077)
    path=folder/"agy"
    def verified(p):
        s=p.lstat()
        need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1
             and s.st_size==SIZE and stat.S_IMODE(s.st_mode)==0o555,"NATIVE_BINARY_CUSTODY")
        with p.open("rb") as f:need(hashlib.file_digest(f,"sha256").hexdigest()==PIN,"NATIVE_BINARY_PIN")
    if path.exists() or path.is_symlink():
        verified(path);return path
    pending=folder/"agy.pending"
    fd=os.open(pending,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o555)
    try:
        with os.fdopen(fd,"wb") as out,helper_process("binary") as proc:
            try:
                proc.stdin.write(wire(b)+b"\n");proc.stdin.close()
                deadline=time.monotonic()+120
                size=0;errors=0
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout,selectors.EVENT_READ,"binary")
                    sel.register(proc.stderr,selectors.EVENT_READ,"stderr")
                    while sel.get_map():
                        left=deadline-time.monotonic();need(left>0,"NATIVE_BINARY_TIMEOUT")
                        for event,_ in sel.select(min(left,1)):
                            chunk=os.read(event.fileobj.fileno(),1024*1024)
                            if not chunk:sel.unregister(event.fileobj);continue
                            if event.data=="binary":
                                size+=len(chunk);need(size<=SIZE,"NATIVE_BINARY_SIZE_LIMIT")
                                out.write(chunk)
                            else:
                                errors+=len(chunk);need(errors<=65536,"NATIVE_BINARY_ERROR_LIMIT")
                need(proc.wait(timeout=5)==0 and size==SIZE,"NATIVE_BINARY_READ")
            except BaseException:proc.kill();proc.wait();raise
            out.flush();os.fchmod(out.fileno(),0o555);os.fsync(out.fileno())
        verified(pending);os.rename(pending,path);sync_dir(folder)
    finally:
        if pending.exists():pending.unlink()
    return path


def state_identity():
    # Fixed local provider directory; no caller-supplied state path.
    for p in reversed((PROVIDER,*PROVIDER.parents)):
        s=p.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid in (0,1000) and not s.st_mode&0o002,
             "NATIVE_STATE_PARENT")
    s=PROVIDER.lstat()
    need(s.st_uid==1000 and stat.S_IMODE(s.st_mode)==0o700,"NATIVE_STATE_CUSTODY")
    return s.st_dev,s.st_ino


def extract_pinned(raw,stage,request):
    need(sha(raw)==request["archive_sha256"],"NATIVE_ARCHIVE_CHANGED")
    source=stage/"source";source.mkdir(mode=0o755)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        manifest=json.loads(z.read("manifest.json"))
        need(manifest["head"]==request["preparation"]["expected_head_sha"]
             and manifest["tree"]==request["tree"],"NATIVE_ARCHIVE_TREE")
        total=0
        for item in manifest["files"]:
            name=item["path"]
            need(type(name) is str and SAFE_PATH.fullmatch(name) and not name.startswith("/")
                 and all(x not in ("",".","..",".git") for x in name.split("/")),
                 "NATIVE_SOURCE_PATH")
            data=z.read("source/"+name);total+=len(data)
            need(total<=16*1024*1024 and len(data)==item["size"] and sha(data)==item["sha256"]
                 and item["mode"] in ("100644","100755"),"NATIVE_SOURCE_BYTES")
            path=source/name
            path.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
            root_file(path,data,0o555 if item["mode"]=="100755" else 0o444)
    # The daemon's 0077 umask must not hide verified public files from
    # DynamicUser; no group/world writes are granted.
    for p in [source,*source.rglob("*")]:
        if p.is_dir():p.chmod(0o755)


def codex_identity():
    # The binary is already installed in the root-controlled verified release.
    # No credential content is read by this root process; verify only custody.
    for p in (profile.CODEX,*profile.CODEX.parents):
        s=p.lstat()
        need(s.st_uid==0 and not s.st_mode&0o022 and
             (stat.S_ISREG(s.st_mode) and s.st_nlink==1 if p==profile.CODEX
              else stat.S_ISDIR(s.st_mode)),"NATIVE_CODEX_PREFLIGHT")
    with profile.CODEX.open("rb") as f:
        need(hashlib.file_digest(f,"sha256").hexdigest()==profile.CODEX_SHA256,"NATIVE_CODEX_PREFLIGHT")
    for p in profile.CODEX_AUTH.parents:
        s=p.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid in (0,1000) and not s.st_mode&0o022,
             "NATIVE_CODEX_AUTH_REQUIRED")
    s=profile.CODEX_AUTH.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==1000 and s.st_nlink==1
         and stat.S_IMODE(s.st_mode)==0o600 and 0<s.st_size<=1024*1024,
         "NATIVE_CODEX_AUTH_REQUIRED")
    return s.st_dev,s.st_ino


def copilot_identity():
    # A dedicated credential file is bound read-only. Only root-owned,
    # exact pinned provider executable files are accepted.
    for p in (profile.COPILOT,*profile.COPILOT.parents):
        s=p.lstat()
        need(s.st_uid==0 and not s.st_mode&0o022 and
             (stat.S_ISREG(s.st_mode) and s.st_nlink==1 if p==profile.COPILOT
              else stat.S_ISDIR(s.st_mode)),"NATIVE_COPILOT_UNCONFIRMED")
    with profile.COPILOT.open("rb") as f:
        need(hashlib.file_digest(f,"sha256").hexdigest()==profile.COPILOT_SHA256,"NATIVE_COPILOT_UNCONFIRMED")
    for p in profile.COPILOT_AUTH.parents:
        s=p.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid in (0,1000) and not s.st_mode&0o022,
             "NATIVE_COPILOT_UNCONFIRMED")
    s=profile.COPILOT_AUTH.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==1000 and s.st_nlink==1
         and stat.S_IMODE(s.st_mode)==0o600 and 0<s.st_size<=1024*1024,
         "NATIVE_COPILOT_UNCONFIRMED")
    parent=profile.COPILOT_AUTH.parent.lstat()
    need(parent.st_uid==1000 and stat.S_IMODE(parent.st_mode)==0o700,"NATIVE_COPILOT_UNCONFIRMED")
    return s.st_dev,s.st_ino


def mistral_identity():
    for p in (profile.MISTRAL_RUNTIME,*profile.MISTRAL_RUNTIME.parents):
        s=p.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,
             "NATIVE_MISTRAL_UNCONFIRMED")
    need(profile.mistral_tree_digest(profile.MISTRAL_RUNTIME,owner=0)==profile.MISTRAL_RUNTIME_SHA256,
         "NATIVE_MISTRAL_UNCONFIRMED")
    need(Path("/usr/bin/python3").resolve()==profile.MISTRAL_PYTHON,"NATIVE_MISTRAL_UNCONFIRMED")
    with profile.MISTRAL_PYTHON.open("rb") as f:
        need(hashlib.file_digest(f,"sha256").hexdigest()==profile.MISTRAL_PYTHON_SHA256,
             "NATIVE_MISTRAL_UNCONFIRMED")
    for p in profile.MISTRAL_STATE.parents:
        s=p.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid in (0,1000) and not s.st_mode&0o022,
             "NATIVE_MISTRAL_UNCONFIRMED")
    return profile.mistral_state_identity(profile.MISTRAL_STATE,owner=1000)


def stage_payload(plan,request,archive,*,candidate=None,mutation=None,provider_identity=None):
    stage=Path(plan["stage"]);root=Path(plan["root"])
    protected(ROOT);stage.mkdir(mode=0o755);stage.chmod(0o755)
    root.mkdir(mode=0o755);root.chmod(0o755)
    for name in plan["directories"]:
        p=root/name;p.mkdir(parents=True,exist_ok=True,mode=0o755)
    for p in root.rglob("*"):
        if p.is_dir():p.chmod(0o755)
    for name,target in (("bin","usr/bin"),("sbin","usr/sbin"),("lib","usr/lib"),("lib64","usr/lib64")):
        (root/name).symlink_to(target)
    for name in plan["placeholders"]:root_file(root/name,b"")
    payload=root/"payload"
    root_file(payload/"sentinel",b"synthetic sentinel\n")
    root_file(payload/"native-worker.py",trusted_source(INSTALL/"native_systemd_worker.py"))
    root_file(payload/"native_systemd.py",trusted_source(INSTALL/"native_systemd.py"))
    op=plan["request"]["operation"]
    outer={k:os.readlink("/proc/self/ns/"+k) for k in ("mnt","net","pid")}
    root_file(payload/"operation.json",wire({"operation":plan["request"],"outer":outer,
        "provider_request":request if op=="native-generate" else None,
        "provider_request_sha256":request["request_sha256"] if op=="native-generate" else None,
        "provider_state_identity":list(provider_identity) if op=="native-generate" else None}))
    if op.startswith("native-"):
        if op=="native-generate" and request.get("provider")=="codex":
            for name in ("codex_appserver.py","codex_native.py","ai_software.py"):
                root_file(payload/name,trusted_source(OWNER/name))
            root_file(payload/"codex",b"")
            root_file(payload/"codex-auth.json",b"")
        elif op=="native-generate" and request.get("provider")=="copilot":
            root_file(payload/"copilot_proposal.py",trusted_source(OWNER/"copilot_proposal.py"))
            root_file(payload/"copilot",b"")
            root_file(payload/"copilot-auth.json",b"")
        elif op=="native-generate" and request.get("provider")=="mistral":
            root_file(payload/"mistral_proposal.py",trusted_source(OWNER/"mistral_proposal.py"))
            (payload/"vibe-runtime").mkdir(mode=0o755)
            (payload/"vibe-runtime").chmod(0o755)
        else:
            root_file(payload/"bounded_capture.py",trusted_source(OWNER/"ops/local_ai/bounded_capture.py"))
        directory=stage/"egress";directory.mkdir(mode=0o700);os.chown(directory,1000,1000)
    else:
        extract_pinned(archive,stage,request)
        # Extract the literal DRIVER from the immutable approved launcher
        # without executing archive code as root.
        import ast
        launcher=trusted_source(OWNER/"ops/work_pilot/work_source_preflight.py")
        need(sha(launcher)==request["launcher_sha256"],"NATIVE_LAUNCHER_PIN")
        tree=ast.parse(launcher)
        assignments=[n.value for n in tree.body if isinstance(n,ast.Assign)
                     and any(isinstance(t,ast.Name) and t.id=="DRIVER" for t in n.targets)]
        need(len(assignments)==1 and isinstance(assignments[0],ast.Constant)
             and type(assignments[0].value) is str,"NATIVE_DRIVER_LITERAL")
        root_file(payload/"baseline-driver.py",assignments[0].value.encode())
        if candidate is not None:root_file(stage/"candidate.py",candidate)
        if mutation is not None:root_file(stage/"mutation.py",mutation)


@contextmanager
def relay(stage, *, provider="gemini"):
    with helper_process({"codex":"relay-codex","copilot":"relay-copilot","mistral":"relay-mistral","gemini":"relay"}[provider]) as proc:
        try:
            proc.stdin.write((str(stage/"egress")+"\n").encode());proc.stdin.flush()
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout,selectors.EVENT_READ)
                need(bool(sel.select(10)),"NATIVE_RELAY_TIMEOUT")
                need(proc.stdout.readline(128)==b"RELAY_READY\n","NATIVE_RELAY_START")
            yield
        finally:
            proc.stdin.close()
            try:proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)


def capture(cmd,seconds):
    """Private, bounded pipe capture; no model stdout/stderr in the journal."""
    with subprocess.Popen(cmd,env=ROOT_ENV,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
        data={"stdout":bytearray(),"stderr":bytearray()}
        deadline=time.monotonic()+seconds
        try:
            with selectors.DefaultSelector() as sel:
                for key in data:sel.register(getattr(proc,key),selectors.EVENT_READ,key)
                while sel.get_map():
                    remaining=deadline-time.monotonic();need(remaining>0,"NATIVE_UNIT_TIMEOUT")
                    for event,_ in sel.select(min(remaining,1)):
                        block=os.read(event.fileobj.fileno(),16384)
                        if not block:sel.unregister(event.fileobj);continue
                        data[event.data].extend(block)
                        need(len(data[event.data])<=256*1024,"NATIVE_UNIT_OUTPUT_LIMIT")
            rc=proc.wait(timeout=5)
        except BaseException:proc.kill();proc.wait();raise
    return rc,bytes(data["stdout"]),bytes(data["stderr"])


def offline_result(rc,out,err,op,count,should_pass):
    need(rc==0,"NATIVE_OFFLINE_UNIT_FAILED")
    lines=out.decode("utf-8").splitlines()
    need("SYSTEMD_DIRECT_ISOLATION_PASS" in lines and "ISOLATION_PASS" in lines
         and len(lines)>=2 and lines[-1].startswith("SYSTEMD_OFFLINE_RESULT "),
         "NATIVE_OFFLINE_ISOLATION")
    marker=json.loads(lines[-1].split(" ",1)[1]);proof=json.loads(lines[-2])
    expected_rc=0 if should_pass else 1
    need(marker=={"operation":op,"returncode":expected_rc,"count":count}
         and type(proof) is dict and set(proof)=={"tests","failures","errors","skipped","successful"}
         and proof["tests"]==count and proof["skipped"]==0 and proof["successful"] is should_pass
         and all(type(proof[k]) is int for k in ("tests","skipped"))
         and (should_pass is True or op=="regression")
         and profile.valid_failure_counts(proof["failures"],proof["errors"],should_pass),
         "NATIVE_OFFLINE_EVIDENCE")
    return {"tests":count,"stdout_sha256":sha(out),"stderr_sha256":sha(err),
            "passed":should_pass,"failures":proof["failures"],"errors":proof["errors"]}


def one(b,phase,op,request,archive,*,candidate=None,methods=(),mutation_name="",mutation=None):
    check_active(b)
    rid=stage_id(b,phase)
    if op=="native-generate":
        v=profile.build_request(rid,op)
    else:
        need(b["schema"]==SCHEMA,"NATIVE_PLAN_REQUEST")
        file=request["preparation"]["allowed_test_file"];count=request["baseline_tests"]
        v=profile.build_request(rid,op,test_file=file,
            count=count if op=="baseline" else count+len(methods) if op=="candidate" else len(methods),
            methods=methods,mutation=mutation_name)
    provider=request.get("provider","gemini") if op=="native-generate" else "gemini"
    plan=profile.descriptor(v,isolation.common,provider=provider);stage=Path(plan["stage"])
    try:
        identity_fn={"codex":codex_identity,"copilot":copilot_identity,"mistral":mistral_identity,"gemini":state_identity}[provider]
        identity=identity_fn() if op=="native-generate" else None
        stage_payload(plan,request,archive,candidate=candidate,mutation=mutation,
                      provider_identity=identity)
        if op=="native-generate" and provider=="gemini":
            binary=binary_cache(b)
            need(binary==profile.BINARY and
                 str(binary)+":/payload/agy" in plan["properties"]["BindReadOnlyPaths"].split(),
                 "NATIVE_BINARY_MOUNT")
        cmd=["/usr/bin/systemd-run","--system","--no-ask-password","--quiet","--collect","--wait","--pipe",
             "--unit="+plan["unit"]]
        cmd += ["--property="+k+"="+v for k,v in plan["properties"].items()]
        cmd += list(plan["argv"])
        if op=="native-generate":
            with relay(stage,provider=provider):
                check_active(b);need(identity_fn()==identity,"NATIVE_STATE_CHANGED")
                result=capture(cmd,920)
            need(identity_fn()==identity,"NATIVE_STATE_CHANGED")
        else:result=capture(cmd,200)
        check_active(b)
        return result
    finally:
        stop_stage(rid)


def decomposition_exit_reason(raw,stderr):
    # Private bounded pipes only. Never return raw text or persist it.
    # These are observed error-message categories, not proof of account
    # state, remaining quota, or the underlying cause.
    data=(raw+b"\n"+stderr).lower()
    categories=[]
    for category,patterns in (
        ("QUOTA",(b"resource_exhausted",b"rate_limit_exceeded",b"quota exceeded",b"rate limit exceeded",b"too many requests")),
        ("AUTH",(b"unauthenticated",b"authentication required",b"invalid_grant",b"login required")),
        ("NETWORK",(b"econnreset",b"econnrefused",b"enotfound",b"network error",b"connection timed out")),
    ):
        if any(marker in data for marker in patterns):categories.append(category)
    return "NATIVE_DECOMPOSITION_EXIT_"+(categories[0] if len(categories)==1 else "OTHER")


def model_answer(b,rc,out,err,*,decomposition=False,provider="gemini"):
    try:lines=out.decode("utf-8").splitlines()
    except UnicodeError:raise ValueError("NATIVE_MODEL_RESULT_FORMAT") from None
    if rc!=0 and "SYSTEMD_DIRECT_ISOLATION_PASS" in lines and lines[-1].startswith("NATIVE_CAPTURE_FAILURE "):
        reason=lines[-1].split(" ",1)[1]
        if decomposition and provider=="codex":
            if reason=="NATIVE_CODEX_AUTH_REQUIRED":
                raise ValueError("NATIVE_DECOMPOSITION_EXIT_AUTH")
            if reason=="NATIVE_CODEX_TURN_FAILED":
                raise ValueError("NATIVE_DECOMPOSITION_EXIT_OTHER")
        if reason in ("NATIVE_COPILOT_UNCONFIRMED","NATIVE_MISTRAL_UNCONFIRMED","NATIVE_PROJECT_CAPTURE_TIMEOUT","NATIVE_PROJECT_CAPTURE_OUTPUT_LIMIT",
                      "NATIVE_CODEX_PREFLIGHT","NATIVE_CODEX_PROTOCOL_FAILED","NATIVE_CODEX_AUTH_REQUIRED",
                      "NATIVE_CODEX_TURN_FAILED","NATIVE_CODEX_TIMEOUT"):
            raise ValueError(reason)
    need(rc==0 and "SYSTEMD_DIRECT_ISOLATION_PASS" in lines
         and lines[-1].startswith("NATIVE_RESULT "),"NATIVE_MODEL_UNCONFIRMED")
    try:
        answer=json.loads(lines[-1].split(" ",1)[1])
        need(type(answer) is dict and set(answer)=={"request_sha256","returncode","stdout","stderr"}
             and answer["request_sha256"]==b["request_sha256"]
             and type(answer["returncode"]) is int,"NATIVE_MODEL_BINDING")
        raw=base64.b64decode(answer["stdout"],validate=True)
        stderr=base64.b64decode(answer["stderr"],validate=True)
    except (json.JSONDecodeError,binascii.Error,TypeError,UnicodeError,KeyError):
        raise ValueError("NATIVE_MODEL_RESULT_FORMAT") from None
    if decomposition and answer["returncode"]!=0:
        need(len(raw)<=65536 and len(stderr)<=65536,"NATIVE_MODEL_RESULT_FORMAT")
        raise ValueError(decomposition_exit_reason(raw,stderr))
    need(answer["returncode"]==0,"NATIVE_MODEL_EXIT_NONZERO")
    need(not stderr,"NATIVE_MODEL_STDERR_PRESENT")
    need(0<len(raw)<=65536,"NATIVE_MODEL_RESPONSE")
    return answer,raw


def run_plan(b):
    # Same native unit, fixed CLI, state directory, egress, peer and durable
    # claims as a development turn, but no source or code/test execution.
    need(b["schema"]==profile.PLAN_SCHEMA,"NATIVE_PLAN_REQUEST")
    prepared=helper("prepare",b)
    need(type(prepared) is dict and set(prepared)=={"request"},"NATIVE_PLAN_REQUEST")
    request=prepared["request"]
    expected=(profile.planning_request(request["goal"],b["request_id"])
              if request.get("schema")==profile.PLAN_REQUEST else
              profile.project_request(request["project"],request["goal"],request["base"],
                                      request["index"],b["request_id"],request["context"],
                                      provider=request.get("provider","gemini")))
    need(request==expected and request["request_sha256"]==b["request_sha256"],"NATIVE_PLAN_REQUEST")
    path=claim_path(b);state={"binding":b,"phase":"CLAIMED"}
    write_claim(path,state,create=True)
    try:
        decomposition=(request.get("schema")==profile.PROJECT_REQUEST and request.get("index")==2)
        answer,raw=model_answer(b,*one(b,"native-generate","native-generate",request,b""),
                                decomposition=decomposition,provider=request.get("provider","gemini"))
        check_active(b)
        result={"binding":b,"stdout":answer["stdout"],"returncode":0,"output_sha256":sha(raw)}
        if request.get("provider") in ("codex","copilot","mistral"):result["provider"]=request["provider"]
        write_claim(path,state|{"phase":"COMPLETE_CLEANED"})
        return result
    except BaseException as exc:
        try:
            stop_stage(stage_id(b,"native-generate"))
            write_claim(path,state|{"phase":"FAILED_CLEANED"})
        except BaseException:
            write_claim(path,state|{"phase":"CLEANUP_PENDING"})
            # Never signal a confirmed exit if cleanup could not be proven.
            raise ValueError("NATIVE_ROOT_TURN_UNCONFIRMED") from None
        if type(exc) is ValueError and str(exc) in profile.DECOMPOSITION_EXIT_ERRORS:
            check_active(b)
            idle()
        raise


def run(b):
    """One claimed turn, baseline + model + exact candidate + four witnesses."""
    validate(b)
    idle()
    if b["schema"]==profile.PLAN_SCHEMA:return run_plan(b)
    # Admission and exact source reconstruction occur before any privileged
    # stage or model turn. Claim is durable before the first service launch.
    request,archive,prior=validate_prepared(b,helper("prepare",b))
    path=claim_path(b);state={"binding":b,"phase":"CLAIMED"}
    if b["index"]>0:
        previous=read_claim(claim_path(prior))
        need(previous["phase"]=="COMPLETE_CLEANED" and previous["binding"]==prior,
             "NATIVE_PREDECESSOR_CLAIM")
    write_claim(path,state,create=True)
    try:
        baseline=offline_result(*one(b,"baseline","baseline",request,archive),
                                "baseline",request["baseline_tests"],True)
        rc,out,err=one(b,"native-generate","native-generate",request,archive)
        answer,raw=model_answer(b,rc,out,err)
        reviewed=helper("candidate",b,raw)
        candidate=reviewed["candidate"];methods=reviewed["methods"]
        data=candidate["content"].encode()
        p=request["preparation"]
        need(candidate["request_sha256"]==b["request_sha256"]
             and candidate["path"]==p["allowed_test_file"]
             and candidate["source_sha256"]==sha(data) and candidate["output_sha256"]==sha(raw)
             and 0<len(data)<=1024*1024 and 1<=len(methods)<=8
             and all(type(m) is str and m.startswith(profile.TASKS[candidate["path"]]["class"]+".")
                     for m in methods),"NATIVE_CANDIDATE_PIN")
        functional=offline_result(*one(b,"candidate","candidate",request,archive,candidate=data,methods=methods),
            "candidate",request["baseline_tests"]+len(methods),True)
        normal=offline_result(*one(b,"normal","regression",request,archive,candidate=data,methods=methods,
            mutation_name="normal"),"regression",len(methods),True)
        witnesses=[]
        names=profile.TASKS[candidate["path"]]["mutations"]
        need(set(reviewed["mutations"])==set(names),"NATIVE_MUTATION_SET")
        for i,name in enumerate(names):
            changed=reviewed["mutations"][name].encode()
            need(0<len(changed)<=1024*1024,"NATIVE_MUTATION_SIZE")
            witness=offline_result(*one(b,"mutation-"+str(i),"regression",request,archive,candidate=data,
                methods=methods,mutation_name=name,mutation=changed),"regression",len(methods),False)
            witnesses.append({"defect":name,**witness})
        check_active(b)
        result={"binding":b,"stdout":answer["stdout"],"returncode":0,
                "source_sha256":sha(data),"output_sha256":sha(raw),"baseline":baseline,"functional":functional,
                "semantic":{"normal":normal,"witnesses":witnesses,"source_sha256":sha(data)}}
        write_claim(path,state|{"phase":"COMPLETE_CLEANED"})
        return result
    except BaseException:
        try:
            for phase in PHASES:stop_stage(stage_id(b,phase))
            write_claim(path,state|{"phase":"FAILED_CLEANED"})
        except BaseException:
            write_claim(path,state|{"phase":"CLEANUP_PENDING"})
        raise
