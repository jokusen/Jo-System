"""Original JoLight report inspection, bounded preparation and opt-in private transfer.

Nothing starts or sends data on import. The local package API remains independent
of the optional private GitHub CLI transport.
"""
from __future__ import annotations
from pathlib import Path, PurePosixPath
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Any, Callable
import base64
import hashlib
import math
import json
import os
import re
import stat
import subprocess
import tempfile
import threading
import time
import zipfile
from .support_bundle import sanitize_for_support
from .setup_model import _unique_pairs, _reject_constant
from .fixture_knowledge import _advisory_file_lock, KnowledgeError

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


CONFIG_VERSION=2
STATE_VERSION=2
_REPOSITORY=re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}$")


def _appdata_root() -> Path:
    return Path(os.environ.get("APPDATA",os.path.expanduser("~")))/"Jo-System"/"JoLightReportSync"


def config_path() -> Path:
    override=os.environ.get("JOLIGHT_REPORT_SYNC_CONFIG","").strip()
    return Path(override) if override else _appdata_root()/"report_sync.json"


def state_path() -> Path:
    override=os.environ.get("JOLIGHT_REPORT_SYNC_STATE","").strip()
    return Path(override) if override else _appdata_root()/"report_sync_state.json"


@dataclass(frozen=True,slots=True)
class ReportSyncConfig:
    version: int=CONFIG_VERSION
    enabled: bool=False
    repository: str=""
    create_issue: bool=False
    scan_interval_seconds: int=30
    stable_file_seconds: int=4
    allow_private_reports: bool=False
    reports_directory: str=""

    def validated(self) -> "ReportSyncConfig":
        if self.version!=CONFIG_VERSION or type(self.version) is not int:
            raise ValueError("unsupported report sync configuration")
        if any(type(value) is not bool for value in (self.enabled,self.create_issue,self.allow_private_reports)):
            raise ValueError("explicit boolean transfer settings required")
        if not isinstance(self.repository,str) or not isinstance(self.reports_directory,str):
            raise ValueError("invalid transfer scope")
        repo=self.repository.strip()
        if repo and (not _REPOSITORY.fullmatch(repo) or repo.split("/")[1] in (".","..")):
            raise ValueError("Repository muss OWNER/NAME entsprechen")
        if type(self.scan_interval_seconds) is not int or not 10<=self.scan_interval_seconds<=3600:
            raise ValueError("invalid scan interval")
        if type(self.stable_file_seconds) is not int or not 0<=self.stable_file_seconds<=120:
            raise ValueError("invalid stable file interval")
        if self.enabled and (not self.allow_private_reports or not repo):
            raise ValueError("explicit private report scope is required")
        if self.reports_directory and not Path(self.reports_directory).is_absolute():
            raise ValueError("explicit absolute report directory required")
        return ReportSyncConfig(self.version,self.enabled,repo,self.create_issue,
                                self.scan_interval_seconds,self.stable_file_seconds,
                                self.allow_private_reports,self.reports_directory)


def _read_local_json(path: Path,limit=16*1024*1024):
    with _stable_source(path) as handle:
        raw=handle.read() if limit is None else handle.read(limit+1)
        if limit is not None and len(raw)>limit:
            raise ValueError("local sync document too large")
        return _decode_json(raw)


def load_config(path: Path | None=None) -> ReportSyncConfig:
    target=path or config_path()
    try:
        raw=_read_local_json(target)
        if not isinstance(raw,dict) or raw.keys()-ReportSyncConfig.__dataclass_fields__.keys():
            raise ValueError("invalid transfer configuration")
        return ReportSyncConfig(**raw).validated()
    except FileNotFoundError:
        return ReportSyncConfig()


def _atomic_json(path: Path,value: dict[str,Any]) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("invalid transfer state destination")
    fd,name=tempfile.mkstemp(prefix=".report-sync-",suffix=".tmp",dir=path.parent)
    temp=Path(name)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as handle:
            json.dump(value,handle,ensure_ascii=False,indent=2,allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)


def save_config(config: ReportSyncConfig,path: Path|None=None) -> Path:
    target=path or config_path()
    _atomic_json(target,asdict(config.validated()))
    return target


def _load_state(path: Path) -> dict[str,Any]:
    try:
        # State contains compact receipts and retains history. Unlike untrusted
        # config, it has no arbitrary read cap that its own writer can exceed.
        raw=_read_local_json(path,limit=None)
        if (not isinstance(raw,dict) or raw.get("version")!=STATE_VERSION
                or not isinstance(raw.get("reports"),dict)
                or any(not isinstance(key,str) or not isinstance(row,dict)
                       for key,row in raw["reports"].items())
                or not isinstance(raw.get("repository_ids",{}),dict)
                or any(type(value) is not int or value<=0 for value in raw.get("repository_ids",{}).values())):
            raise ValueError("unsupported report sync state; preserve original")
        return raw
    except FileNotFoundError:
        return {"version":STATE_VERSION,"reports":{}}


def _scope_key(repository: str,digest: str) -> str:
    return repository.casefold()+":"+digest


def _metadata_identity(metadata):
    return hashlib.sha256(json.dumps(metadata,sort_keys=True,ensure_ascii=False,allow_nan=False,
                                     separators=(",",":")).encode("utf-8")).hexdigest()


def _retry_metadata(path,known):
    metadata=inspect_support_bundle(path)
    expected=known.get("metadata_sha256")
    if _metadata_identity(metadata)==expected:
        return metadata
    # Filename-derived session identity can change when a completed ZIP is
    # rotated. Preserve the originally recorded identity only for the same
    # content hash and otherwise identical metadata.
    original=known.get("metadata_session_id")
    if isinstance(original,str):
        metadata=dict(metadata,session_id=original)
        if _metadata_identity(metadata)==expected:
            return metadata
    raise ValueError("retry metadata no longer corresponds to recorded report")


@contextmanager
def _verified_snapshot(path: Path,digest: str,metadata: dict[str,Any]):
    """Copy the exact selected completed source to one private temporary asset."""
    if not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{64}",digest):
        raise ValueError("exact source digest required")
    with tempfile.TemporaryDirectory(prefix="jolight-private-report-") as directory:
        snapshot=Path(directory)/f"JoLightAI_Testbericht_{digest}.zip"
        sha=hashlib.sha256()
        with _stable_source(path) as source, snapshot.open("xb") as target:
            source_mtime=os.fstat(source.fileno()).st_mtime_ns
            for chunk in iter(lambda:source.read(1024*1024),b""):
                target.write(chunk)
                sha.update(chunk)
            target.flush()
            os.fsync(target.fileno())
        if sha.hexdigest()!=digest:
            raise ValueError("selected report changed")
        with zipfile.ZipFile(snapshot) as archive:
            _members(archive)
            info=archive.getinfo("diagnose/zusammenfassung.json")
            raw=_decode_json(_read_member(archive,info,5*1024*1024))
        if not raw.get("session_id"):
            # _summary derives identity from filename for older reports.
            # Keep the original validated filename context, including a known
            # earlier name on a retry after report rotation.
            stem=metadata.get("session_id")
            if (not isinstance(stem,str) or not 1<=len(stem)<=240 or "JoLightAI_Testbericht_" not in stem
                    or any(char in stem for char in ("/","\\",":","\x00")) or stem in (".","..")):
                raise ValueError("invalid filename-derived report identity")
            original=Path(directory)/(stem+".zip")
            if original!=snapshot:
                snapshot.rename(original)
                snapshot=original
        if inspect_support_bundle(snapshot)!=metadata:
            raise ValueError("selected report metadata mismatch")
        os.utime(snapshot,ns=(source_mtime,source_mtime))
        yield snapshot


class GitHubCliError(RuntimeError):pass


class GitHubCliTransport:
    """Optional original GH transport, guarded on every remote write."""

    def __init__(self,config: ReportSyncConfig,runner: Callable[...,subprocess.CompletedProcess]|None=None,*,cancelled: Callable[[],bool]|None=None):
        self.config=config.validated()
        if not self.config.enabled or not self.config.allow_private_reports or not self.config.repository:
            raise GitHubCliError("private report transfer disabled")
        self.runner=runner or subprocess.run
        self.cancelled=cancelled or (lambda:False)
        self._repository_id=None

    def _run(self,args: list[str],*,check: bool=True,timeout: int=600,input_data: str|None=None) -> subprocess.CompletedProcess:
        if self.cancelled():
            raise GitHubCliError("private transfer stopped")
        flags=getattr(subprocess,"CREATE_NO_WINDOW",0) if os.name=="nt" else 0
        env=os.environ.copy()
        env["GH_HOST"]="github.com"
        env["GH_PROMPT_DISABLED"]="1"
        try:
            result=self.runner(["gh",*args],text=True,capture_output=True,timeout=timeout,
                               creationflags=flags,input=input_data,env=env)
        except (FileNotFoundError,subprocess.TimeoutExpired) as exc:
            raise GitHubCliError("GitHub CLI unavailable or timed out") from exc
        if check and result.returncode!=0:
            # Raw CLI stderr may include paths, credentials or private content.
            raise GitHubCliError("GitHub CLI request failed")
        return result

    @property
    def _repo(self):
        return "github.com/"+self.config.repository

    def _api(self,path: str,*,check=True,method=None,payload=None):
        args=["api","--hostname","github.com",path]
        if method:
            args.extend(["--method",method])
        data=None
        if payload is not None:
            args.extend(["--input","-"])
            data=json.dumps(payload,ensure_ascii=False,allow_nan=False)
        return self._run(args,check=check,timeout=120,input_data=data)

    @staticmethod
    def _json(result):
        try:
            return _decode_json((result.stdout or "").encode("utf-8"))
        except (ValueError,TypeError,UnicodeError,RecursionError) as exc:
            raise GitHubCliError("invalid GitHub reply") from exc

    @staticmethod
    def _missing(result):
        return result.returncode!=0 and bool(re.search(r"\bHTTP\s+404\b",result.stderr or ""))

    def _require_private_repository(self):
        document=self._json(self._api(f"repos/{self.config.repository}"))
        if (not isinstance(document,dict) or document.get("private") is not True
                or document.get("visibility")!="private"
                or str(document.get("full_name","")).casefold()!=self.config.repository.casefold()
                or document.get("archived") is True
                or type(document.get("id")) is not int or document["id"]<=0):
            raise GitHubCliError("private destination identity or visibility not confirmed")
        if self._repository_id is not None and self._repository_id!=document["id"]:
            raise GitHubCliError("private repository identity changed")
        self._repository_id=document["id"]
        return document

    def _release_record(self,tag):
        result=self._api(f"repos/{self.config.repository}/releases/tags/{tag}",check=False)
        if self._missing(result):
            # The tag lookup can omit unpublished drafts. Reconcile the
            # release list before creating a new draft for this same report.
            candidates=[]
            page=1
            while True:
                rows=self._json(self._api(f"repos/{self.config.repository}/releases?per_page=100&page={page}"))
                if not isinstance(rows,list):
                    raise GitHubCliError("invalid private release listing")
                candidates.extend(row for row in rows if isinstance(row,dict) and row.get("tag_name")==tag)
                if len(rows)<100:
                    break
                page+=1
            if len(candidates)>1:
                raise GitHubCliError("ambiguous report release drafts")
            if not candidates:
                return None
            row=candidates[0]
        elif result.returncode!=0:
            raise GitHubCliError("release state unavailable")
        else:
            row=self._json(result)
        if (not isinstance(row,dict) or row.get("tag_name")!=tag
                or type(row.get("draft")) is not bool or not isinstance(row.get("assets"),list)):
            raise GitHubCliError("unverified release reply")
        return row

    def _release(self,path: Path,digest: str,metadata: dict[str,Any]) -> tuple[str,str]:
        tag=f"jolight-report-{digest[:16]}"
        marker=f"SHA-256: {digest}"
        def matching(row):
            return len([a for a in row["assets"] if isinstance(a,dict)
                        and a.get("digest")=="sha256:"+digest and a.get("state")=="uploaded"
                        and a.get("size")==path.stat().st_size])==1
        self._require_private_repository()
        existing=self._release_record(tag)
        if existing is None:
            self._require_private_repository()
            # Attach the verified asset while the release is still a draft.
            # Immutable releases cannot accept new assets after publication.
            self._run(["release","create",tag,"--repo",self._repo,"--draft",
                       "--title",f"JoLight Testbericht {digest[:16]}","--notes",marker,"--latest=false"])
            existing=self._release_record(tag)
            if existing is None or existing["draft"] is not True:
                raise GitHubCliError("new draft release not confirmed")
        if not matching(existing):
            if (existing["assets"] or marker not in str(existing.get("body","")).splitlines()
                    or (not existing["draft"] and existing.get("immutable") is True)):
                raise GitHubCliError("existing release not proved to contain the selected report")
            self._require_private_repository()
            self._run(["release","upload",tag,str(path),"--repo",self._repo])
            existing=self._release_record(tag)
            if not existing or not matching(existing):
                raise GitHubCliError("release asset digest not confirmed")
        if existing["draft"]:
            self._require_private_repository()
            self._run(["release","edit",tag,"--draft=false","--latest=false","--repo",self._repo])
            existing=self._release_record(tag)
        if not existing or existing["draft"] or not matching(existing):
            raise GitHubCliError("published private release asset not confirmed")
        return tag,existing.get("html_url","")

    def _put_repository_file(self,path: str,content: bytes,message: str,*,replace_latest=False) -> str:
        relative=PurePosixPath(path)
        if (relative.is_absolute() or any(x in ("",".","..") for x in path.split("/"))
                or not re.fullmatch(r"(?:inbox|reports)/[A-Za-z0-9._/-]+",path)):
            raise ValueError("invalid private report destination path")
        self._require_private_repository()
        route=f"repos/{self.config.repository}/contents/{path}"
        existing=self._api(route,check=False)
        payload={"message":message,"content":base64.b64encode(content).decode("ascii")}
        expected=hashlib.sha1(b"blob "+str(len(content)).encode()+b"\0"+content).hexdigest()
        if existing.returncode==0:
            row=self._json(existing)
            if not isinstance(row,dict) or row.get("type")!="file" or not re.fullmatch(r"[a-f0-9]{40}",str(row.get("sha",""))):
                raise GitHubCliError("unverified repository file")
            if row["sha"]==expected:
                return str(row.get("html_url") or "")
            if not replace_latest or path!="reports/latest.json":
                raise GitHubCliError("existing evidence differs; it will not be overwritten")
            try:
                prior_bytes=base64.b64decode(row["content"].replace("\n","").replace("\r",""),validate=True)
                prior_sha=hashlib.sha1(b"blob "+str(len(prior_bytes)).encode()+b"\0"+prior_bytes).hexdigest()
                if prior_sha!=row["sha"]:
                    raise ValueError("latest pointer content does not match hash")
                previous=_decode_json(prior_bytes)
            except (KeyError,ValueError,TypeError) as exc:
                raise GitHubCliError("existing latest pointer cannot be verified") from exc
            if not isinstance(previous,dict) or previous.get("format")!="jolight-latest-report-v1":
                raise GitHubCliError("existing latest pointer belongs to another format")
            current=_decode_json(content)
            old_time=previous.get("source_mtime_ns")
            new_time=current.get("source_mtime_ns")
            if type(new_time) is not int:
                raise GitHubCliError("latest pointer has no source ordering")
            if type(old_time) is not int:
                if previous.get("sha256")!=current.get("sha256"):
                    return str(row.get("html_url") or "")
            elif (old_time,str(previous.get("sha256",""))) >= (new_time,str(current.get("sha256",""))):
                return str(row.get("html_url") or "")
            payload["sha"]=row["sha"]
        elif not self._missing(existing):
            raise GitHubCliError("repository file state unavailable")
        self._require_private_repository()
        result=self._json(self._api(route,method="PUT",payload=payload))
        written=result.get("content") if isinstance(result,dict) else None
        if not isinstance(written,dict) or written.get("sha")!=expected:
            raise GitHubCliError("repository file hash not confirmed")
        return str(written.get("html_url") or "")

    def _commit_inbox(self,tag,digest,metadata,release_url):
        name=re.sub(r"[^A-Za-z0-9_.-]+","_",_sanitize_secret_text(metadata["session_id"])).strip("._")[:96] or digest[:16]
        document={"format":"jolight-codex-inbox-v1","sha256":digest,"release_tag":tag,
                  "release_url":release_url,"analysis_status":"new",
                  "codex_instruction":"Suggested analysis only; no execution authorization.",
                  "summary":_sanitize_structured_value(metadata)}
        data=(json.dumps(document,ensure_ascii=False,sort_keys=True,allow_nan=False)+"\n").encode()
        return self._put_repository_file(f"inbox/{name}__{digest[:12]}.json",data,"JoLight private report inbox")

    def _commit_analysis_package(self,path,digest,metadata):
        report_id,files=build_analysis_package(path,metadata,digest)
        base=f"reports/{report_id}"
        for relative,data in files.items():
            if relative!="analysis-package.json":
                self._put_repository_file(f"{base}/{relative}",data,"JoLight private report analysis")
        package_url=self._put_repository_file(f"{base}/analysis-package.json",files["analysis-package.json"],"JoLight private report manifest")
        latest=(json.dumps({"format":"jolight-latest-report-v1","report_id":report_id,
                            "path":base,"sha256":digest,"session_id":_sanitize_structured_value(metadata["session_id"]),
                            "source_mtime_ns":path.stat().st_mtime_ns},
                           ensure_ascii=False,sort_keys=True)+"\n").encode()
        self._put_repository_file("reports/latest.json",latest,"JoLight private latest report",replace_latest=True)
        return report_id,package_url

    def upload_analysis(self,path: Path,digest: str,metadata: dict[str,Any]) -> tuple[str,str]:
        self._require_private_repository()
        with _verified_snapshot(path,digest,metadata) as snapshot:
            return self._commit_analysis_package(snapshot,digest,metadata)

    def _ensure_issue(self,tag,metadata,release_url):
        if not self.config.create_issue:
            return ""
        self._require_private_repository()
        marker=f"<!-- {tag} -->"
        result=self._run(["issue","list","--repo",self._repo,"--state","all","--search",tag,
                          "--json","url,body","--limit","20"],timeout=60)
        rows=self._json(result)
        if not isinstance(rows,list):
            raise GitHubCliError("private issue state not confirmed")
        for item in rows:
            if isinstance(item,dict) and marker in str(item.get("body","")):
                return str(item.get("url") or "")
        self._require_private_repository()
        result=self._run(["issue","create","--repo",self._repo,"--title",f"JoLight Testbericht {tag}",
                          "--body",f"Privater Testbericht: {release_url}\n\n{marker}"],timeout=120)
        return (result.stdout or "").strip()

    def upload(self,path: Path,digest: str,metadata: dict[str,Any]) -> dict[str,str]:
        self._require_private_repository()
        with _verified_snapshot(path,digest,metadata) as snapshot:
            tag,release_url=self._release(snapshot,digest,metadata)
            report_id="";analysis_url="";analysis_error=""
            try:
                report_id,analysis_url=self._commit_analysis_package(snapshot,digest,metadata)
            except Exception:
                analysis_error="analysis package transfer not confirmed"
            inbox_url=self._commit_inbox(tag,digest,metadata,release_url)
            issue_url=self._ensure_issue(tag,metadata,release_url)
            return {"tag":tag,"release_url":release_url,"inbox_url":inbox_url,"issue_url":issue_url,
                    "report_id":report_id,"analysis_url":analysis_url,"analysis_error":analysis_error}


class ReportSyncEngine:
    """Original single scan/retry path, explicitly scoped to a local directory."""
    def __init__(self,*,reports_dir: Path|None=None,state_file: Path|None=None,
                 transport_factory: Callable[[ReportSyncConfig],Any]=GitHubCliTransport,
                 cancelled: Callable[[],bool]|None=None):
        self.reports_dir=reports_dir
        self.state_file=state_file or state_path()
        self.transport_factory=transport_factory
        self.cancelled=cancelled or (lambda:False)

    def sync_once(self,config: ReportSyncConfig) -> list[dict[str,Any]]:
        config=config.validated()
        if not config.enabled or self.cancelled():
            return []
        reports_dir=self.reports_dir or (Path(config.reports_directory) if config.reports_directory else None)
        if reports_dir is None or not reports_dir.is_dir() or reports_dir.is_symlink():
            raise ValueError("explicit regular report directory required")
        self.state_file.parent.mkdir(parents=True,exist_ok=True)
        lock_file=self.state_file.with_name(f".{self.state_file.name}.lock")
        if lock_file.is_symlink() or (lock_file.exists() and not lock_file.is_file()):
            raise ValueError("invalid report sync lock")
        with _advisory_file_lock(self.state_file):
            return self._sync_locked(config,reports_dir)

    def _sync_locked(self,config,reports_dir):
        state=_load_state(self.state_file); reports=dict(state["reports"])
        events=[]; now=time.time()
        transport=(GitHubCliTransport(config,cancelled=self.cancelled)
                   if self.transport_factory is GitHubCliTransport else self.transport_factory(config))
        if isinstance(transport,GitHubCliTransport):
            try:
                repo_id=transport._require_private_repository()["id"]
                identities=dict(state.get("repository_ids") or {})
                old_id=identities.get(config.repository.casefold())
                if old_id is not None and old_id!=repo_id:
                    raise GitHubCliError("private repository identity changed since previous scan")
                identities[config.repository.casefold()]=repo_id
                state.update(repository_ids=identities,last_error="")
                _atomic_json(self.state_file,state)
            except GitHubCliError:
                state.update(last_scan_at=time.time(),last_error="private destination not confirmed")
                _atomic_json(self.state_file,state)
                return []
        paths=[]
        for path in reports_dir.glob("*.zip"):
            try:
                st=path.lstat()
                if stat.S_ISREG(st.st_mode):
                    paths.append((st.st_mtime_ns,path.name,path))
            except OSError:
                continue
        paths.sort()
        for _,_,path in paths:
            if self.cancelled():
                break
            if "JoLightAI_Testbericht_" not in path.name:
                continue
            path_key=_scope_key(config.repository,"path:"+path.name)
            key=path_key
            try:
                if config.stable_file_seconds>0 and now-path.stat().st_mtime<config.stable_file_seconds:
                    continue
                digest=report_sha256(path)
                key=_scope_key(config.repository,digest)
                retired_path=reports.pop(path_key,None)
                known=dict(reports.get(key) or {})
                if known.get("status")=="uploaded":
                    if known.get("analysis_status") not in {"failed","pending"}:
                        if retired_path is not None:
                            state.update(version=STATE_VERSION,last_scan_at=time.time(),reports=reports)
                            _atomic_json(self.state_file,state)
                        continue
                    try:
                        report_id,url=transport.upload_analysis(path,digest,_retry_metadata(path,known))
                        known.update(analysis_status="uploaded",analysis_error="",report_id=report_id,analysis_url=url)
                    except Exception:
                        known.update(analysis_status="failed",analysis_error="analysis transfer not confirmed")
                    reports[key]=known
                    events.append({"sha256":digest,**known})
                else:
                    metadata=inspect_support_bundle(path)
                    result=transport.upload(path,digest,metadata)
                    analysis_error=str(result.get("analysis_error") or "")
                    # Persist compact identity/receipt data, not multi-megabyte
                    # copied report diagnostics. Re-read the same hashed ZIP
                    # when a compact analysis package must be retried.
                    compact={key:str(result.get(key) or "")[:2048] for key in
                             ("tag","release_url","inbox_url","issue_url","report_id","analysis_url","analysis_error")}
                    session=metadata["session_id"]
                    record={"status":"uploaded","file_name":path.name,"uploaded_at":time.time(),
                            "repository":config.repository,"metadata_sha256":_metadata_identity(metadata),
                            "metadata_session_id":session if len(session)<=240 else None,**compact,
                            "analysis_status":"failed" if analysis_error else "uploaded"}
                    reports[key]=record
                    events.append({"sha256":digest,**record})
            except Exception:
                record={"status":"failed","file_name":path.name,"last_attempt_at":time.time(),
                        "error":"report transfer not confirmed","repository":config.repository}
                reports[key]=record;events.append({"key":key,**record})
            state.update(version=STATE_VERSION,last_scan_at=time.time(),reports=reports)
            _atomic_json(self.state_file,state)
        if not paths:
            state.update(version=STATE_VERSION,last_scan_at=time.time(),reports=reports)
            _atomic_json(self.state_file,state)
        return events


class ReportSyncService:
    def __init__(self):
        self._stop=threading.Event()
        self._thread: threading.Thread|None=None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        config=load_config()
        if not config.enabled or not config.reports_directory:
            raise ValueError("explicit enabled private scope and reports directory required")
        self._stop.clear()
        self._thread=threading.Thread(target=self._run,args=(config,),name="JoLight-report-sync",daemon=True)
        self._thread.start()

    def _run(self,config):
        def cancelled():
            if self._stop.is_set():
                return True
            try:
                return load_config()!=config
            except (OSError,ValueError):
                return True
        while not cancelled():
            try:
                ReportSyncEngine(cancelled=cancelled).sync_once(config)
            except (OSError,KnowledgeError):
                # Transient local I/O or another owner of this state: retry.
                pass
            except ValueError:
                return
            self._stop.wait(config.scan_interval_seconds)

    def stop(self) -> bool:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        return not (self._thread and self._thread.is_alive())


def sync_status() -> dict[str,Any]:
    config=load_config();state=_load_state(state_path())
    prefix=config.repository.casefold()+":"
    rows=[dict(value) for key,value in state["reports"].items() if key.startswith(prefix)]
    return {"enabled":config.enabled,"repository":config.repository,
            "uploaded":sum(row.get("status")=="uploaded" for row in rows),
            "failed":sum(row.get("status")=="failed" for row in rows),
            "analysis_pending":sum(row.get("status")=="uploaded" and row.get("analysis_status") in {"failed","pending"} for row in rows),
            "analysis_failed":sum(row.get("status")=="uploaded" and row.get("analysis_status")=="failed" for row in rows),
            "last_scan_at":state.get("last_scan_at"),"last_error":state.get("last_error",""),"config_path":str(config_path()),
            "reports_directory":config.reports_directory}
