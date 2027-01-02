"""Bounded Copilot CLI proposal contract, not execution or account authority.

The native CLI version was qualified on an explicit included-plan account.
Use only in the existing isolated and authenticated owner/runner. This module
neither invokes a provider nor establishes entitlement, egress or permissions.
Raw provider events, including session identifiers and reasoning, are never
returned to the owner; only the final untrusted JSON proposal is returned.
"""
import json

CLI_VERSION = "1.0.129"
MAX_PROMPT = 102400
MAX_CAPTURE = 1024 * 1024
MAX_REPLY = 65536
MAX_EVENTS = 512

# Exact event vocabulary observed in the pinned native qualification. New
# event types need qualification, especially tool or agent execution events.
META = frozenset(("session.model_change", "commands.changed",
                  "session.custom_agents_updated", "session.skills_loaded",
                  "session.info", "session.auto_mode_resolved", "session.tools_updated",
                  "instruction.update", "assistant.reasoning"))
CORE = ("session.start", "session.mcp_servers_loaded", "user.message",
        "assistant.turn_start", "model.call_start", "model.call_finished",
        "assistant.message", "model.call_final_result", "assistant.turn_end",
        "session.usage_checkpoint", "assistant.idle", "result")


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out, "COPILOT_DUPLICATE_KEY")
        out[key] = value
    return out


def invalid_number(_):
    raise ValueError("COPILOT_JSON_FORMAT")


def decode(raw):
    try:
        return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_number)
    except (UnicodeError, RecursionError, TypeError, json.JSONDecodeError):
        raise ValueError("COPILOT_JSON_FORMAT") from None


def argv(prompt):
    need(type(prompt) is str and 0 < len(prompt.encode("utf-8")) <= MAX_PROMPT
         and "\0" not in prompt, "COPILOT_PROMPT")
    # No model override (Free uses automatic selection), no repository trust,
    # no tool permission grant, no automatic upgrade and no custom providers.
    return ("/payload/copilot", "--no-auto-update", "--disable-client-telemetry",
            "--disable-builtin-mcps", "--no-custom-instructions", "--no-ask-user",
            "--no-bash-env", "--available-tools=ask_user", "--deny-tool=ask_user",
            "--output-format=json", "--stream=off", "-p", prompt)


def identifier(value):
    return type(value) is str and 0 < len(value) <= 256


def parse(rc, stdout, stderr, prompt):
    """Reject uncertain/failed runs, tool use or unrelated replies.

    This is not a quota classifier. A failed, incomplete or unknown result
    cannot authorize a different provider or a retry. The caller still binds
    the request to its signed job and validates the proposal grammar/scope.
    """
    argv(prompt)
    need(type(rc) is int and rc == 0 and type(stdout) is bytes
         and 0 < len(stdout) <= MAX_CAPTURE and type(stderr) is bytes and not stderr,
         "COPILOT_TURN_UNCONFIRMED")
    lines=stdout.splitlines()
    need(0 < len(lines) <= MAX_EVENTS,"COPILOT_OUTPUT_LIMIT")
    values={}
    order=[]
    for line in lines:
        e=decode(line)
        need(type(e) is dict and type(e.get("type")) is str,"COPILOT_EVENT_FORMAT")
        kind=e["type"]
        need(kind in META or kind in CORE,"COPILOT_EVENT_UNQUALIFIED")
        d=e.get("data",e)
        need(type(d) is dict,"COPILOT_EVENT_FORMAT")
        if kind in META:
            need(not order or order[-1]!="result","COPILOT_EVENT_ORDER")
            continue
        need(kind not in values,"COPILOT_DUPLICATE_EVENT")
        values[kind]=d
        order.append(kind)
    need(tuple(order)==CORE,"COPILOT_EVENT_ORDER")
    start=values["session.start"]; result=values["result"]
    need(type(start.get("version")) is int and start["version"]==1
         and start.get("producer")=="copilot-agent" and start.get("copilotVersion")==CLI_VERSION
         and identifier(start.get("sessionId")) and result.get("sessionId")==start["sessionId"],
         "COPILOT_SESSION_BINDING")
    servers=values["session.mcp_servers_loaded"].get("servers")
    need(type(servers) is list and all(type(s) is dict and s.get("status")=="disabled" for s in servers),
         "COPILOT_MCP_ENABLED")
    question=values["user.message"]; begin=values["assistant.turn_start"]
    call=values["model.call_start"]; finished=values["model.call_finished"]
    message=values["assistant.message"]; final=values["model.call_final_result"]
    end=values["assistant.turn_end"]
    turn=begin.get("turnId"); interaction=question.get("interactionId"); msg=question.get("messageId")
    need(question.get("content")==prompt and identifier(turn) and identifier(interaction) and identifier(msg)
         and all(d.get("turnId")==turn for d in (question,call,finished,end))
         and all(d.get("interactionId")==interaction for d in (begin,finished,message))
         and message.get("originatingMessageId")==msg,"COPILOT_REQUEST_BINDING")
    model=call.get("model")
    need(identifier(model) and message.get("model")==model and final.get("model")==model
         and message.get("providerId")=="copilot" and final.get("isByok") is False,
         "COPILOT_PROVIDER_BINDING")
    need(finished.get("outcome")=="success" and final.get("result")=="success"
         and message.get("phase")=="final_answer" and type(result.get("exitCode")) is int and result["exitCode"]==0,
         "COPILOT_TURN_UNCONFIRMED")
    need(finished.get("containsBuiltInFileEditRequest") is False and message.get("toolRequests")==[],
         "COPILOT_TOOL_OR_EDIT")
    usage=result.get("usage"); changes=usage.get("codeChanges") if type(usage) is dict else None
    need(type(changes) is dict and changes.get("filesModified")==[]
         and all(type(changes.get(k)) is int and changes[k]==0 for k in ("linesAdded","linesRemoved")),
         "COPILOT_TOOL_OR_EDIT")
    checkpoint=values["session.usage_checkpoint"]
    need(all(type(checkpoint.get(k)) is int and checkpoint[k]>=0 for k in
             ("totalNanoAiu","totalPremiumRequests")),"COPILOT_USAGE_UNCONFIRMED")
    content=message.get("content")
    need(type(content) is str and 0<len(content.encode("utf-8"))<=MAX_REPLY,"COPILOT_RESPONSE_LIMIT")
    proposal=decode(content)
    need(type(proposal) is dict,"COPILOT_RESPONSE_FORMAT")
    return proposal
