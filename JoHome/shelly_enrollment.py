# SPDX-License-Identifier: EUPL-1.2
"""Explicit local JoHome registry admission, not device provisioning.

The only persistent effect is adding a protected unassigned row to a private
registry. A short-lived session-specific proof binds the selected literal
address, the double-read reported identity and the exact prior registry bytes.
It is not device authentication. No device write or Cloud action is involved.
"""
from __future__ import annotations
import hashlib,hmac,json,os,re,secrets,time
from pathlib import Path
from JoHome import shelly_discovery as discovery
from JoHome.shelly_management import MAX_DEVICES,validate_registry,_label
from JoHome.shelly_inventory import _unique_pairs
from JoHome.shelly_relay import _invalid_constant
from JoPower.shelly_local import _address

_MAX=16*1024
_TTL=120
_PROOF=re.compile(r"([0-9]{1,14})\.([0-9a-f]{64})\Z")


def _candidate(raw,address):
    rows=validate_registry(json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant))
    ip=discovery._allowed_ip(address,discovery._scopes(rows))
    if len(rows)>=MAX_DEVICES or any(_address(r["address"])==(ip,80) for r in rows):
        raise ValueError("registry full or address already assigned")
    info=discovery._probe(ip)
    ident=info["device_id"]
    if info["generation"]<2 or not isinstance(ident,str) or any(r["device_id"].casefold()==ident.casefold() for r in rows):
        raise ValueError("not a new supported identity")
    return rows,ip,info


def _proof(key,raw,ip,info,expiry):
    body=json.dumps([expiry,hashlib.sha256(raw).hexdigest(),ip,info],sort_keys=True,separators=(",",":")).encode()
    return f"{expiry}."+hmac.digest(key,body,"sha256").hex()


def preview(raw,address,key):
    _,ip,info=_candidate(raw,address)
    expiry=int(time.monotonic())+_TTL
    return dict(state="candidate",address=ip,model=info["model"],generation=info["generation"],
                firmware=info["firmware"],proof=_proof(key,raw,ip,info,expiry),expires_in_seconds=_TTL,
                role="unassigned",control_enabled=False)


def register(path,raw,address,label,proof,key,read_current,session_lock,still_authorized):
    if not _label(label) or type(proof) is not str or len(proof)>80:
        raise ValueError("invalid selection")
    match=_PROOF.fullmatch(proof)
    if not match:raise ValueError("invalid proof")
    expiry=int(match[1]);now=time.monotonic()
    if not now<expiry<=now+_TTL:raise ValueError("expired proof")
    rows,ip,info=_candidate(raw,address)
    if not hmac.compare_digest(proof,_proof(key,raw,ip,info,expiry)):
        raise ValueError("stale or different selection")
    row=dict(label=label,address=ip,device_id=info["device_id"],role="unassigned")
    config={"version":1,"devices":[*rows,row]}
    validate_registry(config)
    replace_registry(path,raw,config,expiry,read_current,session_lock,still_authorized)
    return dict(state="registered",label=label,role="unassigned",control_enabled=False)


def replace_registry(path,raw,config,expiry,read_current,session_lock,still_authorized):
    """Reuse the owner-only registry commit for narrowly scoped admissions."""
    validate_registry(config)
    encoded=(json.dumps(config,ensure_ascii=False,indent=2)+"\n").encode()
    if len(encoded)>_MAX:raise ValueError("registry size")
    # The caller serializes all JoHome registry operations. Reject observed
    # external edits, and require an owner-controlled parent before replacement.
    # This is not a general CAS against uncooperative external writers.
    path=Path(path)
    directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    temp=None
    try:
        parent=os.fstat(directory)
        if parent.st_uid!=os.getuid() or parent.st_mode & 0o022:
            raise OSError("unsafe registry directory")
        # A unique name in the held directory avoids a changed parent path
        # redirecting the temporary file or atomic replacement.
        name=".shelly-registry-"+secrets.token_hex(16)
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
        temp=name
        with os.fdopen(fd,"wb") as f:
            os.fchmod(f.fileno(),0o600);f.write(encoded);f.flush();os.fsync(f.fileno())
        # Session revocation and the registry commit have one order. The
        # caller supplies its session lock and a lock-free predicate for the
        # captured session; do not hold this lock during device I/O.
        with session_lock:
            current=path.parent.lstat()
            if (current.st_dev,current.st_ino)!=(parent.st_dev,parent.st_ino) or read_current()!=raw or time.monotonic()>=expiry or not still_authorized():
                raise ValueError("registry or session changed")
            os.replace(temp,path.name,src_dir_fd=directory,dst_dir_fd=directory)
            temp=None
            os.fsync(directory)
    finally:
        try:
            if temp is not None:os.unlink(temp,dir_fd=directory)
        finally:os.close(directory)
