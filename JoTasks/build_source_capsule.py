"""Build the original deterministic source-only ZIP from a pinned Git tree.

Only a trusted local clean checkout and a separately pinned launcher are
read. No network, provider call, upload, checkout, or code execution.
"""
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import zipfile

from . import work_source_preflight as check


def build(root,head,tree,target,*,scope,launcher,launcher_sha256):
    check.need(type(scope) is check.CapsuleScope and type(head) is str and check.HEX40.fullmatch(head)
               and type(tree) is str and check.HEX40.fullmatch(tree)
               and type(launcher_sha256) is str and check.HEX64.fullmatch(launcher_sha256),"PIN_FORMAT")
    root,target=Path(root).resolve(strict=True),Path(target)
    check.need(root.is_dir(),"SOURCE_ROOT_INVALID")
    check.need(not target.exists() and not target.is_symlink(),"OUTPUT_EXISTS")
    check.need(not target.resolve().is_relative_to(root),"OUTPUT_INSIDE_SOURCE")
    parent=target.parent
    info=parent.lstat()
    check.need(stat.S_ISDIR(info.st_mode),"OUTPUT_DIRECTORY_REQUIRED")
    if hasattr(os,"getuid"):
        check.need(info.st_uid==os.getuid() and not info.st_mode&0o077,"PRIVATE_OUTPUT_DIRECTORY_REQUIRED")
    launcher_bytes=check.read_file(launcher)
    check.need(check.sha(launcher_bytes)==launcher_sha256,"LAUNCHER_DIGEST_MISMATCH")
    env={k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,GIT_OPTIONAL_LOCKS="0",
               GIT_NO_LAZY_FETCH="1",GIT_TERMINAL_PROMPT="0",GIT_ALLOW_PROTOCOL="")

    def git(*args):
        try:
            output=subprocess.check_output(
                ["git","-c","core.fsmonitor=false","-c","core.hooksPath="+os.devnull,
                 "-c","protocol.allow=never","-c","core.attributesFile="+os.devnull,
                 "-c","submodule.recurse=false","-C",str(root),*args],env=env,
                stderr=subprocess.DEVNULL,timeout=30)
        except (OSError,subprocess.SubprocessError) as exc:
            raise ValueError("LOCAL_GIT_READ_FAILED") from exc
        check.need(len(output)<=check.LIMIT,"GIT_OUTPUT_TOO_LARGE")
        return output

    def unchanged():
        # status may otherwise invoke configured clean/process filters. Read
        # only config names, not values; do not activate any external filter.
        keys=git("config","--name-only","--null","--list").split(b"\0")
        check.need(not any(key.lower().startswith(b"filter.") for key in keys),
                   "EXTERNAL_FILTER_CONFIG_UNSUPPORTED")
        check.need(Path(git("rev-parse","--show-toplevel").decode().strip()).resolve()==root
                   and git("rev-parse","HEAD").decode().strip()==head
                   and git("rev-parse","HEAD^{tree}").decode().strip()==tree,"HEAD_TREE_MISMATCH")
        check.need(not git("status","--porcelain","--untracked-files=all","--ignore-submodules=all"),"DIRTY_SOURCE")

    unchanged()
    items,total=[],0
    data=io.BytesIO()
    with zipfile.ZipFile(data,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        def add(name,raw,mode=0o644):
            info=zipfile.ZipInfo(name,date_time=(2026,1,1,0,0,0))
            info.create_system=3
            info.external_attr=(stat.S_IFREG|mode)<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,raw,compresslevel=6)
        for record in git("ls-tree","-r","-z",head).split(b"\0"):
            if not record:
                continue
            try:
                meta,path=record.split(b"\t",1)
                mode,kind,blob=meta.decode("ascii").split()
                path=path.decode("ascii")
            except (ValueError,UnicodeError) as exc:
                raise ValueError("UNSUPPORTED_TREE_ENTRY") from exc
            check.need(kind=="blob" and mode in ("100644","100755") and check.valid_path(path)
                       and check.HEX40.fullmatch(blob),"UNSUPPORTED_TREE_ENTRY")
            size=int(git("cat-file","-s",blob))
            total+=size
            check.need(0<=size and total<=check.LIMIT and len(items)<1498,"SOURCE_SIZE_OR_COUNT")
            raw=git("cat-file","blob",blob)
            check.need(len(raw)==size and check.git_hash("blob",raw)==blob,"GIT_BLOB_MISMATCH")
            items.append({"path":path,"mode":mode,"blob":blob,"size":size,"sha256":check.sha(raw)})
            add("source/"+path,raw,int(mode[-3:],8))
        items.sort(key=lambda i:i["path"])
        check.need(check.tree_hash(items)==tree,"TREE_MISMATCH")
        check.validate_project_tree(scope,head,tree,items)
        add("manifest.json",json.dumps({**scope.fields(),"head":head,"tree":tree,"files":items},
                  sort_keys=True,separators=(",",":"),allow_nan=False).encode())
        add("work_source_preflight.py",launcher_bytes)
    raw=data.getvalue()
    digest=check.sha(raw)
    result,_,_=check._verify_bytes(raw,digest,head,tree,scope,launcher_sha256)
    unchanged()
    fd,pending=tempfile.mkstemp(prefix=".jotasks-capsule-",dir=parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.link(pending,target)
    finally:
        os.unlink(pending)
    return result|{"capsule":str(target),"capsule_bytes":len(raw)}
