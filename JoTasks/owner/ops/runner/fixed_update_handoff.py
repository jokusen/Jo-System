"""Fixed managed-update handoff, data only; no live root entry point yet.

The installed transaction engine, independent release approval and resource
coordination must be provisioned outside a candidate's control before live
dispatch. This module can verify the exact real package and exercise the
existing transaction in its existing scratch harness; it never grants sudo,
installs a service or executes a supplied transaction script.
"""
import base64
import json
import os
from pathlib import Path

import managed_update_intake as intake
from project_signed_review import encode
from ops.runner import review_managed_update as review

MAX_WIRE = 48 * 1024 * 1024
SCHEMA = "jotasks-managed-update-packet-v1"
need = review.need


def packet(snapshot):
    """Serialize only validated bytes, never caller-selected source paths."""
    intake.validate(snapshot)
    b64 = lambda raw: base64.b64encode(raw).decode("ascii")
    raw = encode({"schema": SCHEMA, "manifest": b64(snapshot.manifest),
                  "evidence": b64(snapshot.evidence),
                  "payload": [[name, b64(data)] for name, data in snapshot.payload]})
    need(len(raw) <= MAX_WIRE, "UPDATE_PACKET_LIMIT")
    return raw


def decode(raw):
    need(type(raw) is bytes and 0 < len(raw) <= MAX_WIRE, "UPDATE_PACKET_LIMIT")
    value = json.loads(raw, object_pairs_hook=review.unique)
    need(type(value) is dict and set(value) == {"schema", "manifest", "evidence", "payload"}
         and value["schema"] == SCHEMA and type(value["payload"]) is list
         and 0 < len(value["payload"]) <= 2048, "UPDATE_PACKET_FIELDS")

    def bytes_field(v):
        need(type(v) is str and len(v) <= 2 * review.MAX_FILE, "UPDATE_PACKET_FIELD")
        return base64.b64decode(v, validate=True)

    entries = []
    total = 0
    for row in value["payload"]:
        need(type(row) is list and len(row) == 2, "UPDATE_PACKET_ENTRY")
        name, data = row
        review.relative(name)
        data = bytes_field(data)
        total += len(data)
        need(total <= review.MAX_TOTAL, "UPDATE_PACKET_LIMIT")
        entries.append((name, data))
    snapshot = intake.Snapshot(bytes_field(value["manifest"]), tuple(entries),
                               bytes_field(value["evidence"]))
    intake.validate(snapshot)
    need(packet(snapshot) == raw, "UPDATE_PACKET_ENCODING")
    return snapshot


def report_from_snapshot(snapshot, owner, root, *, installed_uid=0):
    """Rebuild the review from the frozen bytes, not a worker's report.

    This is still evidence, not authority. The installed source and runner
    are independently re-read; the existing root transaction will repeat
    its own protected-predecessor, claim, backup and rollback checks.
    """
    owner, root = Path(owner), Path(root)
    m = intake.validate(snapshot)
    e = intake.decode_evidence(snapshot.evidence)
    need(e["schema"] == "jotasks-current-release-evidence-v1"
         and m["target_pr_base_sha"] == m["previous_owner_head"]
         and review.HEAD.fullmatch(m["head"]) and m["head"] != owner.name
         and m["previous_owner_head"] == owner.name, "UPDATE_PREDECESSOR")
    release_raw = review.read_regular(root/"release.json", uid=installed_uid)
    release = json.loads(release_raw, object_pairs_hook=review.unique)
    need(type(release) is dict and set(release) == {"owner_head", "files", "hardware_action"}
         and release["owner_head"] == owner.name and release["hardware_action"] == "NONE"
         and review.digest(release_raw) == m["previous_release_sha256"], "UPDATE_PREDECESSOR")
    before, fingerprint = review.tree(owner, installed_uid)
    need(fingerprint == m["previous_owner_tree_sha256"], "UPDATE_PREDECESSOR_TREE")
    files = dict(snapshot.payload)
    after = {n[6:]:review.digest(data) for n,data in files.items() if n.startswith("owner/")}
    from ops.runner import review_managed_release as release_review
    blobs = {n[6:]:release_review.blob_digest(data) for n,data in files.items() if n.startswith("owner/")}
    native = review.NATIVE_ROOT_FILES & set(release["files"])
    need(not native or native == review.NATIVE_ROOT_FILES, "UPDATE_ROOT_SET")
    root_before = {}
    for name in review.ROOT_FILES | native:
        raw = review.read_regular(root/name, uid=installed_uid)
        meta = release["files"][name]
        need(len(raw) == meta["size"] and review.digest(raw) == meta["sha256"],
             "UPDATE_ROOT_DIGEST")
        root_before[name] = review.digest(raw)
    root_after = {n[5:]:review.digest(data) for n,data in files.items() if n.startswith("root/")}
    # No package-supplied executable transaction. The reviewed engine in
    # the owner tree must remain byte-identical to the installed one.
    engine = "ops/runner/upgrade.py"
    need(engine in before and after.get(engine) == before[engine], "UPDATE_ENGINE_CHANGED")
    result = review.classify(before, after, root_before, root_after, transaction_matches=True)
    need(not result["changed_root_files"] and result["changed_owner_files"] == e["changed_owner_files"],
         "UPDATE_SCOPE")
    return result | {"previous_head":owner.name, "target_head":m["head"],
                     "target_pr_number":m["target_pr_number"],"target_pr_base_sha":m["target_pr_base_sha"],
                     "package_content_sha256":snapshot.content_digest,
                     "owner_blob_ids":blobs, "owner_sha256":after,
                     "remote_ci_verified":False, "root_private_claims_verified":False}


def verify_current(snapshot, owner, root, get, get_logs, *, installed_uid=0):
    """Verify fresh remote evidence and the exact installed predecessor twice."""
    from ops.runner import review_managed_release as release
    report = report_from_snapshot(snapshot, owner, root, installed_uid=installed_uid)
    claimed = intake.decode_evidence(snapshot.evidence)
    actual = release.check_current_release(report, claimed["ci"]["run_id"], get, get_logs)
    need(encode(actual) == snapshot.evidence, "UPDATE_EVIDENCE_CHANGED")
    need(report_from_snapshot(snapshot, owner, root, installed_uid=installed_uid) == report,
         "UPDATE_PREDECESSOR_CHANGED")
    return {"package_content_sha256":snapshot.content_digest,
            "packet_sha256":review.digest(packet(snapshot)),
            "target_head":actual["target_head"],"previous_head":actual["previous_head"],
            "changed_owner_files":actual["changed_owner_files"],
            "install_authorized":False, "root_action":"NONE", "hardware_action":"NONE"}


def check_transaction_payload(snapshot, engine):
    """Use only the existing trusted engine's payload verifier.

    This path is deliberately unprivileged. No invocation of install,
    recover, service operations or candidate-provided Python is possible.
    """
    need(os.geteuid() != 0, "SCRATCH_ONLY_NO_ROOT")
    with intake.scratch_payload(snapshot) as manifest:
        actual = engine.ManagedTransaction(manifest,Path("/unused")).verify_payload()
        need(actual == dict(snapshot.payload), "UPDATE_TRANSACTION_PAYLOAD")
        return {"files":len(actual),"bytes":sum(len(data) for data in actual.values()),
                "package_content_sha256":snapshot.content_digest,
                "install_authorized":False}
