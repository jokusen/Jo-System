"""Data-only intake and private scratch materialization for update rehearsal.

No production entry point, grant, service or installation. In particular,
materialization refuses root. A verified byte snapshot is not authority.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile

from ops.runner import review_managed_update as review
from managed_update_policy import canonical, EVIDENCE_FIELDS
from project_signed_review import encode

MANIFEST_FIELDS = frozenset(("schema","head","upgrade_from_managed","previous_owner_head",
    "previous_owner_tree_sha256","target_pr_number","target_pr_base_sha",
    "previous_release_sha256","profile","profile_sha256","files","hardware_action"))
need = review.need


@dataclass(frozen=True)
class Snapshot:
    manifest: bytes
    payload: tuple
    evidence: bytes

    @property
    def content_digest(self):
        return review.digest(self.manifest)


def manifest_data(m):
    return {k:v for k,v in m.items() if k != "files"} | {
        "files": {k:{"size":v["size"],"sha256":v["sha256"]} for k,v in m["files"].items()}}


CURRENT_FIELDS=EVIDENCE_FIELDS|{"release_decision"}


def decode_evidence(raw):
    # Current-release evidence and the old signed fixture remain distinct.
    # Neither schema can authorize an installation.
    need(type(raw) is bytes and 0<len(raw)<=4096,"SNAPSHOT_EVIDENCE")
    probe=json.loads(raw,object_pairs_hook=review.unique)
    need(type(probe) is dict,"SNAPSHOT_EVIDENCE")
    if probe.get("schema")=="jotasks-current-release-evidence-v1":
        e=canonical(raw,CURRENT_FIELDS)
        need(e["release_decision"]=="ATTENDED_REVIEW_REQUIRED"
             and e["base"]==e["previous_head"],"SNAPSHOT_EVIDENCE")
        return e
    e=canonical(raw,EVIDENCE_FIELDS)
    need(e["schema"]=="jotasks-managed-release-evidence-v1","SNAPSHOT_EVIDENCE")
    return e


def validate(snapshot):
    need(type(snapshot) is Snapshot and type(snapshot.manifest) is bytes
         and 0 < len(snapshot.manifest) <= review.MAX_FILE, "SNAPSHOT")
    m = json.loads(snapshot.manifest,object_pairs_hook=review.unique)
    need(type(m) is dict and set(m) == MANIFEST_FIELDS and encode(m) == snapshot.manifest
         and m["schema"] == "jotasks-managed-upgrade-v1"
         and m["upgrade_from_managed"] is True and m["hardware_action"] == "NONE",
         "SNAPSHOT_MANIFEST")
    e = decode_evidence(snapshot.evidence)
    need(e["package_content_sha256"] == snapshot.content_digest
         and e["target_head"] == m["head"] and e["previous_head"] == m["previous_owner_head"]
         and e["pr"] == m["target_pr_number"] and e["base"] == m["target_pr_base_sha"]
         and e["install_authorized"] is False and e["root_private_claims_verified"] is False
         and e["hardware_action"] == "NONE", "SNAPSHOT_EVIDENCE")
    files=m["files"]
    need(type(files) is dict and 0 < len(files) <= 2048
         and type(snapshot.payload) is tuple and len(snapshot.payload) == len(files),
         "SNAPSHOT_FILE_SET")
    names=[];total=0
    for name,raw in snapshot.payload:
        parts=review.relative(name)
        need((parts[0]=="owner" and len(parts)>1)
             or (len(parts)==2 and parts[0]=="root" and parts[1] in
                 (review.ROOT_FILES|review.NATIVE_ROOT_FILES))
             or name=="fixture.bundle", "SNAPSHOT_PATH")
        need(name in files and type(raw) is bytes and len(raw)<=review.MAX_FILE,
             "SNAPSHOT_FILE")
        meta=files[name]
        need(type(meta) is dict and set(meta)=={"size","sha256"}
             and type(meta["size"]) is int and meta["size"]==len(raw)
             and meta["sha256"]==review.digest(raw), "SNAPSHOT_DIGEST")
        total+=len(raw);need(total<=review.MAX_TOTAL,"SNAPSHOT_LIMIT")
        names.append(name)
    need(names==sorted(set(names)) and set(names)==set(files)
         and "fixture.bundle" in files
         and {n[5:] for n in names if n.startswith("root/")} in
             (review.ROOT_FILES,review.ROOT_FILES|review.NATIVE_ROOT_FILES),
         "SNAPSHOT_FILE_SET")
    return m


def freeze_package(package, owner, root, evidence_raw, *, installed_uid=0):
    """Use existing review and capture bounded exact bytes, not source paths.

    Caller evidence is not trusted authorization. This simply matches it to
    current package content. Repeat review after capturing the bytes.
    """
    package,owner,root=map(Path,(package,owner,root))
    report=review.review_package(package,owner,root,installed_uid=installed_uid)
    e=decode_evidence(evidence_raw)
    allowed=("PROVIDER_PATCH_CANDIDATE",)
    if e["schema"]=="jotasks-current-release-evidence-v1":
        allowed+=("WIDER_APPLICATION_REVIEW","SOURCE_LAYOUT_REVIEW")
    need(report["status"] in allowed
         and report["transaction_matches"] is True and not report["changed_root_files"]
         and report["package_content_sha256"]==e["package_content_sha256"]
         and report["previous_head"]==e["previous_head"]
         and report["target_head"]==e["target_head"]
         and report["changed_owner_files"]==e["changed_owner_files"],
         "INTAKE_REVIEW_MISMATCH")
    m=json.loads(review.read_regular(package/"manifest.json"),object_pairs_hook=review.unique)
    files=m["files"]
    need(type(files) is dict and 0<len(files)<=2048,"INTAKE_FILES")
    content=[]; total=0
    for name in sorted(files):
        path=review.under(package,"payload/"+name)
        raw=review.read_regular(path)
        total+=len(raw);need(total<=review.MAX_TOTAL,"INTAKE_LIMIT")
        content.append((name,raw))
    snapshot=Snapshot(encode(manifest_data(m)),tuple(content),evidence_raw)
    validate(snapshot)
    need(review.review_package(package,owner,root,installed_uid=installed_uid)==report,
         "INTAKE_CHANGED")
    return snapshot


@contextmanager
def scratch_payload(snapshot):
    """A fresh private directory for existing unprivileged rehearsal tests.

    No caller destination and no executable transaction is written. Do not
    use this same-UID scratch path as a protected production staging area.
    """
    need(os.geteuid()!=0,"SCRATCH_ONLY_NO_ROOT")
    m=validate(snapshot)
    with tempfile.TemporaryDirectory(prefix="jotasks-update-rehearsal-") as tmp:
        base=Path(tmp)
        # mkdir(parents=True) applies its requested mode only to the
        # final directory. Create every component privately, independently
        # of the caller's umask, inside the newly created private tree.
        payload_root=base/"payload"
        payload_root.mkdir(mode=0o700)
        for name,raw in snapshot.payload:
            path=payload_root/name
            parent=payload_root
            for part in path.relative_to(payload_root).parts[:-1]:
                parent=parent/part
                parent.mkdir(mode=0o700,exist_ok=True)
                need(parent.is_dir() and not parent.is_symlink()
                     and parent.stat().st_mode&0o077==0,"SCRATCH_DIRECTORY_MODE")
            with path.open("xb") as f:
                os.fchmod(f.fileno(),0o600)
                f.write(raw)
            m["files"][name]["source"]=str(path)
        need(review.tree(base/"payload",os.geteuid())[0]==
             {k:v["sha256"] for k,v in m["files"].items()},"SCRATCH_READBACK")
        need(encode(manifest_data(m))==snapshot.manifest,"SCRATCH_MANIFEST")
        yield m
