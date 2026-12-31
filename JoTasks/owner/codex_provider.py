"""JoTasks P0: bounded, read-only Codex CLI provider smoke-test adapter.

This is *not* a source-code editing executor. It does not write JoTasks SQLite,
contact GitHub, or register an ingress. Only a trusted JoTasks owner should
instantiate it, and only with an operator-pinned CLI and private scratch root.
A writable capability requires a separate approval/sandbox implementation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import ast
import re
import shutil
import os
import errno
import pty
from pathlib import Path
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tty
import codex_native

PROMPT = "Keine Tools verwenden oder Dateien lesen. Antworte ausschließlich mit CODEX_OK."
EXPECTED = "CODEX_OK"
MAX_EVENT_BYTES = 8192
MAX_STREAM_BYTES = 65536
MAX_EVENTS = 300


@dataclass(frozen=True)
class ProbeReceipt:
    status: str
    reason: str
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    source: str = field(default="", repr=False)
    # Explicitly bounded, non-content telemetry. No raw model JSONL, secrets, paths, stderr or thread IDs.
    child_exit_class: str = "UNOBSERVED"
    stdout_bytes: int = 0
    stderr_bytes: int = 0
    jsonl_events: int = 0
    launch_kind: str = "UNRESOLVED"
    # Fixed enum only; never expose raw JSONL event items, arguments, or text.
    forbidden_item_class: str = "NONE"
    # Only validated canonical smoke source, never arbitrary model text.


def _trusted_cli(path: Path) -> bool:
    if not path.is_absolute():
        return False
    try:
        real = path.resolve(strict=True)
        st = real.stat()
    except (OSError, RuntimeError):
        return False
    return (stat.S_ISREG(st.st_mode) and bool(st.st_mode & 0o111)
            and st.st_uid in (os.getuid(), 0) and not bool(st.st_mode & 0o022))


def _private_root(path: Path) -> bool:
    if not path.is_absolute() or path.is_symlink():
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    return (stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()
            and st.st_mode & 0o077 == 0)


def _nonnegative(value):
    return type(value) is int and value >= 0


def _read_event(line: bytes, state: dict) -> None:
    if not line or len(line) > MAX_EVENT_BYTES:
        raise ValueError("EVENT_TOO_LARGE")
    # A terminal emitter may use CRLF. Strip exactly that optional CR,
    # never arbitrary terminal noise or control characters from JSON payloads.
    if line.endswith(b"\r"):
        line = line[:-1]
    if b"\r" in line:
        raise ValueError("INVALID_TERMINAL_LINE")
    try:
        event = json.loads(line)
    except (UnicodeError, ValueError):
        raise ValueError("INVALID_JSONL") from None
    if not isinstance(event, dict) or type(event.get("type")) is not str:
        raise ValueError("INVALID_EVENT")
    kind = event["type"]
    if state["completed"]:
        raise ValueError("DUPLICATE_COMPLETION" if kind == "turn.completed"
                         else "EVENT_AFTER_COMPLETION")
    if kind.startswith("item."):
        item = event.get("item")
        if not isinstance(item, dict) or item.get("type") not in ("agent_message", "reasoning"):
            raw_type = item.get("type") if isinstance(item, dict) else None
            # Classify only exact known tool item types; no raw type or payload
            # may enter receipts, logs, persisted state or progress callbacks.
            # Explicit union of item variants in the *pinned*
            # rust-v0.160.1 codex-rs/exec/src/exec_events.rs. Never infer
            # that a status/error item was an executed tool call.
            # All variants here still stop the provider, fail closed.
            state["forbidden_item_class"] = {
                "command_execution": "COMMAND_EXECUTION",
                "file_change": "FILE_CHANGE",
                "mcp_tool_call": "MCP_TOOL",
                "collab_tool_call": "COLLAB_TOOL",
                "web_search": "WEB_SEARCH",
                "todo_list": "TODO_LIST",
                "error": "ERROR_ITEM",
            }.get(raw_type, "OTHER_ITEM") if type(raw_type) is str else "MALFORMED_ITEM"
            # An explicit runtime error is neither a tool invocation nor
            # successful model output. Fail closed with a distinct reason,
            # retaining only the fixed category, not its free-text message.
            raise ValueError("CODEX_ERROR_ITEM" if raw_type == "error"
                             else "TOOL_EVENT_FORBIDDEN")
    if kind == "thread.started":
        if state["thread"] or state["started"]:
            raise ValueError("INVALID_SEQUENCE")
        state["thread"] = True
    elif kind == "turn.started":
        if not state["thread"] or state["started"]:
            raise ValueError("INVALID_SEQUENCE")
        state["started"] = True
    elif kind == "item.completed":
        if not state["started"] or state["completed"]:
            raise ValueError("INVALID_SEQUENCE")
        item = event.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            # Only an exact fixed sentinel is accepted. No untrusted model text is stored.
            check = state.get("check_message")
            if check is None:
                if item.get("text") != EXPECTED:
                    raise ValueError("UNEXPECTED_REPLY")
            else:
                state["source"] = check(item.get("text"))
            if state["message"]:
                raise ValueError("DUPLICATE_MESSAGE")
            state["message"] = True
    elif kind == "turn.completed":
        if not state["started"] or not state["message"]:
            raise ValueError("INVALID_SEQUENCE")
        if state["completed"]:
            raise ValueError("DUPLICATE_COMPLETION")
        usage = event.get("usage")
        if not isinstance(usage, dict) or not all(
            _nonnegative(usage.get(k)) for k in
            ("input_tokens", "cached_input_tokens", "output_tokens")
        ) or usage["cached_input_tokens"] > usage["input_tokens"]:
            raise ValueError("INVALID_USAGE")
        state["usage"] = usage
        state["completed"] = True
    elif kind in ("turn.failed", "error"):
        error = event.get("error")
        code = error.get("code") if type(error) is dict else event.get("code")
        raise ValueError("RATE_LIMITED" if code == "rate_limit_exceeded" else "CODEX_FAILED")
    elif state["completed"]:
        raise ValueError("EVENT_AFTER_COMPLETION")


def _stop_group(proc) -> None:
    """Terminate the exact process group created for this child, bounded wait."""
    # Even a finished parent can leave a descendant holding the pipe open.
    # Dedicated start_new_session=True makes this group belong to this call.
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=0.25)
    except subprocess.TimeoutExpired:
        pass
    # Kill surviving descendants even when their group leader exited on TERM.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=0.75)
    except subprocess.TimeoutExpired:
        pass


def _run_bounded(*, prompt=PROMPT, check_message=None, progress=None, cli_path: Path, scratch_root: Path,
                       timeout_seconds: int = 60,
                       cancel: threading.Event | None = None) -> ProbeReceipt:
    """Execute the ONLY allowed local provider probe; return sanitized status.

    stdout/stderr are consumed incrementally and capped. A cancel signal or
    timeout stops the dedicated process group. An uncertain run cannot succeed.
    This function is synchronous; a future job runner may call it in a bounded
    owner-controlled worker thread, never from the public HTTP or issue input.
    """
    if not _trusted_cli(cli_path):
        return ProbeReceipt("BLOCKED", "UNTRUSTED_OR_MISSING_CLI")
    if not _private_root(scratch_root):
        return ProbeReceipt("BLOCKED", "UNTRUSTED_SCRATCH_ROOT")
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 120:
        return ProbeReceipt("BLOCKED", "INVALID_TIMEOUT")
    if cancel is not None and type(cancel) is not threading.Event:
        return ProbeReceipt("BLOCKED", "INVALID_CANCEL")
    if cancel is not None and cancel.is_set():
        return ProbeReceipt("CANCELLED", "PRE_CANCELLED")
    try:
        executable, launch_kind = codex_native.select(cli_path)
    except ValueError:
        return ProbeReceipt("BLOCKED", "NATIVE_TARGET_NOT_VERIFIED")

    state = {"thread": False, "started": False, "message": False,
             "completed": False, "usage": None, "events": 0,
             "forbidden_item_class": "NONE"}
    # No caller-controlled prompt, flags, project path, shell, network config,
    # sandbox escalation or unsafe bypass option.
    limiter = shutil.which("prlimit")
    if limiter is None or not _trusted_cli(Path(limiter)):
        return ProbeReceipt("BLOCKED", "RESOURCE_LIMITER_UNAVAILABLE")
    watchdog = shutil.which("timeout")
    if watchdog is None or not _trusted_cli(Path(watchdog)):
        return ProbeReceipt("BLOCKED", "WALL_LIMITER_UNAVAILABLE")
    argv = [watchdog, "--signal=TERM", "--kill-after=1", str(timeout_seconds), limiter, "--as=2147483648", "--cpu=60", "--fsize=1048576", "--nofile=64", "--",
            str(executable), "exec", "--ephemeral", "--ignore-user-config",
            "--sandbox", "read-only", "--skip-git-repo-check", "--json",
            "-c", 'forced_login_method="chatgpt"',
            "-c", 'model_provider="openai"', "-c", 'web_search="disabled"',
            "-c", 'notify=[]', "-c", 'mcp_servers={}']
    for feature in ("shell_tool", "unified_exec", "apply_patch_freeform", "js_repl",
                    "apps", "plugins", "hooks", "codex_hooks", "plugin_hooks",
                    "multi_agent", "browser_use", "computer_use", "view_image",
                    "image_generation", "search_tool", "code_mode"):
        argv.extend(("-c", "features." + feature + "=false"))
    argv.append(prompt)
    # Never inherit API keys or process injection variables. Reuse existing
    # ChatGPT auth through HOME without reading/copying its credential file.
    env = {key: value for key, value in os.environ.items()
           if key in ("HOME", "PATH", "LANG", "LC_ALL", "USER", "LOGNAME", "TMPDIR")}
    state["check_message"] = check_message
    try:
        with tempfile.TemporaryDirectory(prefix="codex-probe-", dir=scratch_root) as cwd:
            for ancestor in (Path(cwd), *Path(cwd).parents):
                if ancestor == Path.home():
                    continue  # user config is explicitly ignored by CLI
                if (ancestor / ".codex/config.toml").exists():
                    return ProbeReceipt("BLOCKED", "PROJECT_CONFIG_NOT_ADMITTED")
            master_fd = slave_fd = None
            try:
                master_fd, slave_fd = pty.openpty()
                # No input is sent. Raw mode disables echo and ONLCR so the
                # kernel cannot rewrite, echo or decorate the JSONL stream.
                tty.setraw(slave_fd)
                launcher = Path(__file__).with_name('_codex_pty_exec.py')
                proc = subprocess.Popen(
                    [sys.executable, '-I', str(launcher), *argv],
                    cwd=cwd, shell=False, stdin=slave_fd,
                    stdout=slave_fd, stderr=subprocess.PIPE,
                    start_new_session=True, close_fds=True, env=env,
                )
            except OSError:
                if master_fd is not None:
                    os.close(master_fd)
                return ProbeReceipt("BLOCKED", "PTY_SPAWN_FAILED")
            finally:
                if slave_fd is not None:
                    os.close(slave_fd)
            stdout = os.fdopen(master_fd, 'rb', buffering=0)
            selector = selectors.DefaultSelector()
            buffers = {}
            total = 0
            stdout_bytes = 0
            stderr_bytes = 0
            failure = None
            begin = time.monotonic()
            try:
                for stream in (stdout, proc.stderr):
                    os.set_blocking(stream.fileno(), False)
                    selector.register(stream, selectors.EVENT_READ)
                    buffers[stream] = bytearray()
                while selector.get_map():
                    if cancel is not None and cancel.is_set():
                        failure = "CANCELLED"
                        break
                    if time.monotonic() - begin >= timeout_seconds:
                        failure = "TIMED_OUT"
                        break
                    for key, _ in selector.select(timeout=0.10):
                        stream = key.fileobj
                        try:
                            data = os.read(stream.fileno(), 4096)
                        except BlockingIOError:
                            continue
                        except OSError as exc:
                            # Linux PTY master signals slave closure as EIO.
                            if stream is stdout and exc.errno == errno.EIO:
                                data = b''
                            else:
                                raise
                        if not data:
                            selector.unregister(stream)
                            if stream is stdout and buffers[stream]:
                                failure = "INCOMPLETE_JSONL"
                            continue
                        total += len(data)
                        if stream is proc.stderr:
                            stderr_bytes += len(data)
                        else:
                            stdout_bytes += len(data)
                        if total > MAX_STREAM_BYTES:
                            failure = "OUTPUT_LIMIT"
                            break
                        if stream == proc.stderr:
                            # Drain but never expose content or retain secrets.
                            continue
                        buffers[stream].extend(data)
                        if len(buffers[stream]) > MAX_EVENT_BYTES and b"\n" not in buffers[stream]:
                            failure = "EVENT_TOO_LARGE"
                            break
                        while b"\n" in buffers[stream]:
                            line, _, rest = buffers[stream].partition(b"\n")
                            buffers[stream] = bytearray(rest)
                            state["events"] += 1
                            if state["events"] > MAX_EVENTS:
                                failure = "EVENT_LIMIT"
                                break
                            try:
                                _read_event(bytes(line), state)
                                if progress is not None:
                                    progress("COMPLETED" if state["completed"] else
                                             "STARTED" if state["started"] else "STARTING")
                            except ValueError as exc:
                                failure = str(exc)
                                break
                        if failure:
                            break
                    if failure:
                        break
                if failure:
                    _stop_group(proc)
                    # Preserve safe launch and bounded numeric telemetry even
                    # if a forbidden item terminates processing mid-stream.
                    # Counters reflect bytes seen before the guard stop, not
                    # total model usage. Never expose raw event or stderr.
                    diag = dict(stdout_bytes=stdout_bytes, stderr_bytes=stderr_bytes,
                                jsonl_events=state["events"], launch_kind=launch_kind,
                                forbidden_item_class=state["forbidden_item_class"])
                    return ProbeReceipt("CANCELLED" if failure == "CANCELLED" else
                                        "TIMED_OUT" if failure == "TIMED_OUT" else "BLOCKED", failure,
                                        child_exit_class="GUARD_STOP", **diag)
                try:
                    code = proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    _stop_group(proc)
                    return ProbeReceipt("BLOCKED", "CHILD_STILL_RUNNING")
                # Record only numerical byte/event counts and an enumerated exit class.
                # Never put raw stderr, received JSONL, prompt, config or model text in a receipt.
                diag = dict(stdout_bytes=stdout_bytes, stderr_bytes=stderr_bytes,
                            jsonl_events=state["events"], launch_kind=launch_kind,
                            forbidden_item_class=state["forbidden_item_class"])
                if code in (124, 137):
                    return ProbeReceipt("TIMED_OUT", "TIMED_OUT", child_exit_class="TIMEOUT", **diag)
                if code != 0:
                    return ProbeReceipt("FAILED", "NONZERO_EXIT",
                                        child_exit_class="SIGNALLED" if code < 0 else "NONZERO",
                                        **diag)
                if not state["completed"] or not state["message"]:
                    return ProbeReceipt("BLOCKED", "INCOMPLETE_RECEIPT",
                                        child_exit_class="ZERO", **diag)
                usage = state["usage"]
                return ProbeReceipt("SUCCEEDED", "VERIFIED_READONLY", usage["input_tokens"],
                                    usage["cached_input_tokens"], usage["output_tokens"], state.get("source", ""),
                                    child_exit_class="ZERO", **diag)
            finally:
                selector.close()
                _stop_group(proc)
                for stream in (stdout, proc.stderr):
                    if stream is not None:
                        stream.close()
    except (OSError, RuntimeError):
        return ProbeReceipt("BLOCKED", "RUNTIME_FAILURE")


def run_readonly_probe(*, cli_path, scratch_root, timeout_seconds=60, cancel=None,
                       progress=None):
    """Fixed real CLI capability probe; no arbitrary instruction or tools."""
    return _run_bounded(cli_path=cli_path, scratch_root=scratch_root,
                        timeout_seconds=timeout_seconds, cancel=cancel, progress=progress)


def validate_smoke_source(text):
    """Accept only one zero-argument pure function returning literal integer 42.

    Compile/execution of this exact AST cannot import, call, loop, access files,
    allocate arbitrary values, evaluate decorators/annotations or mutate globals.
    Canonical regeneration discards comments, private text and formatting.
    """
    if type(text) is not str or len(text) > 2048:
        raise ValueError("INVALID_ARTIFACT")
    try:
        node = ast.parse(text)
        expected = ast.parse("def answer():\n    return 42\n")
        if ast.dump(node) != ast.dump(expected):
            raise ValueError("INVALID_ARTIFACT")
    except (SyntaxError, RecursionError):
        raise ValueError("INVALID_ARTIFACT") from None
    return "def answer():\n    return 42\n"


def run_software_smoke(*, task_id, parent_sha, cli_path, scratch_root,
                       timeout_seconds=60, cancel=None, progress=None):
    """Generate a single fixed-scope Python artifact via read-only Codex.

    Codex has no workspace-write permission. The trusted owner validates and
    materializes the artifact separately; this is not a general code executor.
    """
    if (type(task_id) is not str or not re.fullmatch("[0-9a-f]{32}", task_id) or
        type(parent_sha) is not str or not re.fullmatch("[0-9a-f]{40}", parent_sha)):
        return ProbeReceipt("BLOCKED", "INVALID_CONTRACT")
    def check(text):
        if type(text) is not str or len(text) > 4096:
            raise ValueError("INVALID_ARTIFACT")
        try:
            data = json.loads(text)
        except ValueError:
            raise ValueError("INVALID_ARTIFACT") from None
        if (type(data) is not dict or set(data) != {"task_id", "parent_sha", "path", "content"}
            or data["task_id"] != task_id or data["parent_sha"] != parent_sha
            or data["path"] != "smoke.py"):
            raise ValueError("ARTIFACT_SCOPE_MISMATCH")
        return validate_smoke_source(data["content"])
    prompt = ("Keine Tools verwenden oder Dateien lesen. Erzeuge Python-Code fuer smoke.py: "
              "eine Funktion answer ohne Argumente, die ausschliesslich die Ganzzahl 42 zurueckgibt. "
              "Antworte nur als JSON-Objekt ohne Markdown mit genau task_id=" + task_id +
              ", parent_sha=" + parent_sha + ", path=smoke.py und content=vollstaendiger Python-Code.")
    return _run_bounded(prompt=prompt, check_message=check, progress=progress,
                        cli_path=cli_path, scratch_root=scratch_root,
                        timeout_seconds=timeout_seconds, cancel=cancel)
