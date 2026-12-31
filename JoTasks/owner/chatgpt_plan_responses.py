"""Non-dispatching direct Responses protocol candidate for JoTasks.

Build only the existing fixed software request and parse bounded SSE data.
No network client, credential access, job admission or model invocation.
An offline transcript is never evidence of a real model call or zero cost.
The existing hard generation gate remains binding.
"""
import hashlib
import json
import re
import time

import ai_software

ENDPOINT = "https://api.openai.com/v1/responses"
MAX_STREAM = 262144
MAX_LINE = 32768
MAX_EVENTS = 4096
MAX_TEXT = 8192
MAX_SECONDS = 120
SLUG = re.compile(r"[A-Za-z0-9._-]{1,99}\Z")
ID = re.compile(r"[A-Za-z0-9_-]{1,200}\Z")


class Rejected(ValueError):
    pass


# Fixed public protocol names, including observed aliases in other clients.
# Classifying an event does NOT permit it or change the parsing contract.
OTHER_EVENT_NAMES = frozenset({
    "response.reasoning.delta", "response.reasoning.done",
    "response.reasoning_summary.delta", "response.reasoning_summary.done",
    "response.text.delta", "response.text.done",
    "response.audio_transcript.delta", "response.audio_transcript.done",
    "response.tool_call_arguments.delta", "response.tool_call_arguments.done",
    "response.code_interpreter_call.code.delta", "response.code_interpreter_call.code.done",
    "response.code_interpreter_call.completed", "response.code_interpreter_call.in_progress",
    "response.code_interpreter_call.interpreting",
    "response.file_search_call.completed", "response.file_search_call.in_progress",
    "response.file_search_call.searching",
    "response.web_search_call.completed", "response.web_search_call.in_progress",
    "response.web_search_call.searching",
    "response.image_gen_call.completed", "response.image_gen_call.generating",
    "response.image_gen_call.in_progress", "response.image_gen_call.partial_image",
    "response.mcp_call.arguments.delta", "response.mcp_call.arguments.done",
    "response.mcp_call.completed", "response.mcp_call.failed", "response.mcp_call.in_progress",
    "response.mcp_list_tools.completed", "response.mcp_list_tools.failed",
    "response.mcp_list_tools.in_progress",
    "response.shell_call_command.added", "response.shell_call_command.delta",
    "response.shell_call_command.done", "response.shell_call_output_content.delta",
    "response.shell_call_output_content.done",
    # Exact event discriminators from official openai-python 3.73.0.
    "response.code_interpreter_call_code.delta", "response.code_interpreter_call_code.done",
    "response.image_generation_call.completed", "response.image_generation_call.generating",
    "response.image_generation_call.in_progress", "response.image_generation_call.partial_image",
    "response.mcp_call_arguments.delta", "response.mcp_call_arguments.done",
})
OTHER_EVENT_CODES = {name:"UNSUPPORTED_EVENT_NAME_"+name.removeprefix("response.").upper().replace(".","__")
                     for name in OTHER_EVENT_NAMES}
EVENT_NAME_SHAPE = re.compile(r"response\.[a-z_]{1,48}(?:\.[a-z_]{1,32}){1,4}\Z",re.ASCII)


class UnsupportedEvent(Rejected):
    """Fixed label or bounded digest of protocol-shaped type only, never raw text."""
    def __init__(self, kind, category):
        code=category
        if category=="UNSUPPORTED_EVENT":
            if kind in OTHER_EVENT_CODES:
                code=OTHER_EVENT_CODES[kind]
            elif len(kind)<=96 and EVENT_NAME_SHAPE.fullmatch(kind):
                code="UNSUPPORTED_EVENT_FINGERPRINT_"+hashlib.sha256(kind.encode("ascii")).hexdigest()
        super().__init__(code)


class SubscriptionLimit(Rejected):
    """Explicit provider denial; never authorize another invocation."""


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


def request_body(bound, model):
    require(type(model) is str and bool(SLUG.fullmatch(model)), "MODEL")
    require("evaluation_profile" not in bound, "PROFILE")
    prompt = ai_software.prompt(bound)
    return {"model": model, "input": [{"role": "user", "content": prompt}],
            "store": False, "stream": True}


def readiness(bound, model):
    request_body(bound, model)
    return {"status": "BLOCKED", "reason": "HARD_GENERATION_LIMIT_UNSUPPORTED",
            "model_calls": 0, "dispatch_authorized": False}


def unique(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "DUPLICATE_KEY")
        out[key] = value
    return out


def nonfinite(value):
    raise Rejected("NONFINITE")


def valid_id(value):
    return type(value) is str and bool(ID.fullmatch(value))


def integer(value):
    return type(value) is int and value >= 0


def parse_transcript(chunks, bound, model, *, clock=time.monotonic):
    """Parse synthetic/offline protocol bytes only, without attesting transport.

    The caller must enforce the deadline for any future blocking transport.
    These bounds limit local parsing and accepted bytes, not server generation.
    """
    request_body(bound, model)
    deadline = clock() + MAX_SECONDS
    total = events = 0
    buf = bytearray()
    data = []
    event_name = None
    response_id = None
    message_id = None
    reasoning_items = {}
    text = ""
    terminal = None

    def event(raw, name):
        nonlocal events, response_id, message_id, text, terminal
        require(terminal is None, "EVENT_AFTER_TERMINAL")
        events += 1
        require(events <= MAX_EVENTS, "EVENT_LIMIT")
        obj = json.loads(raw, object_pairs_hook=unique, parse_constant=nonfinite)
        require(type(obj) is dict and type(obj.get("type")) is str, "EVENT")
        kind = obj["type"]
        require(name is None or name == kind, "EVENT_TYPE_MISMATCH")
        if kind == "response.failed":
            failed = obj.get("response")
            if (response_id is not None and type(failed) is dict
                    and failed.get("id") == response_id and failed.get("model") == model
                    and failed.get("status") == "failed"
                    and type(failed.get("error")) is dict
                    and failed["error"].get("code") == "subscription_sharing_usage_limit_exceeded"):
                raise SubscriptionLimit("RATE_LIMITED")
            raise Rejected("PROVIDER_NOT_COMPLETED")
        if kind in ("response.incomplete", "error"):
            raise Rejected("PROVIDER_NOT_COMPLETED")
        if kind in ("response.created", "response.queued", "response.in_progress", "response.completed"):
            r = obj.get("response")
            require(type(r) is dict and valid_id(r.get("id")), "RESPONSE_ID")
            if response_id is None:
                require(kind == "response.created", "MISSING_CREATED")
                response_id = r["id"]
            require(r["id"] == response_id and r.get("model") == model, "RESPONSE_BINDING")
            require(not r.get("tools") and r.get("store") is False, "RESPONSE_POLICY")
            if kind != "response.completed":
                require(r.get("status") in (("queued",) if kind == "response.queued"
                        else ("in_progress", "queued")), "START_STATUS")
                return
            require(r.get("status") == "completed" and not r.get("error")
                    and not r.get("incomplete_details"), "TERMINAL_STATUS")
            items = r.get("output")
            require(type(items) is list and len(items) <= 16, "OUTPUT_ITEMS")
            messages = []
            for item in items:
                require(type(item) is dict, "OUTPUT_ITEM")
                if item.get("type") == "reasoning":
                    continue
                require(item.get("type") == "message" and item.get("role") == "assistant"
                        and item.get("status") == "completed" and valid_id(item.get("id")), "TOOL_OR_OTHER_OUTPUT")
                messages.append(item)
            for rid, index in reasoning_items.items():
                require(index < len(items) and items[index].get("type") == "reasoning"
                        and items[index].get("id") == rid, "RESPONSE_BINDING")
            require(len(messages) == 1 and messages[0]["id"] == message_id, "MESSAGE_BINDING")
            content = messages[0].get("content")
            require(type(content) is list and len(content) == 1 and type(content[0]) is dict
                    and content[0].get("type") == "output_text"
                    and content[0].get("text") == text, "FINAL_TEXT_MISMATCH")
            usage = r.get("usage")
            require(type(usage) is dict and all(integer(usage.get(k)) for k in
                    ("input_tokens", "output_tokens", "total_tokens"))
                    and usage["input_tokens"] + usage["output_tokens"] == usage["total_tokens"], "USAGE")
            require(usage["output_tokens"] <= bound["limits"]["generation_tokens"], "OUTPUT_USAGE_EXCEEDS_ACCEPTANCE")
            terminal = {"response_id": response_id, "usage": {k: usage[k] for k in
                        ("input_tokens", "output_tokens", "total_tokens")}}
            return
        require(response_id is not None, "MISSING_CREATED")
        if kind in ("response.output_item.added", "response.output_item.done"):
            item = obj.get("item")
            require(type(item) is dict and item.get("type") in ("message", "reasoning"), "TOOL_OR_OTHER_OUTPUT")
            if item["type"] == "message":
                require(item.get("role") == "assistant" and valid_id(item.get("id")), "MESSAGE")
                if message_id is None:
                    message_id = item["id"]
                require(item["id"] == message_id, "MESSAGE_BINDING")
            elif kind == "response.output_item.added":
                rid, index = item.get("id"), obj.get("output_index")
                require(valid_id(rid) and integer(index) and index < 16
                        and rid not in reasoning_items and index not in reasoning_items.values(),
                        "REASONING_BINDING")
                reasoning_items[rid] = index
        elif kind in ("response.content_part.added", "response.content_part.done"):
            part = obj.get("part")
            require(obj.get("item_id") == message_id and message_id is not None
                    and obj.get("content_index") == 0 and type(part) is dict
                    and part.get("type") == "output_text", "CONTENT_PART")
        elif kind in ("response.output_text.delta", "response.output_text.done"):
            require(message_id is not None and obj.get("item_id") == message_id
                    and obj.get("content_index") == 0, "TEXT_BINDING")
            if kind.endswith(".delta"):
                delta = obj.get("delta")
                require(type(delta) is str, "DELTA")
                text += delta
                require(len(text.encode("utf-8")) <= MAX_TEXT, "TEXT_LIMIT")
            else:
                require(obj.get("text") == text, "TEXT_DONE_MISMATCH")
        elif kind in ("response.reasoning_text.delta", "response.reasoning_text.done"):
            # Only documented events bound to an already announced reasoning item.
            # Do not interpret, accumulate or persist their text.
            rid, index = obj.get("item_id"), obj.get("output_index")
            require(valid_id(rid) and rid in reasoning_items and integer(index)
                    and reasoning_items[rid] == index and integer(obj.get("content_index")),
                    "REASONING_BINDING")
            require(type(obj.get("delta" if kind.endswith(".delta") else "text")) is str,
                    "REASONING_BINDING")
        elif kind in ("response.reasoning_summary_part.added", "response.reasoning_summary_part.done",
                      "response.reasoning_summary_text.delta", "response.reasoning_summary_text.done"):
            # Never consume or persist reasoning text.
            return
        else:
            # Only fixed categories for known documented but prohibited events.
            # Unknown provider-controlled names never enter a receipt.
            raise UnsupportedEvent(kind, {
                "response.output_text.annotation.added": "UNSUPPORTED_EVENT_ANNOTATION",
                "response.refusal.delta": "UNSUPPORTED_EVENT_REFUSAL",
                "response.refusal.done": "UNSUPPORTED_EVENT_REFUSAL",
                "response.compaction.compacting": "UNSUPPORTED_EVENT_COMPACTION",
                "response.audio.delta": "UNSUPPORTED_EVENT_AUDIO",
                "response.audio.done": "UNSUPPORTED_EVENT_AUDIO",
                "response.audio.transcript.delta": "UNSUPPORTED_EVENT_AUDIO",
                "response.audio.transcript.done": "UNSUPPORTED_EVENT_AUDIO",
                "response.function_call_arguments.delta": "UNSUPPORTED_EVENT_TOOL",
                "response.function_call_arguments.done": "UNSUPPORTED_EVENT_TOOL",
                "response.custom_tool_call_input.delta": "UNSUPPORTED_EVENT_TOOL",
                "response.custom_tool_call_input.done": "UNSUPPORTED_EVENT_TOOL",
            }.get(kind,"UNSUPPORTED_EVENT"))

    for chunk in chunks:
        require(clock() < deadline, "LOCAL_DEADLINE")
        require(type(chunk) is bytes, "CHUNK")
        total += len(chunk)
        require(total <= MAX_STREAM, "STREAM_LIMIT")
        buf.extend(chunk)
        while b"\n" in buf:
            require(clock() < deadline, "LOCAL_DEADLINE")
            line, _, rest = buf.partition(b"\n")
            buf = bytearray(rest)
            line = bytes(line).removesuffix(b"\r")
            require(len(line) <= MAX_LINE, "LINE_LIMIT")
            if not line:
                if data:
                    event(b"\n".join(data), event_name)
                else:
                    require(event_name is None, "EMPTY_EVENT")
                data, event_name = [], None
            elif line.startswith(b":"):
                continue
            elif line.startswith(b"event:"):
                require(event_name is None, "DUPLICATE_EVENT_NAME")
                event_name = line[6:].lstrip(b" ").decode("ascii")
            elif line.startswith(b"data:"):
                data.append(line[5:].lstrip(b" "))
            else:
                raise Rejected("UNSUPPORTED_SSE_FIELD")
        require(len(buf) <= MAX_LINE, "LINE_LIMIT")
    require(not buf and not data and event_name is None and terminal is not None,
            "INCOMPLETE_STREAM")
    candidate = ai_software.candidate(text, bound)
    # The existing candidate remains unverified, untested and undelivered.
    return {"status": "OFFLINE_TRANSCRIPT_VALID", "candidate": candidate,
            "reported_usage": terminal["usage"], "response_id": terminal["response_id"],
            "model_calls": 0, "dispatch_authorized": False,
            "hard_generation_cap_verified": False, "credit_policy_verified": False}
