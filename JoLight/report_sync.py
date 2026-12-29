"""Original JoLight report analysis preparation, explicitly local only.

This module computes the selected ZIP identity and a bounded analysis package.
It does not upload, create issues or commit private reports.
"""
from __future__ import annotations
from pathlib import Path, PurePosixPath
from contextlib import contextmanager
from typing import Any
import hashlib
import math
import json
import os
import re
import stat
import zipfile
from .support_bundle import sanitize_for_support
from .setup_model import _unique_pairs, _reject_constant

MAX_ANALYSIS_PACKAGE_BYTES = 50_000_000
MAX_ANALYSIS_FILE_BYTES = 8 * 1024 * 1024
_VIDEO_SUFFIXES = {".avi", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".webm"}
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
_TEXT_SUFFIXES = {".json", ".jsonl", ".log", ".txt", ".yaml", ".yml"}
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(\b(?:password|passwd|secret|token|authorization|credential|api[_-]?key|"
    r"hue[_-]?(?:key|user(?:name)?)|client[_-]?secret)\b\s*[:=]\s*)([^\s,;]+)"
)
_BEARER = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]+")
_AUTHORIZATION_LINE = re.compile(r"(?im)(\bauthorization\s*:\s*)[^\r\n]+")

@contextmanager
def _stable_source(path: Path):
    path=Path(path)
    before=path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("report source must be a regular file, not a link")
    fd=os.open(path,os.O_RDONLY|getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0))
    with os.fdopen(fd,"rb") as handle:
        opened=os.fstat(handle.fileno())
        def identity(st):
            return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns
        if not stat.S_ISREG(opened.st_mode) or identity(opened)!=identity(before):
            raise ValueError("report source changed before reading")
        yield handle
        if identity(os.fstat(handle.fileno()))!=identity(opened) or identity(path.lstat())!=identity(opened):
            raise ValueError("report source changed during reading")


def _hash(handle) -> str:
    digest=hashlib.sha256()
    for chunk in iter(lambda:handle.read(1024*1024),b""):
        digest.update(chunk)
    handle.seek(0)
    return digest.hexdigest()


def report_sha256(path: Path) -> str:
    with _stable_source(path) as handle:
        return _hash(handle)


def _members(archive):
    infos=archive.infolist()
    if len(infos)>10000:
        raise ValueError("too many report members")
    seen=set()
    for info in infos:
        name=info.filename.removesuffix("/")
        parts=name.split("/")
        if (info.orig_filename!=info.filename or not name or len(name)>240 or any(not part or part in (".","..") for part in parts)
                or "\\" in name or ":" in name or any(ord(char)<32 or not char.isprintable() for char in name)
                or name.casefold() in seen):
            raise ValueError("invalid or duplicate report member")
        kind=stat.S_IFMT(info.external_attr>>16)
        if kind not in (0,stat.S_IFDIR if info.is_dir() else stat.S_IFREG):
            raise ValueError("report member is not a regular file")
        seen.add(name.casefold())
    return infos


def _read_member(archive, info, limit):
    if info.file_size>limit:
        raise ValueError("report member exceeds limit")
    with archive.open(info) as member:
        data=member.read(limit+1)
        if len(data)>limit or len(data)!=info.file_size or member.read(1):
            raise ValueError("report member length mismatch")
    return data


def _finite_float(value):
    result=float(value)
    if not math.isfinite(result):
        raise ValueError("nonfinite JSON value")
    return result


def _decode_json(data):
    return json.loads(data.decode("utf-8"),object_pairs_hook=_unique_pairs,
                      parse_constant=_reject_constant,parse_float=_finite_float)


def _summary(archive, path: Path) -> dict[str,Any]:
    _members(archive)
    try:
        info=archive.getinfo("diagnose/zusammenfassung.json")
    except KeyError as exc:
        raise ValueError("diagnose/zusammenfassung.json fehlt") from exc
    summary=_decode_json(_read_member(archive,info,5*1024*1024))
    if not isinstance(summary,dict):
        raise ValueError("Diagnose-Zusammenfassung ist kein JSON-Objekt")
    def text(key,default):
        value=summary.get(key,default)
        if not isinstance(value,str):
            raise ValueError("invalid summary text")
        return value
    def number(key):
        value=summary.get(key,0)
        if type(value) is not int or value<0:
            raise ValueError("invalid summary count")
        return value
    def collection(key,kind):
        value=summary.get(key,kind())
        if not isinstance(value,kind):
            raise ValueError("invalid summary collection")
        return value
    return {
        "session_id":text("session_id",path.stem) or path.stem,
        "mode":text("mode","unknown"),
        "status":text("status","unknown"),
        "finish_reason":text("finish_reason",""),
        "fixtures":collection("fixtures",list),
        "completed_runs":number("completed_runs"),
        "accepted_runs":number("accepted_runs"),
        "diagnostic_runs":number("diagnostic_runs"),
        "locator_failures":number("locator_failures"),
        "errors":collection("errors",list),
        "fixture_research":collection("fixture_research",dict),
        "runtime_diagnostics":collection("runtime_diagnostics",dict),
    }


def _check_name(path):
    if path.suffix.lower()!=".zip" or "JoLightAI_Testbericht_" not in path.name:
        raise ValueError("Keine JoLight-Testbericht-ZIP")


def inspect_support_bundle(path: Path) -> dict[str,Any]:
    path=Path(path)
    _check_name(path)
    with _stable_source(path) as handle, zipfile.ZipFile(handle) as archive:
        # Validate structure and selected summary CRC; do not inflate every video/image.
        return _summary(archive,path)


_COMPACT = frozenset(("diagnose/zusammenfassung.json","diagnose/zusammenfassung.txt",
                      "sitzung/manifest.json","sitzung/samples.jsonl",
                      "sitzung/candidate_fixture.json","sitzung/checkpoint.json"))
_IMAGE_MARKER=re.compile(r"(?:^|[_-])(?:off|on|diff|difference|probe)(?:[_-]|$)",re.I)


def _analysis_member(name: str, include_images=False, include_logs=False) -> bool:
    path=PurePosixPath(name)
    if name in _COMPACT:
        return True
    if include_logs and name=="diagnose/runtime_stderr.log":
        return True
    return (include_images and tuple(path.parts[:-1])==("sitzung","images")
            and path.suffix.lower() in _IMAGE_SUFFIXES
            and re.fullmatch(r"[A-Za-z0-9._-]{1,128}",path.name) is not None
            and bool(_IMAGE_MARKER.search(path.stem)))


def _sanitize_secret_text(text: str) -> str:
    text=_AUTHORIZATION_LINE.sub(r"\1<REDACTED>",text)
    text=_BEARER.sub(r"\1<REDACTED>",text)
    return _SECRET_ASSIGNMENT.sub(r"\1<REDACTED>",text)


def _sanitize_structured_value(value: Any) -> Any:
    """Apply support and text secret filters without changing JSON structure."""
    value=sanitize_for_support(value)
    if isinstance(value,dict):
        return {key:_sanitize_structured_value(item) for key,item in value.items()}
    if isinstance(value,list):
        return [_sanitize_structured_value(item) for item in value]
    if isinstance(value,str):
        return _sanitize_secret_text(value)
    return value


def _sanitize_analysis_text(data: bytes, suffix: str) -> bytes:
    text=data.decode("utf-8")
    if suffix==".json":
        return (json.dumps(_sanitize_structured_value(_decode_json(data)),ensure_ascii=False,indent=2,allow_nan=False)+"\n").encode("utf-8")
    if suffix==".jsonl":
        rows=[json.dumps(_sanitize_structured_value(_decode_json(line.encode("utf-8"))),
                         ensure_ascii=False,separators=(",",":"),allow_nan=False)
              for line in text.split("\n") if line.strip()]
        return (("\n".join(rows)+"\n") if rows else "").encode("utf-8")
    return _sanitize_secret_text(str(sanitize_for_support(text))).encode("utf-8")


def build_analysis_package(path: Path, metadata: dict[str,Any], digest: str, *,
                           max_bytes: int=MAX_ANALYSIS_PACKAGE_BYTES,
                           max_file_bytes: int=MAX_ANALYSIS_FILE_BYTES,
                           include_images: bool=False, include_logs: bool=False) -> tuple[str,dict[str,bytes]]:
    """Build a bounded local package of explicitly selected report members.

    Sanitization is defense in depth, not a guarantee of anonymization.
    """
    path=Path(path)
    _check_name(path)
    if not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{64}",digest):
        raise ValueError("exact SHA-256 required")
    if any(type(value) is not bool for value in (include_images,include_logs)):
        raise ValueError("explicit boolean optional-content choices required")
    if type(max_bytes) is not int or type(max_file_bytes) is not int or min(max_bytes,max_file_bytes)<=0:
        raise ValueError("invalid package byte limits")
    limit=min(max_bytes,MAX_ANALYSIS_PACKAGE_BYTES)
    file_limit=min(max_file_bytes,MAX_ANALYSIS_FILE_BYTES)
    files: dict[str,bytes]={}; used=0; skipped=[]
    with _stable_source(path) as handle:
        if _hash(handle)!=digest:
            raise ValueError("report digest mismatch")
        with zipfile.ZipFile(handle) as archive:
            actual=_summary(archive,path)
            if actual!=metadata:
                raise ValueError("report metadata mismatch")
            safe_id=re.sub(r"[^A-Za-z0-9_.-]+","_",_sanitize_secret_text(actual["session_id"])).strip("._")[:96] or "report"
            report_id=f"{safe_id}__{digest[:12]}"
            for info in sorted(_members(archive),key=lambda item:item.filename):
                name=info.filename
                if info.is_dir() or not _analysis_member(name,include_images,include_logs):
                    continue
                if info.file_size>file_limit or info.file_size>limit-used:
                    skipped.append({"path":name,"reason":"size_limit","bytes":info.file_size}); continue
                data=_read_member(archive,info,file_limit)
                if Path(name).suffix.lower() in _TEXT_SUFFIXES:
                    try:
                        data=_sanitize_analysis_text(data,Path(name).suffix.lower())
                    except (ValueError,TypeError,UnicodeError,RecursionError):
                        skipped.append({"path":name,"reason":"invalid_text","bytes":info.file_size}); continue
                if len(data)>file_limit or len(data)>limit-used:
                    skipped.append({"path":name,"reason":"sanitized_size_limit","bytes":len(data)}); continue
                files[name]=data; used+=len(data)
    def package_index() -> bytes:
        return json.dumps(_sanitize_structured_value({
            "format":"jolight-analysis-package-v1","report_id":report_id,"sha256":digest,
            "source_release_asset":path.name,"summary":_sanitize_structured_value(actual),"included_files":sorted(files),
            "included_bytes":used,"limit_bytes":limit,"skipped_files":skipped,
        }),ensure_ascii=False,indent=2,allow_nan=False).encode("utf-8")+b"\n"
    index=package_index()
    # Reserve space for the package index; remove largest optional members if necessary.
    while files and (used+len(index)>limit or len(index)>file_limit):
        name=max(files,key=lambda item:len(files[item])); removed=files.pop(name); used-=len(removed)
        skipped.append({"path":name,"reason":"package_size_limit","bytes":len(removed)})
        index=package_index()
    if len(index)>limit-used or len(index)>file_limit:
        raise ValueError("Analysepaket- oder Dateilimit ist zu klein für den Index")
    files["analysis-package.json"]=index
    return report_id,files
