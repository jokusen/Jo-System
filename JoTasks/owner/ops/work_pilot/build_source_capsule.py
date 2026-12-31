#!/usr/bin/env python3
"""Build a deterministic source-only archive from a pinned, clean Git tree.

No network, provider, upload, reservation or execution. Output is exclusive.
The caller independently obtains the exact expected head/tree from GitHub.
"""
import argparse
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import zipfile

if __package__:
    from . import work_source_preflight as check
else:
    import work_source_preflight as check


def build(root, head, tree, target, *, repository=check.LEGACY_REPO, issue=None):
    fields = check.repository_fields(repository,issue)
    root, target = Path(root).resolve(), Path(target)
    check.need(check.HEX40.fullmatch(head) and check.HEX40.fullmatch(tree), "PIN_FORMAT")

    def git(*args):
        return subprocess.check_output(["git","-C",str(root),*args],timeout=30)

    check.need(git("rev-parse","HEAD").decode().strip()==head and
               git("rev-parse","HEAD^{tree}").decode().strip()==tree,"HEAD_TREE_MISMATCH")
    check.need(not git("status","--porcelain"),"DIRTY_SOURCE")
    check.need(not target.exists() and not target.is_symlink(), "OUTPUT_EXISTS")
    check.need(not target.resolve().is_relative_to(root), "OUTPUT_INSIDE_SOURCE")
    items, total = [], 0
    data = io.BytesIO()
    with zipfile.ZipFile(data,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        def add(name, raw, mode=0o644):
            info=zipfile.ZipInfo(name,date_time=(2026,1,1,0,0,0))
            info.create_system=3
            info.external_attr=(stat.S_IFREG|mode)<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,raw,compresslevel=6)
        for record in git("ls-tree","-r","-z",head).split(b"\0"):
            if not record:continue
            meta,path=record.split(b"\t",1)
            mode,kind,blob=meta.decode("ascii").split()
            path=path.decode("ascii")
            check.need(kind=="blob" and mode in ("100644","100755") and
                       check.valid_path(path),"UNSUPPORTED_TREE_ENTRY")
            size=int(git("cat-file","-s",blob))
            total+=size
            check.need(total<=check.LIMIT and len(items)<1498,"SOURCE_SIZE_OR_COUNT")
            raw=git("cat-file","blob",blob)
            check.need(len(raw)==size and check.git_hash("blob",raw)==blob,"GIT_BLOB_MISMATCH")
            items.append({"path":path,"mode":mode,"blob":blob,"size":size,"sha256":check.sha(raw)})
            add("source/"+path,raw,int(mode[-3:],8))
        items.sort(key=lambda i:i["path"])
        check.need(check.tree_hash(items)==tree,"TREE_MISMATCH")
        check.validate_project_tree(repository,issue,head,tree,items)
        add("manifest.json",json.dumps({**fields,
            "head":head,"tree":tree,"files":items},sort_keys=True,separators=(",",":")).encode())
        launcher=Path(__file__).with_name("work_source_preflight.py").read_bytes()
        add("work_source_preflight.py",launcher)
    raw=data.getvalue()
    digest=check.sha(raw)
    # Validate in a private temporary directory before publishing any output.
    with tempfile.TemporaryDirectory(prefix="jotasks-capsule-build-") as d:
        candidate=Path(d)/"candidate.zip"
        candidate.write_bytes(raw)
        result=check.verify(candidate,digest,head,tree,repository=repository,issue=issue)
    check.need(git("rev-parse","HEAD").decode().strip()==head and
               not git("status","--porcelain"),"SOURCE_CHANGED")
    # A failed write must not leave a partially published capsule.
    # Same-filesystem exclusive link also refuses a concurrent creator.
    fd, pending = tempfile.mkstemp(prefix=".jotasks-capsule-",dir=target.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.link(pending,target)
    finally:
        os.unlink(pending)
    return result | {"capsule":str(target),"capsule_bytes":len(raw),
                     "launcher_sha256":check.sha(launcher)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("head")
    parser.add_argument("tree")
    parser.add_argument("output",type=Path)
    parser.add_argument("--repository",choices=(check.LEGACY_REPO,check.JODATA_REPO),default=check.LEGACY_REPO)
    parser.add_argument("--issue",type=int)
    a=parser.parse_args()
    print(json.dumps(build(a.root,a.head,a.tree,a.output,repository=a.repository,issue=a.issue),sort_keys=True))


if __name__=="__main__":
    main()
