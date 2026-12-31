"""Durable review-retirement audit, not a production grant or updater.

One bounded append-only audit chain; no task DB, queue, service or signer.
A separately protected expected anchor is required. Never reconstruct
authority from an unanchored journal, even if all records look valid.
"""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat

import managed_update_policy as policy
import project_host_evidence as custody
import project_signed_review as crypto

ZERO = "0"*64
MAX_RECORDS = 4096
MAX_BYTES = 4096
SCHEMA = "jotasks-update-review-audit-v1"
FIELDS = frozenset(("schema","seq","previous","policy_id","generation","policy_digest",
                    "decision_digest","nonce","target_head","package_digest","boot","phase"))
FIXED_PATH = Path("/var/lib/jotasks-runner/upgrades/update-review-audit")
need = policy.need


@contextmanager
def _directory(path, uid, *, parent_boundary):
    path=Path(path);boundary=Path(parent_boundary)
    need(path.is_absolute() and boundary in (path,*path.parents)
         and ".." not in path.parts,"AUDIT_PATH")
    fd=os.open(boundary,custody.DIR_FLAGS)
    try:
        need(custody.directory_ok(os.fstat(fd),uid),"AUDIT_PARENT")
        for part in path.relative_to(boundary).parts:
            child=os.open(part,custody.DIR_FLAGS,dir_fd=fd)
            os.close(fd);fd=child
            need(custody.directory_ok(os.fstat(fd),uid),"AUDIT_PARENT")
        s=os.fstat(fd)
        need(stat.S_IMODE(s.st_mode)==0o700,"AUDIT_DIRECTORY_MODE")
        # No blocking wait or concurrent retirement.
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield fd
        need(os.path.samestat(s,path.lstat()),"AUDIT_DIRECTORY_CHANGED")
    finally:
        os.close(fd)


def _read(fd, name, uid):
    f=os.open(name,custody.FILE_FLAGS,dir_fd=fd)
    with os.fdopen(f,"rb") as stream:
        a=os.fstat(stream.fileno())
        need(stat.S_ISREG(a.st_mode) and a.st_uid==uid and a.st_nlink==1
             and stat.S_IMODE(a.st_mode)==0o400 and 0<a.st_size<=MAX_BYTES,
             "AUDIT_RECORD_METADATA")
        raw=stream.read(MAX_BYTES+1)
        b=os.fstat(stream.fileno())
        named=os.stat(name,dir_fd=fd,follow_symlinks=False)
        need(len(raw)==a.st_size and custody.identity(a)==custody.identity(b)
             ==custody.identity(named),"AUDIT_RECORD_CHANGED")
    return raw


def _validate(raw, seq, previous):
    r=policy.canonical(raw,FIELDS)
    need(r["schema"]==SCHEMA and type(r["seq"]) is int and r["seq"]==seq
         and r["previous"]==previous and r["phase"]=="RETIRED_REVIEW_ONLY"
         and policy.match(policy.HEX,r["policy_id"]) and policy.integer(r["generation"])
         and all(policy.match(policy.HEX,r[k]) for k in
                 ("policy_digest","decision_digest","nonce","package_digest"))
         and policy.match(policy.HEAD,r["target_head"]) and policy.match(policy.BOOT,r["boot"]),
         "AUDIT_CHAIN")
    return r


def _scan(fd, uid, expected):
    need(type(expected) is tuple and len(expected)==2
         and policy.integer(expected[0],0,MAX_RECORDS)
         and policy.match(policy.HEX,expected[1]),"AUDIT_ANCHOR")
    names=sorted(os.listdir(fd))
    need(len(names)<=MAX_RECORDS and names==[f"{i:08d}.json" for i in range(1,len(names)+1)],
         "AUDIT_RECORD_SET")
    rows=[];prev=ZERO
    unique={k:set() for k in ("nonce","decision_digest","target_head","package_digest")}
    generations={}
    for seq,name in enumerate(names,1):
        raw=_read(fd,name,uid)
        r=_validate(raw,seq,prev)
        for k,seen in unique.items():
            need(r[k] not in seen,"AUDIT_REPLAY")
            seen.add(r[k])
        p=r["policy_id"]; old=generations.get(p)
        if old is not None:
            need(r["generation"]>=old[0],"AUDIT_GENERATION")
            if r["generation"]==old[0]:
                need(r["policy_digest"]==old[1],"AUDIT_POLICY_DRIFT")
        generations[p]=(r["generation"],r["policy_digest"])
        rows.append(r);prev=crypto.digest(raw)
    need(sorted(os.listdir(fd))==names,"AUDIT_DIRECTORY_DRIFT")
    # Extra records after a crash, removed records and whole-tree rollback
    # are not silently accepted. Independent anchor custody is external.
    need((len(rows),prev)==expected,"AUDIT_ANCHOR_MISMATCH")
    return rows


def inspect_protected(expected):
    """Fixed root-only, read-only inspection; no provision or grant."""
    need(os.getuid()==os.geteuid()==0,"AUDIT_ROOT_REQUIRED")
    with _directory(FIXED_PATH,0,parent_boundary=Path("/")) as fd:
        rows=_scan(fd,0,expected)
        return {"records":len(rows),"anchor":expected[1],
                "install_authorized":False,"hardware_action":"NONE"}


def _retire(fd, uid, expected, policy_raw, evidence_raw, decision_raw, key, *,
            current, clock, boot, predecessor):
    """Internal signed *review-only* append under an already held lock.

    No installation authority. Production policy/anchor/signer provisioning
    and independent fresh observations are not supplied by this module.
    """
    rows=_scan(fd,uid,expected)
    now,mono=clock(); started=crypto.clock_sample()
    p,e,d=policy.verify(policy_raw,evidence_raw,decision_raw,key,now=now,mono=mono,
                        boot=boot,predecessor=predecessor)
    r=dict(schema=SCHEMA,seq=len(rows)+1,previous=expected[1],policy_id=p["policy_id"],
           generation=p["generation"],policy_digest=crypto.digest(policy_raw),
           decision_digest=crypto.digest(decision_raw),nonce=d["nonce"],
           target_head=e["target_head"],package_digest=e["package_content_sha256"],
           boot=boot,phase="RETIRED_REVIEW_ONLY")
    need(len(rows)<MAX_RECORDS,"AUDIT_FULL")
    same=[x for x in rows if x["policy_id"]==r["policy_id"]]
    need(len(same)<p["max_claims"],"POLICY_BUDGET")
    for x in rows:
        need(all(x[k]!=r[k] for k in ("nonce","decision_digest","target_head","package_digest")),
             "AUDIT_REPLAY")
    for x in same:
        need(r["generation"]>=x["generation"],"POLICY_GENERATION_REGRESSION")
        if r["generation"]==x["generation"]:
            need(r["policy_digest"]==x["policy_digest"],"POLICY_GENERATION_DRIFT")
    need(current()==(policy_raw,evidence_raw,boot,predecessor),"CURRENT_BINDING_CHANGED")
    later,later_mono=clock();ended=crypto.clock_sample()
    elapsed=tuple(b-a for a,b in zip(started,ended))
    need(min(elapsed)>=0 and abs(elapsed[0]-elapsed[1])<=2_000_000_000
         and later>=now and later_mono>=mono
         and abs((later-now)-(later_mono-mono))<=2,"VERIFICATION_CLOCK_CHANGED")
    advance=max((max(elapsed)+999_999_999)//1_000_000_000,later-now,later_mono-mono)
    policy.times(p["starts_at"],p["expires_at"],p["starts_boot"],p["expires_boot"],
                 now+advance,mono+advance,policy.MAX_POLICY_SECONDS)
    policy.times(d["issued_at"],d["expires_at"],d["issued_boot"],d["expires_boot"],
                 now+advance,mono+advance,policy.MAX_DECISION_SECONDS)
    raw=crypto.encode(r)
    _validate(raw,r["seq"],expected[1])
    need(len(raw)<=MAX_BYTES,"AUDIT_RECORD_SIZE")
    # Exclusive publication; a partial file after an interruption is kept as
    # evidence and blocks subsequent review. Never delete or overwrite it.
    name=f'{r["seq"]:08d}.json'
    f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,
              0o400,dir_fd=fd)
    with os.fdopen(f,"wb") as stream:
        os.fchmod(stream.fileno(),0o400)
        stream.write(raw);stream.flush();os.fsync(stream.fileno())
    os.fsync(fd)
    new=(r["seq"],crypto.digest(raw))
    _scan(fd,uid,new)
    # This is a proposed new anchor, not publication into protected custody.
    return {"result":"RETIRED_REVIEW_ONLY","new_anchor":new,
            "install_authorized":False,"root_action":"NONE","hardware_action":"NONE"}
