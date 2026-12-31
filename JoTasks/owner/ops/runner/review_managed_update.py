"""Read-only admission *classification*, not permission or an installer.

Never import or execute candidate Python. A future trusted installer must
independently repeat its root checks and receive an actual scoped authorization.
"""
import hashlib
import json
import re
import stat
from pathlib import Path

PROVIDER_FILES = frozenset({
    "chatgpt_plan_responses.py", "chatgpt_plan_transport.py",
    "tests/test_chatgpt_plan_responses.py", "tests/test_chatgpt_plan_transport.py",
})
ROOT_FILES = frozenset({
    "daemon.py", "backend.py", "isolation.py", "runner_start.py",
    "ci_profiles.py", "acceptance_workflow.py", "profiles.json",
})
NATIVE_ROOT_FILES = frozenset({"native_runner.py","native_systemd.py","native_systemd_worker.py"})
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{64}\Z")
HEAD = re.compile(r"[0-9a-f]{40}\Z")
PART = re.compile(r"[A-Za-z0-9_.-]+\Z")


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def unique(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out, "DUPLICATE_KEY")
        out[key] = value
    return out


def read_regular(path, *, uid=None):
    """Bounded read of a regular file; reject symlink/hardlink and read drift."""
    import os
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        before = os.fstat(f.fileno())
        need(stat.S_ISREG(before.st_mode) and before.st_nlink == 1
             and before.st_size <= MAX_FILE, "FILE_METADATA")
        if uid is not None:
            need(before.st_uid == uid and not before.st_mode & 0o022, "FILE_CUSTODY")
        raw = f.read(MAX_FILE + 1)
        after = os.fstat(f.fileno())
    def identity(s):
        return (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_nlink,
                s.st_size, s.st_ctime_ns, s.st_mtime_ns)
    need(len(raw) == before.st_size and identity(before) == identity(after)
         == identity(path.lstat()), "FILE_DRIFT")
    return raw


def relative(name):
    need(type(name) is str and 0 < len(name) <= 512, "PATH")
    parts = name.split("/")
    need(all(p not in ("", ".", "..") and PART.fullmatch(p) for p in parts), "PATH")
    return parts


def directory(path, uid=None):
    s = path.lstat()
    need(stat.S_ISDIR(s.st_mode), "DIRECTORY")
    if uid is not None:
        need(s.st_uid == uid and not s.st_mode & 0o022, "DIRECTORY_CUSTODY")


def under(root, name, uid=None):
    parts = relative(name)
    directory(root, uid)
    current = root
    for part in parts[:-1]:
        current = current / part
        directory(current, uid)
    return current / parts[-1]


def tree(root, uid):
    directory(root, uid)
    result = {}
    fingerprint = hashlib.sha256()
    total = entries = 0
    for p in sorted(root.rglob("*")):
        entries += 1
        need(entries <= 4096, "TREE_LIMIT")
        name = p.relative_to(root).as_posix()
        relative(name)
        s = p.lstat()
        if stat.S_ISDIR(s.st_mode):
            directory(p, uid)
            kind, value = "d", ""
        else:
            raw = read_regular(under(root, name, uid), uid=uid)
            total += len(raw)
            need(total <= MAX_TOTAL and len(result) < 2048, "TREE_LIMIT")
            kind, value = "f", digest(raw)
            result[name] = value
        fingerprint.update((name+"\0"+kind+"\0"+str(stat.S_IMODE(s.st_mode))+"\0"+value+"\n").encode())
    return result, fingerprint.hexdigest()


def classify(before, after, root_before, root_after, *, transaction_matches):
    """Classify a finite path/hash delta, explicitly NEVER authorize dispatch."""
    for mapping in (before, after, root_before, root_after):
        need(type(mapping) is dict and len(mapping) <= 2048, "HASH_MAP")
        for key, value in mapping.items():
            relative(key)
            need(type(value) is str and SHA.fullmatch(value), "HASH")
    allowed_root_sets = (ROOT_FILES, ROOT_FILES | NATIVE_ROOT_FILES)
    need(set(root_before) in allowed_root_sets and set(root_after) in allowed_root_sets, "ROOT_FILE_SET")
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    roots = sorted(k for k in set(root_before) | set(root_after) if root_before.get(k) != root_after.get(k))
    need(type(transaction_matches) is bool, "TRANSACTION_CLASS")
    if not transaction_matches or roots:
        status = "PRIVILEGED_CHANGE_REVIEW"
    elif set(before) != set(after):
        status = "SOURCE_LAYOUT_REVIEW"
    elif not changed:
        status = "NO_CHANGE"
    elif not set(changed) <= PROVIDER_FILES:
        status = "WIDER_APPLICATION_REVIEW"
    else:
        status = "PROVIDER_PATCH_CANDIDATE"
    return dict(status=status, changed_owner_files=changed, changed_root_files=roots,
                transaction_matches=transaction_matches is True, install_authorized=False,
                root_action="NONE", hardware_action="NONE")


def review_package(package, owner, root, *, installed_uid=0):
    """Read-only package review against the actual installed predecessor.

    This is not a trusted root-side observation or remote CI verification.
    Never pass its output as a grant.
    """
    package, owner, root = map(Path, (package, owner, root))
    directory(package)
    release_raw = read_regular(root / "release.json", uid=installed_uid)
    release = json.loads(release_raw, object_pairs_hook=unique)
    need(set(release) == {"owner_head", "files", "hardware_action"}
         and release["hardware_action"] == "NONE", "INSTALLED_RELEASE")
    head = release["owner_head"]
    need(type(head) is str and HEAD.fullmatch(head) and owner.name == head, "INSTALLED_HEAD")
    manifest = json.loads(read_regular(package / "manifest.json"), object_pairs_hook=unique)
    need(set(manifest) == {"schema", "head", "upgrade_from_managed", "previous_owner_head",
         "previous_owner_tree_sha256", "target_pr_number", "target_pr_base_sha",
         "previous_release_sha256", "profile", "profile_sha256", "files", "hardware_action"}
         and manifest["schema"] == "jotasks-managed-upgrade-v1"
         and manifest["upgrade_from_managed"] is True and manifest["hardware_action"] == "NONE"
         and manifest["previous_owner_head"] == head
         and manifest["previous_release_sha256"] == digest(release_raw), "PREDECESSOR")
    target = manifest["head"]
    need(type(target) is str and HEAD.fullmatch(target) and target != head
         and package.name == "delivery-" + target, "TARGET")
    need(type(manifest["target_pr_number"]) is int and manifest["target_pr_number"] > 0
         and type(manifest["target_pr_base_sha"]) is str
         and HEAD.fullmatch(manifest["target_pr_base_sha"]), "PR_IDENTITY")
    before, fingerprint = tree(owner, installed_uid)
    need(manifest["previous_owner_tree_sha256"] == fingerprint, "PREDECESSOR_TREE")
    root_before = {}
    native = NATIVE_ROOT_FILES & set(release["files"])
    need(not native or native == NATIVE_ROOT_FILES, "NATIVE_ROOT_FILE_SET")
    for name in ROOT_FILES | native:
        raw = read_regular(root / name, uid=installed_uid)
        info = release["files"][name]
        need(digest(raw) == info["sha256"] and len(raw) == info["size"], "ROOT_DIGEST")
        root_before[name] = digest(raw)
    after, root_after, owner_blobs, total = {}, {}, {}, 0
    files = manifest["files"]
    need(type(files) is dict and 0 < len(files) <= 2048, "PAYLOAD_SET")
    for name, info in files.items():
        relative(name)
        need(type(info) is dict and set(info) == {"source", "size", "sha256"}, "PAYLOAD_METADATA")
        path = under(package, "payload/" + name)
        need(info["source"] == str(path) and type(info["size"]) is int
             and 0 <= info["size"] <= MAX_FILE
             and type(info["sha256"]) is str and SHA.fullmatch(info["sha256"]), "PAYLOAD_METADATA")
        raw = read_regular(path)
        total += len(raw)
        need(total <= MAX_TOTAL and len(raw) == info["size"]
             and digest(raw) == info["sha256"], "PAYLOAD_DIGEST")
        if name.startswith("owner/"):
            after[name[6:]] = digest(raw)
            owner_blobs[name[6:]] = hashlib.sha1(
                b"blob " + str(len(raw)).encode() + b"\0" + raw,
                usedforsecurity=False).hexdigest()
        elif name.startswith("root/"):
            root_after[name[5:]] = digest(raw)
        else:
            need(name == "fixture.bundle", "PAYLOAD_PATH")
    need("fixture.bundle" in files, "FIXTURE_MISSING")
    payload_tree, _ = tree(package / "payload", None)
    need(set(payload_tree) == set(files)
         and all(payload_tree[k] == v["sha256"] for k, v in files.items()), "PAYLOAD_TREE")
    # Compare executable transaction to the exact trusted predecessor source
    # plus the data-only manifest. Do not execute or eval the transaction.
    trusted = read_regular(owner / "ops/runner/upgrade.py", uid=installed_uid)
    expected = trusted + ("\nif __name__==\"__main__\":main(" + repr(manifest) + ")\n").encode()
    report = classify(before, after, root_before, root_after,
                      transaction_matches=read_regular(package / "transaction.py") == expected)
    # Stable content identity, independent of the writable staging location.
    data = {k:v for k,v in manifest.items() if k != "files"}
    data["files"] = {k:{"size":v["size"],"sha256":v["sha256"]}
                     for k,v in files.items()}
    content_digest = digest(json.dumps(data,sort_keys=True,separators=(",",":"),
                                       allow_nan=False).encode())
    return report | {"previous_head": head, "target_head": target,
                     "target_pr_number": manifest["target_pr_number"],
                     "target_pr_base_sha": manifest["target_pr_base_sha"],
                     "package_content_sha256": content_digest,
                     "owner_blob_ids": owner_blobs, "owner_sha256": after,
                     "remote_ci_verified": False, "root_private_claims_verified": False}


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    owner = Path("/opt/jotasks-managed/owner").resolve(strict=True)
    report = review_package(args.package.resolve(strict=True), owner,
                            Path("/usr/local/lib/jotasks-runner"))
    print(json.dumps({k:v for k,v in report.items()
                      if k not in ("owner_blob_ids","owner_sha256")}, sort_keys=True))


if __name__ == "__main__":
    main()
