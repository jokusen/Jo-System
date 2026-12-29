"""Existing JoTasks source-capsule verification and static candidate scope.

This public adaptation consumes independently supplied repository and
Git pins; no installation-specific identities, default source or launcher.
It checks complete source bytes and an explicitly pinned launcher, never
runs that launcher or the candidate, contacts a provider, or grants authority.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import zipfile

SCHEMA="jotasks-work-source-capsule-v1"
PROJECT_SCHEMA="jotasks-project-source-capsule-v2"
LIMIT=16*1024*1024
HEX40=re.compile(r"[0-9a-f]{40}\Z")
HEX64=re.compile(r"[0-9a-f]{64}\Z")
PATH=re.compile(r"[A-Za-z0-9._/-]+\Z")
_REPO=re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z")
_RESERVED={"con","prn","aux","nul",*("com"+str(i) for i in range(1,10)),
           *("lpt"+str(i) for i in range(1,10))}


def need(ok,reason):
    if not ok:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def git_hash(kind,raw):
    need(kind in ("blob","tree") and type(raw) is bytes,"GIT_OBJECT_FORMAT")
    return hashlib.sha1(kind.encode()+b" "+str(len(raw)).encode()+b"\0"+raw).hexdigest()


def valid_path(name):
    if type(name) is not str or not 1<=len(name)<=512 or not PATH.fullmatch(name):
        return False
    return all(part not in ("",".","..") and part.casefold()!=".git"
               and not part.endswith(".") and part.split(".",1)[0].casefold() not in _RESERVED
               for part in name.split("/"))


def _unique_paths(paths):
    prefixes={}
    seen=set()
    for path in paths:
        need(valid_path(path) and path not in seen,"TREE_PATH_INVALID_OR_DUPLICATE")
        seen.add(path)
        parts=path.split("/")
        for i in range(1,len(parts)+1):
            prefix="/".join(parts[:i])
            previous=prefixes.setdefault(prefix.casefold(),prefix)
            need(previous==prefix,"TREE_CASE_ALIAS")


def tree_hash(entries):
    """Original Git SHA-1 tree reconstruction, preserving modes and order."""
    need(isinstance(entries,(list,tuple)) and 0<len(entries)<=1498,"TREE_ENTRY_COUNT")
    need(all(type(item) is dict and {"path","mode","blob"}<=item.keys() for item in entries),"TREE_ENTRY")
    _unique_paths([item["path"] for item in entries])
    root={}
    for item in entries:
        need(item["mode"] in ("100644","100755") and type(item["blob"]) is str
             and HEX40.fullmatch(item["blob"]),"TREE_ENTRY")
        parts=item["path"].split("/")
        node=root
        for part in parts[:-1]:
            node=node.setdefault(part,{})
            need(type(node) is dict,"TREE_PATH_CONFLICT")
        need(parts[-1] not in node,"TREE_DUPLICATE_OR_CONFLICT")
        node[parts[-1]]=(item["mode"],item["blob"])

    def digest(node):
        raw=b""
        for name,value in sorted(node.items(),key=lambda pair:
                (pair[0]+("/" if type(pair[1]) is dict else "")).encode()):
            if type(value) is dict:
                mode,blob="40000",digest(value)
            else:
                mode,blob=value
            raw+=mode.encode()+b" "+name.encode()+b"\0"+bytes.fromhex(blob)
        return git_hash("tree",raw)

    try:
        return digest(root)
    except RecursionError:
        raise ValueError("TREE_TOO_DEEP") from None


@dataclass(frozen=True)
class CapsuleScope:
    """Trusted caller pins, never accept these from an untrusted issue body.

    Project scopes with numeric repo identities additionally bind a reviewed
    base tree, optionally with exactly one issue marker added.
    """
    repository:str
    required_paths:tuple[str,...]=()
    repository_id:int|None=None
    issue:int|None=None
    base_head:str|None=None
    base_tree:str|None=None

    def __post_init__(self):
        need(type(self.repository) is str and _REPO.fullmatch(self.repository)
             and self.repository.split("/")[1] not in (".",".."),"REPOSITORY_FORMAT")
        need(type(self.required_paths) is tuple and len(self.required_paths)<=1498,
             "REQUIRED_PATHS")
        _unique_paths(self.required_paths)
        if self.repository_id is None:
            need(self.issue is None and self.base_head is None and self.base_tree is None,
                 "LEGACY_SCOPE_FORMAT")
        else:
            need(type(self.repository_id) is int and 0<self.repository_id<10**18
                 and (self.issue is None or type(self.issue) is int and 1<=self.issue<=9999999)
                 and type(self.base_head) is str and HEX40.fullmatch(self.base_head)
                 and type(self.base_tree) is str and HEX40.fullmatch(self.base_tree),
                 "PROJECT_SCOPE_FORMAT")

    def fields(self):
        if self.repository_id is None:
            return {"schema":SCHEMA,"repository":self.repository}
        return {"schema":PROJECT_SCHEMA,"repository":self.repository,
                "repository_id":self.repository_id,"issue":self.issue}


def validate_project_tree(scope,head,tree,entries):
    need(type(scope) is CapsuleScope,"TRUSTED_SCOPE_REQUIRED")
    paths={item["path"] for item in entries}
    need(set(scope.required_paths)<=paths,"BASELINE_FILES")
    if scope.repository_id is None:
        return
    if scope.issue is None:
        need(head==scope.base_head and tree==scope.base_tree,"PROJECT_BASE_NOT_REVIEWED")
    else:
        marker="docs/work-pilot/issue-"+str(scope.issue)+".md"
        selected=[x for x in entries if x["path"]==marker]
        need(head!=scope.base_head and len(selected)==1 and selected[0]["mode"]=="100644"
             and 0<selected[0]["size"]<=4096,"PROJECT_MARKER_MISMATCH")
        need(tree_hash([x for x in entries if x["path"]!=marker])==scope.base_tree,
             "PROJECT_BASE_TREE_CHANGED")


def _identity(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_mode)


def read_file(path,limit=LIMIT):
    """Read one bounded regular, non-symlink byte snapshot."""
    path=Path(path)
    before=path.lstat()
    need(stat.S_ISREG(before.st_mode) and before.st_size<=limit,"INPUT_SIZE_OR_TYPE")
    fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)|getattr(os,"O_BINARY",0))
    with os.fdopen(fd,"rb") as stream:
        need(_identity(os.fstat(stream.fileno()))==_identity(before),"INPUT_CHANGED")
        raw=stream.read(limit+1)
        need(len(raw)==before.st_size and _identity(os.fstat(stream.fileno()))==_identity(before),
             "INPUT_CHANGED")
    need(_identity(path.lstat())==_identity(before),"INPUT_CHANGED")
    return raw


def _unique(pairs):
    value={}
    for key,item in pairs:
        need(key not in value,"DUPLICATE_MANIFEST_KEY")
        value[key]=item
    return value


def _invalid_constant(_):
    raise ValueError("INVALID_MANIFEST_CONSTANT")


def _verify_bytes(archive,expected_sha,head,tree,scope,launcher_sha256):
    need(type(scope) is CapsuleScope and type(expected_sha) is str and HEX64.fullmatch(expected_sha)
         and type(head) is str and HEX40.fullmatch(head) and type(tree) is str and HEX40.fullmatch(tree)
         and type(launcher_sha256) is str and HEX64.fullmatch(launcher_sha256),"PIN_FORMAT")
    need(type(archive) is bytes and 0<len(archive)<=LIMIT and sha(archive)==expected_sha,
         "ARCHIVE_DIGEST_MISMATCH")
    fields=scope.fields()
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            infos=z.infolist()
            names=[x.filename for x in infos]
            need(2<len(names)<=1500 and len(names)==len(set(names))
                 and all(valid_path(n) for n in names)
                 and sum(x.file_size for x in infos)<=LIMIT,"ARCHIVE_MEMBERS")
            need(all(not x.flag_bits&1 and not x.is_dir() and x.create_system==3
                     and stat.S_ISREG(x.external_attr>>16)
                     and x.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED)
                     for x in infos),"ARCHIVE_MEMBER_TYPE")
            m=json.loads(z.read("manifest.json").decode("utf-8"),object_pairs_hook=_unique,
                         parse_constant=_invalid_constant)
            need(type(m) is dict and set(m)==set(fields)|{"head","tree","files"}
                 and all(type(m[k]) is type(v) and m[k]==v for k,v in fields.items())
                 and m["head"]==head and m["tree"]==tree
                 and type(m["files"]) is list and 0<len(m["files"])<=1498,"MANIFEST_BINDING")
            paths=[]
            for item in m["files"]:
                need(type(item) is dict and set(item)=={"path","mode","size","sha256","blob"}
                     and valid_path(item["path"]) and item["mode"] in ("100644","100755")
                     and type(item["size"]) is int and 0<=item["size"]<=LIMIT
                     and type(item["sha256"]) is str and HEX64.fullmatch(item["sha256"])
                     and type(item["blob"]) is str and HEX40.fullmatch(item["blob"]),"MANIFEST_ENTRY")
                paths.append(item["path"])
            need(paths==sorted(set(paths)) and
                 set(names)=={"manifest.json","work_source_preflight.py"}|{"source/"+p for p in paths},
                 "MANIFEST_COMPLETENESS")
            need(tree_hash(m["files"])==tree,"GIT_TREE_MISMATCH")
            validate_project_tree(scope,head,tree,m["files"])
            need(sha(z.read("work_source_preflight.py"))==launcher_sha256,"LAUNCHER_DIGEST_MISMATCH")
            content={}
            for item in m["files"]:
                info=z.getinfo("source/"+item["path"])
                raw=z.read(info)
                need(stat.S_IMODE(info.external_attr>>16)==int(item["mode"][-3:],8)
                     and len(raw)==item["size"] and sha(raw)==item["sha256"]
                     and git_hash("blob",raw)==item["blob"],"SOURCE_BYTE_MISMATCH")
                content[item["path"]]=raw
    except (zipfile.BadZipFile,KeyError,UnicodeError,TypeError,OverflowError,RecursionError) as exc:
        raise ValueError("INVALID_CAPSULE") from exc
    result={"head":head,"tree":tree,"files":len(paths),
            "source_bytes":sum(x["size"] for x in m["files"]),"archive_sha256":expected_sha,
            "launcher_sha256":launcher_sha256,"execution_authorized":False}
    return result|(fields if scope.repository_id is not None else {}),m["files"],content


def _empty_private_directory(out):
    out=Path(out)
    info=out.lstat()
    need(stat.S_ISDIR(info.st_mode) and not any(out.iterdir()),"EMPTY_PRIVATE_EXTRACTION_DIRECTORY_REQUIRED")
    if hasattr(os,"getuid"):
        need(info.st_uid==os.getuid() and not info.st_mode&0o077,"PRIVATE_EXTRACTION_DIRECTORY_REQUIRED")
    return out.resolve(strict=True)


def verify(capsule,expected_sha,head,tree,out=None,*,scope,launcher_sha256):
    result,entries,content=_verify_bytes(read_file(capsule),expected_sha,head,tree,scope,launcher_sha256)
    if out is not None:
        root=_empty_private_directory(out)
        for item in entries:
            dest=root/item["path"]
            dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(content[item["path"]])
            dest.chmod(0o555 if item["mode"]=="100755" else 0o444)
    return result


def read_verified_files(capsule,expected_sha,head,tree,*,scope,launcher_sha256,paths):
    """Return only explicitly selected files after verifying the whole ZIP."""
    need(type(paths) in (tuple,list) and 1<=len(paths)<=1498,"SELECTION_INVALID")
    _unique_paths(paths)
    _,_,content=_verify_bytes(read_file(capsule),expected_sha,head,tree,scope,launcher_sha256)
    need(set(paths)<=content.keys(),"SELECTION_NOT_IN_TREE")
    return {path:content[path] for path in paths}


def candidate_policy(original, candidate, expected_count, *, baseline_count):
    """Only add direct test methods to the exact reviewed test file.

    This is a conservative static scope check, not an isolation attestation.
    Existing method bodies, setup, imports and module statements must remain
    unchanged. Runtime execution still requires the mandatory sandbox.
    """
    need(type(original) is bytes and type(candidate) is bytes
         and 0 < len(original) < len(candidate) <= 1024*1024
         and type(baseline_count) is int and baseline_count >= 1
         and type(expected_count) is int and expected_count > baseline_count,
         "CANDIDATE_SIZE_OR_COUNT")
    try:
        old=ast.parse(original)
        new=ast.parse(candidate)
        compile(candidate,"<candidate>","exec",dont_inherit=True)
    except (SyntaxError,ValueError,TypeError,RecursionError):
        raise ValueError("CANDIDATE_SYNTAX_INVALID") from None
    def tests(module):
        classes={}
        for node in module.body:
            if isinstance(node,ast.ClassDef):
                need(node.name not in classes,"CANDIDATE_DUPLICATE_CLASS")
                need(not node.decorator_list and not node.keywords
                     and len(node.bases)==1 and ast.unparse(node.bases[0])=="unittest.TestCase",
                     "CANDIDATE_CLASS_INVALID")
                members=[n for n in node.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]
                need(len({n.name for n in members})==len(members),"CANDIDATE_DUPLICATE_METHOD")
                classes[node.name]=(node,{n.name:n for n in members if n.name.startswith("test_")})
        return classes
    before,after=tests(old),tests(new)
    need(set(before)==set(after) and sum(len(v[1]) for v in before.values())==baseline_count,
         "CANDIDATE_BASELINE_CHANGED")
    names=[]
    for name,(node,methods) in after.items():
        existing=before[name][1]
        need(set(existing)<=set(methods),"CANDIDATE_BASELINE_CHANGED")
        extras=set(methods)-set(existing)
        for extra in sorted(extras):
            fn=methods[extra]
            need(isinstance(fn,ast.FunctionDef) and not fn.decorator_list
                 and not getattr(fn,"type_params",[]) and fn.returns is None
                 and not fn.args.posonlyargs and len(fn.args.args)==1
                 and fn.args.args[0].arg=="self" and fn.args.args[0].annotation is None
                 and not fn.args.defaults and not fn.args.kwonlyargs
                 and fn.args.vararg is None and fn.args.kwarg is None,
                 "CANDIDATE_METHOD_INVALID")
            names.append(name+"."+extra)
        node.body=[n for n in node.body if not (isinstance(n,ast.FunctionDef) and n.name in extras)]
    need(ast.dump(old)==ast.dump(new),"CANDIDATE_BASELINE_CHANGED")
    # Also preserve exact original lines, including comments and indentation.
    lines=original.splitlines(keepends=True)
    cursor=0
    for line in candidate.splitlines(keepends=True):
        if cursor<len(lines) and line==lines[cursor]:
            cursor+=1
    need(cursor==len(lines),"CANDIDATE_NOT_ADDITIONS_ONLY")
    need(len(names)==expected_count-baseline_count,"CANDIDATE_COUNT_MISMATCH")
    return {"candidate_sha256":sha(candidate),"candidate_tests":expected_count,
            "added_tests":names,"original_sha256":sha(original),"execution_authorized":False}


