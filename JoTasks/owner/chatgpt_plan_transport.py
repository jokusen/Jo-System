"""Bounded direct HTTPS transport candidate; current dispatch gate stays closed.

The private exchange has no queue authority. Only the existing owner may
eventually call an accepted transport after a durable, scope-bound claim.
No public live invocation or credential access is enabled by this module.
"""
import json
import hashlib
import os
import re
import stat
import subprocess
import threading
import time
from pathlib import Path

import chatgpt_plan_responses as protocol

CURL = "/usr/bin/curl"
RELEASE = Path("/usr/local/lib/jotasks-runner/release.json")
MANAGED = Path("/opt/jotasks-managed")
ENV = {"PATH": "/usr/bin:/bin", "LANG": "C"}
TOKEN = re.compile(r"[!-~]{1,65536}\Z")


def _namespace_owner():
    """Only the observed one-to-one unprivileged user namespace qualifies."""
    uid=os.getuid()
    if uid==0 or os.geteuid()!=uid:
        raise ValueError("UNTRUSTED_TRANSPORT")
    rows=Path("/proc/self/uid_map").read_text().splitlines()
    overflow=int(Path("/proc/sys/kernel/overflowuid").read_text().strip())
    if (len(rows)!=1 or rows[0].split()!=[str(uid),str(uid),"1"]
            or overflow in (0,uid) or not 0<overflow<2**32-1):
        raise ValueError("UNTRUSTED_TRANSPORT")
    return overflow


def _sealed_parents(path, owner):
    # The kernel overflow UID is NOT a root-ownership attestation. The
    # fixed root-managed anchor must also be inaccessible for user writes.
    for folder in path.parents:
        st=folder.lstat()
        if (not stat.S_ISDIR(st.st_mode) or st.st_uid!=owner
                or st.st_mode&0o022 or os.access(folder,os.W_OK)):
            raise ValueError("UNTRUSTED_TRANSPORT")


def _sealed_bytes(path, owner, limit):
    _sealed_parents(path,owner)
    if os.access(path,os.W_OK):
        raise ValueError("UNTRUSTED_TRANSPORT")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=owner or st.st_mode&0o022
                or st.st_nlink!=1 or not 1<=st.st_size<=limit):
            raise ValueError("UNTRUSTED_TRANSPORT")
        raw=f.read(st.st_size+1)
        end=os.fstat(f.fileno())
    def identity(v):
        return (v.st_dev,v.st_ino,v.st_mode,v.st_uid,v.st_size,v.st_ctime_ns)
    if len(raw)!=st.st_size or identity(end)!=identity(st) or identity(path.lstat())!=identity(st):
        raise ValueError("UNTRUSTED_TRANSPORT")
    return raw,st


def _namespace_curl(path):
    owner=_namespace_owner()
    raw,_=_sealed_bytes(RELEASE,owner,65536)
    manifest=json.loads(raw,object_pairs_hook=protocol.unique,parse_constant=protocol.nonfinite)
    if type(manifest) is not dict:
        raise ValueError("UNTRUSTED_TRANSPORT")
    head=manifest.get("owner_head")
    if (type(head) is not str or not re.fullmatch("[0-9a-f]{40}",head)
            or set(manifest)!={"owner_head","files","hardware_action"}
            or manifest["hardware_action"]!="NONE"):
        raise ValueError("UNTRUSTED_TRANSPORT")
    expected=MANAGED/"releases"/head
    alias=MANAGED/"owner"
    _sealed_parents(expected/"chatgpt_plan_transport.py",owner)
    _sealed_parents(alias,owner)
    a=alias.lstat()
    if (not stat.S_ISLNK(a.st_mode) or a.st_uid!=owner or alias.readlink()!=expected
            or Path(__file__).resolve().parent!=expected):
        raise ValueError("UNTRUSTED_TRANSPORT")
    proof=RELEASE.with_name("curl-transport.json")
    raw,_=_sealed_bytes(proof,owner,4096)
    if type(manifest["files"]) is not dict or "curl-transport.json" not in manifest["files"]:
        raise ValueError("UNTRUSTED_TRANSPORT")
    entry=manifest["files"]["curl-transport.json"]
    if (type(entry) is not dict or set(entry)!={"source","sha256","size"}
            or type(entry["size"]) is not int or entry["size"]!=len(raw)
            or entry["sha256"]!=hashlib.sha256(raw).hexdigest()):
        raise ValueError("UNTRUSTED_TRANSPORT")
    value=json.loads(raw,object_pairs_hook=protocol.unique,parse_constant=protocol.nonfinite)
    binary,st=_sealed_bytes(path,owner,8388608)
    expected_proof=dict(schema="jotasks-root-curl-attestation-v1",owner_head=head,
        path=CURL,host_uid=0,device=st.st_dev,inode=st.st_ino,
        mode=stat.S_IMODE(st.st_mode),size=st.st_size,ctime_ns=st.st_ctime_ns,
        sha256=hashlib.sha256(binary).hexdigest())
    if (type(value) is not dict or value!=expected_proof
            or any(type(value[k]) is not int for k in ("host_uid","device","inode","mode","size","ctime_ns"))
            or not st.st_mode&0o111):
        raise ValueError("UNTRUSTED_TRANSPORT")


def _version():
    p = Path(CURL)
    s = p.stat()
    if not stat.S_ISREG(s.st_mode) or s.st_mode & 0o022:
        raise ValueError("UNTRUSTED_TRANSPORT")
    if s.st_uid != 0:
        # Never accept an overflow UID by itself. A root-generated, sealed
        # exact-file attestation is mandatory in the installed owner namespace.
        _namespace_curl(p)
    result = subprocess.run([CURL, "-q", "--version"], env=ENV, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=3, check=False)
    m = re.match(rb"curl (\d+)\.(\d+)\.(\d+) ", result.stdout)
    if result.returncode or not m or tuple(map(int, m.groups())) < (8, 4, 0):
        raise ValueError("TRANSPORT_SIZE_BOUND_UNAVAILABLE")


def _arguments(bound, model):
    # Fixed endpoint, no redirects, no config/environment proxy, no retries.
    # Only the existing immutable non-secret prompt is in process arguments.
    body = json.dumps(protocol.request_body(bound, model), ensure_ascii=True,
                      separators=(",", ":"), sort_keys=True)
    return [CURL, "-q", "--silent", "--fail", "--proto", "=https",
            "--noproxy", "*", "--proxy", "", "--max-redirs", "0",
            "--retry", "0", "--connect-timeout", "10",
            "--max-time", str(protocol.MAX_SECONDS),
            "--max-filesize", str(protocol.MAX_STREAM),
            "--request", "POST", "--header", "@-",
            "--header", "Content-Type: application/json",
            "--header", "Accept: text/event-stream",
            "--data-binary", body, "--write-out", "%{stderr}%{http_code}\t%{content_type}\n",
            protocol.ENDPOINT]


def _communicate_transfer(proc, args, header, cancel, deadline):
    """One already-started child. Never re-send its input or spawn a retry."""
    try:
        pending = header
        while True:
            if cancel is not None and cancel.is_set():
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(CURL, protocol.MAX_SECONDS+1)
            try:
                out, err = proc.communicate(input=pending, timeout=min(.1, remaining))
                if cancel is not None and cancel.is_set():
                    return None
                return subprocess.CompletedProcess(args, proc.returncode, out, err)
            except subprocess.TimeoutExpired:
                pending = None
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=2)


def _confirmed_missing_content_type(raw, metadata):
    """Compatibility candidate: only absent MIME in the same HTTP 200 response.

    The official Sign in with ChatGPT DevKit documents this route's missing
    Content-Type. Do not treat unknown, malformed, empty-valued, duplicate,
    or conflicting headers as absence. No persisted diagnostic is trusted.
    The existing complete transcript validator remains mandatory.
    """
    if metadata != b"200\t\n":
        return False
    from diagnostics.offline_http_metadata.response_metadata_capture import parse_capture
    from diagnostics.offline_http_metadata.response_metadata_binding import _final_block
    try:
        binding, headers = _final_block(parse_capture(raw), 200)
        return binding == "MATCHED" and not any(
            key.lower() == "content-type" for key, _ in headers)
    except (ValueError, TypeError, UnicodeError):
        return False


def _run_transfer(args, header, cancel=None, *, diagnostic=None):
    """Stop only our own curl process; never imply remote cancellation.

    Optional metadata uses the same child and transfer. No extra HTTP request,
    on-disk raw header file, retry, or change to the acceptance predicate.
    """
    if diagnostic is None and cancel is None:
        return subprocess.run(args, input=header, env=ENV, capture_output=True,
                              timeout=protocol.MAX_SECONDS+1, check=False)
    if cancel is not None and cancel.is_set():
        return None
    deadline = time.monotonic() + protocol.MAX_SECONDS + 1
    if diagnostic is None:
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=ENV) as proc:
            return _communicate_transfer(proc, args, header, cancel, deadline)

    from diagnostics.offline_http_metadata.response_metadata_pipe import collect
    read, write = os.pipe()
    captured = []
    def drain():
        try:
            captured.append(collect(read, timeout=protocol.MAX_SECONDS+1))
        except (OSError,ValueError,TypeError):
            captured.append(("READ_ERROR",None))
        finally:
            os.close(read)
    reader = threading.Thread(target=drain, daemon=True)
    started = False
    try:
        reader.start()
        started = True
        child_args = args[:-1] + ["--dump-header","/dev/fd/"+str(write),args[-1]]
        # Cancellation before spawn still prevents the actual request.
        if cancel is not None and cancel.is_set():
            return None
        with subprocess.Popen(child_args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=ENV, pass_fds=(write,)) as proc:
            os.close(write)
            write = None
            result = _communicate_transfer(proc, args, header, cancel, deadline)
    finally:
        if write is not None:
            os.close(write)
        if started:
            reader.join(timeout=2)
        else:
            os.close(read)
    if result is not None:
        raw = (captured[0][1] if not reader.is_alive() and len(captured)==1
               and captured[0][0]=="COMPLETE" else None)
        # Separate, best-effort diagnostic publication; no raw headers or
        # correlation metadata are returned to the normal job receipt.
        # This boolean comes from the same child's bounded header pipe, not
        # from a diagnostic file, provider text, or diagnostic.record().
        result.confirmed_missing_content_type = _confirmed_missing_content_type(raw, result.stderr)
        diagnostic.record(raw, result.stderr)
    return result


# Fixed diagnostics; no provider-controlled string is ever copied to a receipt.
_STREAM_REASONS = frozenset({
    "CHUNK", "CONTENT_PART", "DELTA", "DUPLICATE_EVENT_NAME", "DUPLICATE_KEY",
    "EMPTY_EVENT", "EVENT", "EVENT_AFTER_TERMINAL", "EVENT_LIMIT",
    "EVENT_TYPE_MISMATCH", "FINAL_TEXT_MISMATCH", "INCOMPLETE_STREAM",
    "LINE_LIMIT", "LOCAL_DEADLINE", "MESSAGE", "MESSAGE_BINDING",
    "MISSING_CREATED", "MODEL", "NONFINITE", "OUTPUT_ITEM", "OUTPUT_ITEMS",
    "OUTPUT_USAGE_EXCEEDS_ACCEPTANCE", "PROFILE", "PROVIDER_NOT_COMPLETED",
    "RESPONSE_BINDING", "RESPONSE_ID", "RESPONSE_POLICY", "START_STATUS",
    "STREAM_LIMIT", "TERMINAL_STATUS", "TEXT_BINDING", "TEXT_DONE_MISMATCH",
    "TEXT_LIMIT", "TOOL_OR_OTHER_OUTPUT", "UNSUPPORTED_EVENT",
    "UNSUPPORTED_SSE_FIELD", "USAGE", "REASONING_BINDING",
    "UNSUPPORTED_EVENT_ANNOTATION", "UNSUPPORTED_EVENT_REFUSAL",
    "UNSUPPORTED_EVENT_COMPACTION", "UNSUPPORTED_EVENT_AUDIO", "UNSUPPORTED_EVENT_TOOL",
}) | frozenset(protocol.OTHER_EVENT_CODES.values())
_EVENT_FINGERPRINT = re.compile(r"SSE_UNSUPPORTED_EVENT_FINGERPRINT_[0-9a-f]{64}",re.ASCII)
_CANDIDATE_REASONS = frozenset({
    "AI_REQUEST_CHANGED", "AI_RESPONSE_LIMIT", "AI_RESPONSE_SCOPE_MISMATCH",
    "AI_SOURCE_STRUCTURE", "DUPLICATE_AI_RESPONSE_KEY",
    "INVALID_AI_EVALUATION_PROFILE", "INVALID_AI_RESPONSE",
    "INVALID_AI_TASK_BINDING",
})
DIAGNOSTICS = frozenset({
    "SESSION_FORMAT", "CURL_PREFLIGHT", "AUTHORITY_RECHECK", "TRANSFER_CANCELLED",
    "DNS", "CONNECT", "TIMEOUT", "TLS", "SIZE_LIMIT", "HTTP_AUTH",
    "HTTP_RATE_LIMIT", "HTTP_OTHER", "CURL_OTHER", "RESPONSE_SIZE",
    "RESPONSE_FORMAT", "STREAM_REJECTED", "STREAM_CANDIDATE_INVALID",
    "STREAM_JSON", "LOCAL_TRANSFER_ERROR", "UNKNOWN",
}) | frozenset("SSE_"+reason for reason in _STREAM_REASONS) \
   | frozenset("CANDIDATE_"+reason for reason in _CANDIDATE_REASONS) \
   | frozenset("HTTP_"+str(code) for code in range(400,600))


# Closed diagnostic grammar: only numeric HTTP status and fixed labels.
# Neither the received MIME string nor any response text is copied.
_FORMAT_TYPES = ("SSE", "JSON", "HTML", "TEXT", "BINARY", "ABSENT", "OTHER", "UNKNOWN")
_FORMAT_BODIES = ("EMPTY", "SSE", "HTML", "JSON_DETAIL", "JSON_ERROR",
    "JSON_RESPONSE", "JSON_OTHER", "JSON_INVALID", "OTHER", "UNKNOWN")
_FORMAT_ERRORS = {
    "subscription_sharing_user_not_eligible": "NOT_ELIGIBLE",
    "subscription_sharing_usage_limit_exceeded": "USAGE_LIMIT",
    "subscription_sharing_usage_unavailable": "USAGE_UNAVAILABLE",
    "subscription_sharing_unsupported_capability": "UNSUPPORTED_CAPABILITY",
    "subscription_sharing_route_not_supported": "ROUTE_NOT_SUPPORTED",
    "subscription_sharing_invalid_user": "INVALID_USER",
    "chatpass_v2_scope_not_authorized": "SCOPE_NOT_AUTHORIZED",
    "chatpass_v2_invalid_authorization_context": "INVALID_AUTH_CONTEXT",
    "subscription_sharing_user_unavailable": "USER_UNAVAILABLE",
}
_FORMAT_CODE = re.compile(
    r"RESPONSE_FORMAT_(EXACT|EXTRA_STDERR|UNPARSED)_HTTP_(000|[1-5][0-9]{2})_TYPE_("
    + "|".join(_FORMAT_TYPES) + r")_BODY_(" + "|".join(_FORMAT_BODIES)
    + r")_ERROR_(" + "|".join(("NONE", "OTHER", *_FORMAT_ERRORS.values())) + r")",
    re.ASCII)


def diagnostic(value):
    if type(value) is str and len(value)<=192 and (
            value in DIAGNOSTICS or _FORMAT_CODE.fullmatch(value)
            or _EVENT_FINGERPRINT.fullmatch(value)):
        return value
    return "UNKNOWN"


def _response_format_diagnostic(stderr, body):
    """Classify a rejected bounded response without changing its acceptance."""
    status, mime, meta = "000", "UNKNOWN", "UNPARSED"
    if len(stderr)<=1024:
        # Metadata is emitted by curl at the end. Any preceding stderr is
        # classified, not trusted as a successful response or persisted.
        match = re.search(rb"(?:^|\n)(000|[1-5][0-9]{2})\t([^\r\n]{0,256})\n\Z",stderr)
        if match:
            status=match[1].decode("ascii")
            meta="EXACT" if match.start(1)==0 else "EXTRA_STDERR"
            media=match[2].split(b";",1)[0].strip().lower()
            mime={b"text/event-stream":"SSE",b"application/json":"JSON",
                  b"application/problem+json":"JSON",b"text/html":"HTML",
                  b"text/plain":"TEXT",b"application/octet-stream":"BINARY",
                  b"":"ABSENT"}.get(media,"OTHER")
    shape,error="UNKNOWN","NONE"
    if len(body)<=protocol.MAX_STREAM:
        raw=body.lstrip()
        if not raw:
            shape="EMPTY"
        elif raw.startswith((b"event:",b"data:",b":")):
            shape="SSE"
        elif raw[:32].lower().startswith((b"<!doctype html",b"<html")):
            shape="HTML"
        elif raw.startswith((b"{",b"[")):
            try:
                obj=json.loads(raw,object_pairs_hook=protocol.unique,
                               parse_constant=protocol.nonfinite)
                shape="JSON_OTHER"
                if type(obj) is dict:
                    if "error" in obj:
                        shape="JSON_ERROR"
                        e=obj["error"]
                        code=e.get("code") if type(e) is dict else None
                        error=_FORMAT_ERRORS.get(code,"OTHER") if type(code) is str else "OTHER"
                    elif "detail" in obj:
                        shape="JSON_DETAIL"
                    elif obj.get("object")=="response":
                        shape="JSON_RESPONSE"
            except (ValueError,TypeError,UnicodeError,RecursionError):
                shape="JSON_INVALID"
        else:
            shape="OTHER"
    return diagnostic(f"RESPONSE_FORMAT_{meta}_HTTP_{status}_TYPE_{mime}_BODY_{shape}_ERROR_{error}")


def _failure(state, code):
    return {"state": state, "candidate": None, "diagnostic": diagnostic(code)}


def _curl_failure(result, *, oversized=False):
    # Only an exact bounded numeric status is inspected, never raw content.
    match = re.fullmatch(rb"([0-9]{3})\t[^\r\n]{0,256}\n", result.stderr) if len(result.stderr) <= 1024 else None
    status = int(match[1]) if match else 0
    rc = result.returncode
    # Preserve the existing failure states and rate-limit handling exactly.
    if result.stderr[:3] == b"429":
        return _failure("RATE_LIMITED", "HTTP_RATE_LIMIT")
    if result.stderr[:3] in (b"401", b"403"):
        return _failure("ACCESS_UNAVAILABLE", "HTTP_AUTH")
    if oversized:
        return _failure("TRANSFER_UNCERTAIN", "RESPONSE_SIZE")
    if 400 <= status < 600:
        code = "HTTP_"+str(status)
    else:
        code = {5:"DNS",6:"DNS",7:"CONNECT",28:"TIMEOUT",35:"TLS",
                51:"TLS",58:"TLS",60:"TLS",77:"TLS",83:"TLS",
                90:"TLS",91:"TLS",63:"SIZE_LIMIT"}.get(rc,
                    "HTTP_OTHER" if rc == 22 else "CURL_OTHER")
    return _failure("TRANSFER_UNCERTAIN", code)


def _exchange(bound, model, token, *, before_post=None, cancel=None, diagnostic=None):
    """Single bounded transfer. Failure diagnostics contain no raw provider data."""
    if diagnostic is not None and not diagnostic.claim_for_transfer(bound, model):
        return _failure("TRANSFER_UNCERTAIN", "AUTHORITY_RECHECK")
    args = _arguments(bound, model)
    if type(token) is not str or not TOKEN.fullmatch(token):
        return _failure("INVALID_SESSION", "SESSION_FORMAT")
    try:
        _version()
    except (OSError, ValueError, TypeError, KeyError, UnicodeError,
            RecursionError, subprocess.SubprocessError):
        return _failure("TRANSFER_UNCERTAIN", "CURL_PREFLIGHT")
    try:
        if before_post is not None:
            before_post()
    except (OSError, ValueError, TypeError, KeyError, UnicodeError,
            RecursionError, subprocess.SubprocessError):
        return _failure("TRANSFER_UNCERTAIN", "AUTHORITY_RECHECK")
    try:
        header = ("Authorization: Bearer "+token+"\n").encode("ascii")
        if diagnostic is None:
            r = _run_transfer(args, header, cancel)
        else:
            r = _run_transfer(args, header, cancel, diagnostic=diagnostic)
        if r is None:
            return _failure("TRANSFER_CANCELLED_LOCALLY", "TRANSFER_CANCELLED")
        oversized = len(r.stdout) > protocol.MAX_STREAM or len(r.stderr) > 1024
        if r.returncode or oversized:
            return _curl_failure(r, oversized=oversized)
        m = re.fullmatch(rb"200\ttext/event-stream(?:;[^\r\n]{1,256})?\n", r.stderr, re.I)
        missing = (diagnostic is not None and r.stderr == b"200\t\n"
                   and getattr(r, "confirmed_missing_content_type", False) is True)
        if not m and not missing:
            return _failure("TRANSFER_UNVERIFIED", _response_format_diagnostic(r.stderr,r.stdout))
        parsed = protocol.parse_transcript([r.stdout], bound, model)
        return {"state": "TRANSCRIPT_PARSED", "candidate": parsed["candidate"],
                "reported_usage": parsed["reported_usage"],
                "response_id": parsed["response_id"], "dispatch_authorized": False}
    except protocol.SubscriptionLimit:
        return _failure("RATE_LIMITED", "HTTP_RATE_LIMIT")
    except protocol.Rejected as exc:
        # Match only known constants; any unknown or hostile string is dropped.
        reason = str(exc)
        code = "SSE_"+reason if reason in _STREAM_REASONS else "STREAM_REJECTED"
        if type(exc) is protocol.UnsupportedEvent and _EVENT_FINGERPRINT.fullmatch("SSE_"+reason):
            code = "SSE_"+reason
        return _failure("TRANSFER_UNCERTAIN", code)
    except json.JSONDecodeError:
        return _failure("TRANSFER_UNCERTAIN", "STREAM_JSON")
    except subprocess.TimeoutExpired:
        return _failure("TRANSFER_UNCERTAIN", "TIMEOUT")
    except ValueError as exc:
        reason = str(exc)
        code = ("CANDIDATE_"+reason if reason in _CANDIDATE_REASONS
                else "STREAM_CANDIDATE_INVALID")
        return _failure("TRANSFER_UNCERTAIN", code)
    except (OSError, TypeError, KeyError, UnicodeError,
            RecursionError, subprocess.SubprocessError):
        return _failure("TRANSFER_UNCERTAIN", "LOCAL_TRANSFER_ERROR")


def execute(bound, model):
    """Existing policy explicitly denies inference before any credential/I/O."""
    return protocol.readiness(bound, model)
