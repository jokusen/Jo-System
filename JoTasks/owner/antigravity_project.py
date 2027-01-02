"""One ordinary public-repository development job in the existing JoTasks owner.

Gemini or Codex selects source files, proposes exact edits, and the owner creates a
draft on a fresh branch. Hosted, pinned CI is the execution boundary.
No local project files, model tools, shell commands or deployment. Default
grants are draft-only; a separate opt-in supports protected test integration.
"""
import ast
import base64
import hashlib
import hmac
import json
import re
import os
import selectors
import secrets
import sqlite3
import stat
import subprocess
import time
from types import SimpleNamespace
from urllib.parse import quote

import antigravity_batch as batch
import project_integration as integration
import work_proposal_transport as work
from ops.runner import native_runner as runner
from ops.runner import native_systemd as profile

KIND = "native_project_development_v1"
PREFIX = "native-project:"
DOMAIN = b"jotasks-native-project-owner-v1\0"
ACTIVE_KINDS = (KIND, "native_development_plan_v1", batch.KIND)
MAX_STATE = 2 * 1024 * 1024
# A convergence guard, not a subscription or usage budget. A repeated failure
# is stopped earlier; uncertain writes/model turns are never replayed.
MAX_REPAIRS = 3
COUNT_DRIVER = "ci/run_runtime_tests.py"
COUNT_DRIVER_NORMALIZED = "aef5a13a6bcd716dda39c975775c12c581195f86"
COUNT_ERROR = "UNEXPECTED_RUNTIME_TEST_COUNT"
GENERIC_TEST_CONTRACT = ("\nPreserve every original test method and top-level test function exactly unchanged. "
                         "Add distinct regression tests; prefer a new test file in an existing test directory.")
GENERIC_TEST_CORRECTION = ("\nPrevious proposal was rejected because it changed an existing test. Return a complete corrected "
                           "proposal in the same selected paths. Preserve every original test method and top-level test "
                           "function exactly; add distinct new regression tests only.")


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def provider_for(goal):
    # Historical v1 grants used Gemini unless the exact Codex prefix was set.
    # Do not reinterpret those already signed and possibly completed grants.
    return "codex" if re.match(r"^codex\s*:",goal,re.I) else "gemini"


def requested_provider(goal):
    match=re.match(r"^(codex|gemini)\s*:",goal,re.I)
    return match.group(1).lower() if match else None


# A transparent, versioned preference, not an AI benchmark or a permission.
# The same scoped public-project execution contract applies to both providers.
CODE_STRONG=re.compile(r"\.py\b|\b(?:implementier\w*|programmier\w*|refaktor\w*|refactor\w*|debug\w*|bugfix\w*|codeänder\w*|fehler\s+(?:beheb|korrigier)\w*)",re.I)
CODE_HINT=re.compile(r"\b(?:tests?\w*|regression\w*|python\w*|unittest\w*|pytest\w*|code\w*|bugs?\b|funktionen?\b|schnittstellen?\b|algorithmen?\b|testfälle\b)",re.I)
DOC_HINT=re.compile(r"\.md\b|\b(?:readme\b|dokument\w*|anleit\w*|beschreib\w*|markdown\b|konzept\w*|architektur\w*|analys\w*|documentation\b|guide\b)",re.I)


def preference_v1(goal):
    explicit=requested_provider(goal)
    if explicit:return explicit,"manual"
    if CODE_STRONG.search(goal):return "codex","implementation"
    if DOC_HINT.search(goal):return "gemini","documentation"
    if CODE_HINT.search(goal):return "codex","implementation"
    return "gemini","general"


def owner_codex_ready():
    """Advisory user-service preflight, not a root custody attestation.

    systemd's user mount namespace may map host root to overflow UID.
    Do not interpret that UID as root. The privileged native runner still
    independently checks real ownership, every ancestor and pinned bytes.
    """
    binary=profile.CODEX
    info=binary.lstat()
    need(binary.resolve()==binary and stat.S_ISREG(info.st_mode)
         and info.st_nlink==1 and not info.st_mode&0o022
         and os.access(binary,os.R_OK|os.X_OK),"PROJECT_CODEX_LOCAL_BINARY")
    with binary.open("rb") as stream:
        need(hashlib.file_digest(stream,"sha256").hexdigest()==profile.CODEX_SHA256,
             "PROJECT_CODEX_LOCAL_BINARY")
    auth=profile.CODEX_AUTH
    info=auth.lstat()
    need(auth.resolve()==auth and stat.S_ISREG(info.st_mode)
         and info.st_uid==os.getuid() and info.st_nlink==1
         and stat.S_IMODE(info.st_mode)==0o600 and 0<info.st_size<=1024*1024,
         "PROJECT_CODEX_LOCAL_AUTH")
    parent=auth.parent.lstat()
    need(stat.S_ISDIR(parent.st_mode) and parent.st_uid==os.getuid()
         and not parent.st_mode&0o077,"PROJECT_CODEX_LOCAL_AUTH")
    # No auth content read and no credential or root permission changes.


def requested_copilot(goal):
    return re.match(r"^copilot\s*:",goal,re.I) is not None


def requested_mistral(goal):
    return re.match(r"^mistral\s*:",goal,re.I) is not None


def owner_mistral_ready():
    import mistral_runtime
    runtime=profile.MISTRAL_RUNTIME
    info=runtime.lstat()
    need(runtime.resolve()==runtime and stat.S_ISDIR(info.st_mode)
         and not info.st_mode&0o022 and os.access(runtime/"bin/vibe",os.R_OK|os.X_OK),
         "PROJECT_MISTRAL_LOCAL_BINARY")
    # Advisory only; root independently verifies the full qualified runtime.
    mistral_runtime.state_identity(profile.MISTRAL_STATE,owner=os.getuid())


def owner_copilot_ready():
    binary=profile.COPILOT
    info=binary.lstat()
    need(binary.resolve()==binary and stat.S_ISREG(info.st_mode)
         and info.st_nlink==1 and not info.st_mode&0o022
         and info.st_size==258296096 and os.access(binary,os.R_OK|os.X_OK),
         "PROJECT_COPILOT_LOCAL_BINARY")
    # Advisory only; root verifies the exact immutable binary digest per turn.
    auth=profile.COPILOT_AUTH
    info=auth.lstat()
    need(auth.resolve()==auth and stat.S_ISREG(info.st_mode)
         and info.st_uid==os.getuid() and info.st_nlink==1
         and stat.S_IMODE(info.st_mode)==0o600 and 0<info.st_size<=1024*1024,
         "PROJECT_COPILOT_LOCAL_AUTH")
    parent=auth.parent.lstat()
    need(stat.S_ISDIR(parent.st_mode) and parent.st_uid==os.getuid()
         and not parent.st_mode&0o077,"PROJECT_COPILOT_LOCAL_AUTH")


def provider_ready(cfg, provider):
    """Local advisory readiness only. No model, quota or API probe."""
    try:
        if provider=="codex":
            owner_codex_ready()
        elif provider=="copilot":
            owner_copilot_ready()
        elif provider=="mistral":
            owner_mistral_ready()
        elif provider=="gemini":
            # Existing owner-side config validator verifies the executable
            # pin and private user-owned state directory. Ancestor ownership
            # is checked by the root runner at dispatch, not here.
            config=batch.read_provider_config(cfg,project=True)
            if (config["binary_sha256"]!=runner.PIN or
                    config["state"]!=str(runner.PROVIDER)):
                return False
        elif provider=="work":
            # Advisory local gate, not a live subscription or automation probe.
            return work.ready(cfg)
        else:return False
        return True
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,subprocess.SubprocessError):
        return False


def requested_work(goal):
    return re.match(r"^work\s*:",goal,re.I) is not None


# New routing policy; historical v1/v2 grant meanings are immutable.
# Work excels at reviewing/analysing a bounded development goal. These are
# transparent task-type preferences, not provider performance benchmarks.
REVIEW_HINT=re.compile(r"\b(?:review\w*|audit\w*|analys\w*|bewert\w*|untersuch\w*|architektur\w*|qualitätsprüfung\w*)",re.I)


def preference_v3(goal):
    if requested_work(goal):return "work","manual"
    explicit=requested_provider(goal)
    if explicit:return explicit,"manual"
    if CODE_STRONG.search(goal):return "codex","implementation"
    if REVIEW_HINT.search(goal):return "work","review"
    return preference_v1(goal)


def routing_candidates(preferred,reason):
    if reason=="manual":return (preferred,)
    return {"codex":("codex","gemini","work"),
            "gemini":("gemini","codex","work"),
            "work":("work","codex","gemini")}[preferred]


# v4 applies to new admissions only. A source identifier such as review_page
# is not a request for a review. Work remains available only by explicit
# selection until its complete proposal/receipt round trip is qualified again.
CHANGE_HINT=re.compile(r"\b(?:korrigier\w*|beheb\w*|reparier\w*|änder\w*|ergänz\w*|erweiter\w*|fix\w*|correct\w*|repair\w*|add|update)\b",re.I)


def preference_v4(goal):
    if requested_work(goal) or requested_provider(goal):return preference_v3(goal)
    if CODE_STRONG.search(goal) or (CHANGE_HINT.search(goal) and CODE_HINT.search(goal)):
        return "codex","implementation"
    if REVIEW_HINT.search(goal):return "gemini","review"
    return preference_v1(goal)


def routing_candidates_v4(preferred,reason):
    if reason=="manual":return (preferred,)
    return {"codex":("codex","gemini"),"gemini":("gemini","codex")}[preferred]


def choose_provider(cfg,goal,*,allowed=None):
    if requested_mistral(goal):
        need((allowed is None or "mistral" in allowed) and provider_ready(cfg,"mistral"),
             "PROJECT_SELECTED_PROVIDER_UNAVAILABLE")
        return "mistral",{"version":6,"preferred":"mistral","reason":"manual"}
    if requested_copilot(goal):
        need((allowed is None or "copilot" in allowed) and provider_ready(cfg,"copilot"),
             "PROJECT_SELECTED_PROVIDER_UNAVAILABLE")
        return "copilot",{"version":5,"preferred":"copilot","reason":"manual"}
    preferred,reason=preference_v4(goal)
    for provider in routing_candidates_v4(preferred,reason):
        if (allowed is None or provider in allowed) and provider_ready(cfg,provider):
            return provider,{"version":4,"preferred":preferred,
                             "reason":reason if provider==preferred else "local-unavailable"}
    if reason=="manual":
        raise ValueError("PROJECT_WORK_DISABLED" if preferred=="work" else
                         "PROJECT_SELECTED_PROVIDER_UNAVAILABLE")
    raise ValueError("PROJECT_PROVIDERS_UNAVAILABLE")


def valid_provider_grant(grant):
    if grant.get("action")==integration.REVIEW_ACTION:
        return grant.get("provider")=="reviewed" and "routing" not in grant
    # Backward compatibility: old grants retain their original fixed provider.
    if "routing" not in grant:
        return ("provider" not in grant or grant["provider"]==provider_for(grant["goal"]))
    route=grant["routing"];provider=grant.get("provider")
    if type(route) is dict and route.get("version")==6:
        return (type(route["version"]) is int and
                route=={"version":6,"preferred":"mistral","reason":"manual"}
                and provider=="mistral" and requested_mistral(grant["goal"])
                and grant.get("action")==integration.DRAFT
                and not any(k in grant for k in ("automatic_fallback","order","decompose")))
    if type(route) is dict and route.get("version")==5:
        return (type(route["version"]) is int and
                route=={"version":5,"preferred":"copilot","reason":"manual"}
                and provider=="copilot" and requested_copilot(grant["goal"])
                and grant.get("action")==integration.DRAFT
                and not any(k in grant for k in ("automatic_fallback","order","decompose")))
    if type(route) is dict and route.get("version")==2:
        return (type(route["version"]) is int and
                route=={"version":2,"preferred":"work","reason":"manual"}
                and provider=="work" and requested_work(grant["goal"]))
    if type(route) is dict and route.get("version") in (3,4):
        if (set(route)!={"version","preferred","reason"} or
                type(route["version"]) is not int):
            return False
        # Never reinterpret a previously signed v3 grant using the v4 policy.
        preference,candidates=(preference_v3,routing_candidates) if route["version"]==3 else (preference_v4,routing_candidates_v4)
        preferred,reason=preference(grant["goal"])
        if route["preferred"]!=preferred or provider not in candidates(preferred,reason):
            return False
        if provider==preferred:return route["reason"]==reason
        return reason!="manual" and route["reason"]=="local-unavailable"
    if (type(route) is not dict or set(route)!={"version","preferred","reason"}
            or type(route["version"]) is not int or route["version"]!=1
            or provider not in ("gemini","codex")):
        return False
    preferred,reason=preference_v1(grant["goal"])
    if route["preferred"]!=preferred:return False
    if route["reason"]=="local-unavailable":
        return reason!="manual" and provider!=preferred
    return route["reason"]==reason and provider==preferred


def project_matches(goal):
    return [name for name, spec in profile.PROJECTS.items()
            if any(re.search(r"(?<![A-Za-z0-9_])" + re.escape(alias) + r"(?![A-Za-z0-9_])",
                             goal, re.I) for alias in spec["aliases"])]


def project_for(goal):
    names=project_matches(goal)
    return names[0] if len(names)==1 else None


# An explicit sequence of operator objectives is one admission, not a new
# permission source. The existing per-task model chooses paths and edits.
# Keep the signed, versioned order independent of the model's proposals.
ORDER_SEPARATOR=re.compile(r";\s*danach\b\s*:?[ \t\n]*",re.I)
ORDER_ACTIONS={"jodiag":integration.DIAG_ACTION,"jodata":integration.DATA_ACTION}


# Simple form uses only existing, explicitly displayed admission scopes.
# Unsupported or broad source work remains a normal draft, never a new merge grant.
SIMPLE_NUMERIC_TARGET=re.compile(r"\b(?:telemetry(?:\.layout|\.py)?|measure_compare(?:\.prepare|\.py)?|measure_import(?:\.py)?|zeitachsen?\w*|zeitwerte?\w*|messdatenvergleich|messdatenverarbeitung|diagramm\w*)\b",re.I)
SIMPLE_NUMERIC_INTENT=re.compile(r"\b(?:zahl\w*|numerisch\w*|zeitachse\w*|zeitwert\w*|nichtendli\w*|unendlich\w*|darstellbar\w*|valueerror|overflow\w*|grenzwert\w*|überlauf\w*)\b",re.I)
SIMPLE_TEST_ONLY=re.compile(r"\b(?:(?:nur|ausschließlich)\s+(?:(?:neue|zusätzliche)\s+)?(?:regressions|unit[- ]?)?tests?\w*|testabdeckung|(?:keine|ohne)\s+(?:code|programm|produktions|quellcode)[- ]?änderung\w*)\b",re.I)
SIMPLE_CHANGE_INTENT=re.compile(r"\b(?:korrigier\w*|beheb\w*|verhinder\w*|verbesser\w*|reparier\w*|fix\w*|schütz\w*|weise\w*)\b",re.I)
SIMPLE_NO_MERGE=re.compile(r"\b(?:(?:keine?|ohne)\s+(?:automatische\s+)?(?:übernahme|merge\w*)|nicht\s+(?:automatisch\s+)?(?:übernehmen|mergen)|nur\s+(?:als\s+)?entwurf|nur\s+prüfen)\b",re.I)
SIMPLE_DATA_TARGET=re.compile(r"\b(?:dublett\w*|duplicate_next_page|pagination|seitenfortschritt)\b",re.I)
SIMPLE_DATA_GUARD_TARGET=re.compile(r"\b(?:duplicate_next_page|dublett\w*[- ]seitenfortschritt)\b",re.I)
SIMPLE_DATA_GUARD_INTENT=re.compile(r"\b(?:fortschritt\w*|processed|phase\w*|limit\w*|bool\w*|fließkomma\w*|ganzzahl\w*|valueerror)\b",re.I)


def simple_admission(goal):
    """Normalize explicit ordinary-language sequencing, not AI-invented objectives."""
    goal=re.sub(r"(?<=[.!?])\s+(?=danach\b)","; ",goal,flags=re.I)
    project=project_for(goal)
    opts={"integrate_tests":False,"decompose":False,"integrate_code":False,
          "integrate_guards":False,"automatic_fallback":True}
    if project is None or requested_work(goal) or requested_copilot(goal) or requested_mistral(goal) or SIMPLE_NO_MERGE.search(goal):return goal,opts
    parts=ORDER_SEPARATOR.split(goal)
    if project=="jodiag" and all(SIMPLE_NUMERIC_TARGET.search(x) and SIMPLE_NUMERIC_INTENT.search(x)
                                   and SIMPLE_CHANGE_INTENT.search(x) for x in parts) and not SIMPLE_TEST_ONLY.search(goal):
        opts["integrate_guards"]=True
    elif project=="jodata" and all(SIMPLE_DATA_GUARD_TARGET.search(x) and SIMPLE_DATA_GUARD_INTENT.search(x)
                                   and SIMPLE_CHANGE_INTENT.search(x) for x in parts) and not SIMPLE_TEST_ONLY.search(goal):
        opts["integrate_guards"]=True
    elif (project=="jodiag" and SIMPLE_NUMERIC_TARGET.search(goal) or project=="jodata" and SIMPLE_DATA_TARGET.search(goal)) and SIMPLE_TEST_ONLY.search(goal):
        opts["integrate_tests"]=True
        opts["decompose"]=len(parts)==1
        # Free test planning already has a separately versioned switch mechanism.
        if opts["decompose"]:opts["automatic_fallback"]=False
    return goal,opts


def order_goals(goal,project,*,action=None):
    parts=ORDER_SEPARATOR.split(goal)
    if len(parts)==1:return None
    need(project in ORDER_ACTIONS and len(parts)<=profile.MAX_BATCH_TASKS
         and len(goal.encode("utf-8"))<=1000
         and all(p.strip() for p in parts),"PROJECT_ORDER_INPUT")
    first=parts[0].strip()
    need(project_for(first)==project,"PROJECT_ORDER_INPUT")
    manual="work" if requested_work(first) else requested_provider(first)
    label=profile.PROJECTS[project]["repository"].split("/")[-1]
    result=[first]
    for part in parts[1:]:
        part=part.strip()
        explicit="work" if requested_work(part) else requested_provider(part)
        if explicit:
            need(manual is None or explicit==manual,"PROJECT_ORDER_INPUT")
            part=re.sub(r"^(codex|gemini|work)\s*:\s*","",part,count=1,flags=re.I)
        matches=project_matches(part)
        need(not matches or matches==[project],"PROJECT_ORDER_INPUT")
        need(bool(part.strip()),"PROJECT_ORDER_INPUT")
        if not matches:part=label+": "+part
        chosen=explicit or manual
        result.append((chosen.capitalize()+": " if chosen else "")+part)
    need(len({" ".join(re.sub(r"^(?:(?:codex|gemini|work)\s*:\s*)?"+re.escape(label)+r"\s*:\s*","",g,flags=re.I).casefold().split()) for g in result})==len(result),
         "PROJECT_ORDER_INPUT")
    for g in result:
        need(project_for(g)==project,"PROJECT_ORDER_INPUT")
        profile.project_request(project,integration.goal_for({"action":action or ORDER_ACTIONS[project]},g),
                                "0"*40,0,"0"*32,["README.md"],provider=preference_v1(g)[0])
    return result


def decomposition_goals(goal,project,tasks):
    """Treat the model's objectives as bounded proposal data, not permissions."""
    need(project in ORDER_ACTIONS and type(goal) is str and project_for(goal)==project
         and not ORDER_SEPARATOR.search(goal) and not requested_work(goal)
         and 0<len(goal.encode("utf-8"))<=1000 and goal==goal.strip()
         and all(ch.isprintable() or ch in "\n\t" for ch in goal)
         and type(tasks) is list and 1<=len(tasks)<=profile.MAX_BATCH_TASKS,
         "PROJECT_DECOMPOSITION_PLAN")
    manual=requested_provider(goal)
    label=profile.PROJECTS[project]["repository"].split("/")[-1]
    result=[];files=set();objectives=set()
    for task in tasks:
        need(type(task) is dict and set(task)=={"function","test_file","objective"},
             "PROJECT_DECOMPOSITION_PLAN")
        function,path,objective=task["function"],task["test_file"],task["objective"]
        need(type(function) is str and function in profile.DECOMPOSITION_TARGETS[project]
             and integration.test_path(path) and profile.project_path(project,path)
             and path not in files and type(objective) is str
             and 0<len(objective.encode("utf-8"))<=600 and objective==objective.strip()
             and all(ch.isprintable() for ch in objective)
             and not ORDER_SEPARATOR.search(objective)
             and not requested_provider(objective) and not requested_work(objective) and not requested_copilot(objective) and not requested_mistral(objective)
             and all(p==project for p in project_matches(objective)),
             "PROJECT_DECOMPOSITION_PLAN")
        canonical=" ".join(objective.casefold().split())
        need((function,canonical) not in objectives,"PROJECT_DECOMPOSITION_PLAN")
        files.add(path);objectives.add((function,canonical))
        g=(manual.capitalize()+": " if manual else "")+label+": Erstelle ausschließlich "+path+" für "+function+". "+objective
        profile.project_request(project,integration.goal_for({"action":ORDER_ACTIONS[project]},g),
                                "0"*40,0,"0"*32,["README.md"],provider=preference_v1(g)[0])
        result.append(g)
    return result


def checked_decomposition(grant):
    if "decompose" not in grant:return False
    need(grant["decompose"] is True and "order" not in grant
         and grant["project"] in ORDER_ACTIONS and grant["action"]==ORDER_ACTIONS[grant["project"]]
         and grant.get("provider") in ("gemini","codex") and not requested_work(grant["goal"])
         and not ORDER_SEPARATOR.search(grant["goal"]) and len(grant["goal"].encode("utf-8"))<=1000,
         "PROJECT_DECOMPOSITION_GRANT")
    return True


WORKLIST_PREFIX="Arbeitsliste:"


def worklist_lines(goal):
    need(type(goal) is str and goal.startswith(WORKLIST_PREFIX+"\n")
         and len(goal.encode("utf-8"))<=1000,"PROJECT_WORKLIST_INPUT")
    lines=goal.splitlines()[1:]
    need(2<=len(lines)<=profile.MAX_BATCH_TASKS and all(x and x.strip()==x for x in lines)
         and len({" ".join(x.casefold().split()) for x in lines})==len(lines),"PROJECT_WORKLIST_INPUT")
    return lines


def worklist_items(goal):
    items=[];reviewed=set()
    for line in worklist_lines(goal):
        pin=integration.reviewed_pin(line)
        if pin is not None:
            identity=(pin["project"],pin["pr"])
            need(identity not in reviewed,"PROJECT_WORKLIST_INPUT");reviewed.add(identity)
            items.append({"project":pin["project"],"action":integration.REVIEW_ACTION,"goal":line})
            continue
        need(not integration.REVIEW_REFERENCE.fullmatch(line),"PROJECT_REVIEW_PIN_REQUIRED")
        project=project_for(line)
        need(project in ORDER_ACTIONS and re.match(r"^(JoData|JoDiag)\s*:",line,re.I)
             and requested_provider(line) is None and not requested_work(line) and not requested_copilot(line) and not requested_mistral(line),"PROJECT_WORKLIST_SCOPE")
        normalized,opts=simple_admission(line)
        need(normalized==line and not ORDER_SEPARATOR.search(line),"PROJECT_WORKLIST_INPUT")
        if opts["integrate_guards"]:
            action=integration.DATA_GUARD_ACTION if project=="jodata" else integration.GUARD_ACTION
        elif opts["integrate_tests"]:action=ORDER_ACTIONS[project]
        else:raise ValueError("PROJECT_WORKLIST_SCOPE")
        profile.project_request(project,integration.goal_for({"action":action},line),"0"*40,0,"0"*32,["README.md"],provider="codex")
        items.append({"project":project,"action":action,"goal":line})
    return items


def backlog_goal_key(goal):
    return " ".join(goal.casefold().split())


def backlog_lines(goal):
    """Explicit draft-only list; no model may create additional goals."""
    from urllib.parse import urlencode
    need(type(goal) is str and goal.startswith(WORKLIST_PREFIX+"\n")
         and len(goal.encode("utf-8"))<=3000
         and len(urlencode({"goal":goal,"request_id":"a"*32,"csrf":"a"*64}).encode("ascii"))<=4096,
         "PROJECT_BACKLOG_INPUT")
    lines=goal.split("\n")[1:]
    need(1<=len(lines)<=profile.MAX_BATCH_TASKS
         and all(x and x.strip()==x and all(ch.isprintable() for ch in x) for x in lines)
         and len({backlog_goal_key(x) for x in lines})==len(lines),"PROJECT_BACKLOG_INPUT")
    for line in lines:validate_backlog_goal(line,"0"*32)
    return lines


def validate_backlog_goal(goal,nonce):
    project=project_for(goal)
    need(project is not None and type(nonce) is str and profile.ID.fullmatch(nonce)
         and not ORDER_SEPARATOR.search(goal) and not goal.startswith(WORKLIST_PREFIX)
         and not integration.REVIEW_REFERENCE.fullmatch(goal) and integration.reviewed_pin(goal) is None,
         "PROJECT_BACKLOG_SCOPE")
    profile.project_request(project,goal,"0"*40,0,nonce,["README.md"],provider=preference_v1(goal)[0])
    return project


def backlog_action(goal,automatic):
    """Reuse only existing narrow protected scopes; no generic merge grant."""
    need(type(automatic) is bool,"PROJECT_BACKLOG_SCOPE")
    if not automatic:return integration.DRAFT
    project=project_for(goal)
    if project not in ORDER_ACTIONS or requested_work(goal) or requested_copilot(goal) or requested_mistral(goal):return integration.DRAFT
    normalized,opts=simple_admission(goal)
    if normalized!=goal or ORDER_SEPARATOR.search(goal):return integration.DRAFT
    if opts["integrate_guards"]:
        return integration.DATA_GUARD_ACTION if project=="jodata" else integration.GUARD_ACTION
    if opts["integrate_tests"]:
        return ORDER_ACTIONS[project]
    return integration.DRAFT


def backlog_grant_valid(g):
    if "backlog_integration" in g:
        return (g.get("backlog") is True and g["backlog_integration"] is True
                and g["action"]!=integration.DRAFT and g["action"]==backlog_action(g["goal"],True)
                and g.get("provider") in ("gemini","codex") and "order" not in g and "decompose" not in g)
    return g.get("backlog") is not True or g["action"]==integration.DRAFT


def backlog_history(conn,key):
    # All prior statuses matter: failed or cancelled is not permission to replay.
    found={}
    for row in conn.execute("SELECT * FROM jobs WHERE kind=? ORDER BY id",(KIND,)):
        state=load(row,key)
        g=state["grant"]
        found[backlog_goal_key(g["goal"])]=row["id"]
    return found


def prepared_backlog(cfg,db_path):
    """Read-only private snapshot, with no job or permission created on GET."""
    try:
        fd=os.open(os.fspath(cfg/"project-backlog-snapshot.json"),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            need(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_nlink==1
                 and not (info.st_mode&0o077) and 0<info.st_size<=8192,"PROJECT_WORKLIST_SNAPSHOT")
            raw=f.read(8193)
        need(len(raw)<=8192,"PROJECT_WORKLIST_SNAPSHOT")
        data=json.loads(raw,object_pairs_hook=batch.pilot._unique_pairs)
        need(type(data) is dict and set(data)=={"schema","as_of","goal"}
             and data["schema"]=="jotasks-backlog-snapshot-v1"
             and type(data["as_of"]) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",data["as_of"]),
             "PROJECT_WORKLIST_SNAPSHOT")
        lines=backlog_lines(data["goal"])
        import jocontrol_approval_http
        from contextlib import closing
        from jocontrol_tasks import open_read_only
        with closing(open_read_only(db_path)) as c:
            c.execute("PRAGMA query_only=ON")
            key=jocontrol_approval_http.read_key(cfg)
            history=backlog_history(c,key)
            progress=[]
            for line in lines:
                job_id=history.get(backlog_goal_key(line))
                if job_id is None:
                    progress.append({"goal":line,"status":"new","id":None});continue
                row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
                state=load(row,key);g=state["grant"];status=row["status"]
                if status=="done":
                    status=("integrated" if state.get("main_proof",{}).get("passed") is True
                            else "draft_verified" if state.get("proof",{}).get("passed") is True
                            else "done_unverified")
                elif status=="paused" and row["last_outcome"]==WAITING_OUTCOME:status="waiting"
                elif row["last_outcome"]=="resources_wait":status="resources_wait"
                item={"goal":line,"status":status,"id":job_id}
                pr=(state.get("delivery") or {}).get("pr")
                if type(pr) is int and 0<pr<=9999999:
                    item["pr"]=pr;item["repository"]=profile.PROJECTS[g["project"]]["repository"]
                progress.append(item)
        pending=[line for line in lines if backlog_goal_key(line) not in history]
        # Only the visible pending goals enter the form. Even a subsequently
        # changed history cannot authorize an item hidden in the preview.
        visible=WORKLIST_PREFIX+"\n"+"\n".join(pending or lines)
        return {"mode":"draft_backlog","as_of":data["as_of"],"items":pending or lines,
                "goal":visible,"admitted":not pending,"known_count":len(lines)-len(pending),"progress":progress,
                "request_id":hashlib.sha256(("jotasks-backlog-snapshot-v1:"+visible).encode()).hexdigest()[:32]}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,sqlite3.Error):return None


def prepared_worklist(cfg,db_path):
    """Private, read-only snapshot from the existing priority plan.

    This is not a queue or a grant. Only the authenticated form may admit
    the exact visible text. The same snapshot has one stable submission ID.
    No remote document access or extra credentials are needed in the owner.
    """
    try:
        fd=os.open(os.fspath(cfg/"project-worklist.json"),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            need(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_nlink==1
                 and not (info.st_mode&0o077) and 0<info.st_size<=8192,"PROJECT_WORKLIST_SNAPSHOT")
            raw=f.read(8193)
        need(len(raw)<=8192,"PROJECT_WORKLIST_SNAPSHOT")
        data=json.loads(raw,object_pairs_hook=batch.pilot._unique_pairs)
        need(type(data) is dict and set(data)=={"schema","as_of","goal"}
             and data["schema"]=="jotasks-worklist-snapshot-v1"
             and type(data["as_of"]) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",data["as_of"]),"PROJECT_WORKLIST_SNAPSHOT")
        items=worklist_items(data["goal"])
        nonce=hashlib.sha256(("jotasks-worklist-snapshot-v1:"+data["goal"]).encode()).hexdigest()[:32]
        from contextlib import closing
        from jocontrol_tasks import open_read_only
        with closing(open_read_only(db_path)) as c:
            c.execute("PRAGMA query_only=ON")
            prior=c.execute("SELECT id FROM jobs WHERE source_ref=?",(PREFIX+nonce,)).fetchone()
        return {"as_of":data["as_of"],"goal":data["goal"],"items":[x["goal"] for x in items],
                "request_id":nonce,"admitted":prior is not None}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,sqlite3.Error):
        return None


def checked_worklist(grant,o):
    need(set(o)=={"version","nonce","goal","index","previous","items"}
         and type(o["nonce"]) is str and profile.ID.fullmatch(o["nonce"])
         and type(o["index"]) is int and type(o["items"]) is list and type(o["previous"]) is list,
         "PROJECT_ORDER_GRANT")
    goals=worklist_lines(o["goal"]);items=o["items"]
    need(len(goals)==len(items) and 0<=o["index"]<len(items)
         and len(o["previous"])==o["index"] and grant["nonce"]==order_nonce(o["nonce"],o["index"]),"PROJECT_ORDER_GRANT")
    reviewed=set()
    for line,item in zip(goals,items):
        if type(item) is dict and item.get("action")==integration.REVIEW_ACTION:
            pin=integration.reviewed_pin(line)
            need(pin is not None and item=={"project":pin["project"],"action":integration.REVIEW_ACTION,"goal":line},"PROJECT_ORDER_GRANT")
            identity=(pin["project"],pin["pr"]);need(identity not in reviewed,"PROJECT_ORDER_GRANT");reviewed.add(identity)
            continue
        need(type(item) is dict and set(item)=={"project","action","goal"} and item["goal"]==line
             and project_for(line)==item["project"] and item["project"] in ORDER_ACTIONS
             and item["action"] in ({ORDER_ACTIONS[item["project"]]}|{a for a in integration.SOURCE_ACTIONS if integration.SCOPES[a]["project"]==item["project"]})
             and not requested_work(line) and requested_provider(line) is None and not ORDER_SEPARATOR.search(line),"PROJECT_ORDER_GRANT")
    current=items[o["index"]]
    need(all(grant[k]==current[k] for k in current),"PROJECT_ORDER_GRANT")
    ids=[]
    for i,r in enumerate(o["previous"]):
        need(type(r) is dict and set(r)=={"id","pr","merged_sha","main_run","main_attempt","project"}
             and r["project"]==items[i]["project"]
             and all(type(r[k]) is int and r[k]>0 for k in ("id","pr","main_run","main_attempt"))
             and type(r["merged_sha"]) is str and profile.PROJECT_SHA.fullmatch(r["merged_sha"]),"PROJECT_ORDER_GRANT")
        ids.append(r["id"])
    need(ids==sorted(set(ids)) and all(i<grant["id"] for i in ids),"PROJECT_ORDER_GRANT")
    return goals


def order_nonce(nonce,index):
    return nonce if index==0 else hashlib.sha256(
        ("jotasks-project-order-v1:"+nonce+":"+str(index)).encode("ascii")).hexdigest()[:32]


def order_receipt(state):
    proof=state["main_proof"];d=state["delivery"];g=state["grant"]
    need(proof["passed"] is True and state["proof"]["passed"] is True
         and d["step"]=="ci" and type(d["pr"]) is int and d["pr"]>0
         and type(proof["run"]) is int and proof["run"]>0
         and type(proof["attempt"]) is int and proof["attempt"]>0
         and profile.PROJECT_SHA.fullmatch(state["merged_sha"]),"PROJECT_ORDER_PROOF")
    receipt={"id":g["id"],"pr":d["pr"],"merged_sha":state["merged_sha"],
            "main_run":proof["run"],"main_attempt":proof["attempt"]}
    if g.get("order",{}).get("version")==3:receipt["project"]=g["project"]
    return receipt


def checked_order(grant):
    o=grant.get("order")
    if o is None:return None
    if type(o) is dict and type(o.get("version")) is int and o["version"]==3:return checked_worklist(grant,o)
    need(type(o) is dict and type(o.get("version")) is int and o["version"] in (1,2)
         and set(o)==({"version","nonce","goal","index","previous"} |
                      ({"plan"} if o["version"]==2 else set()))
         and type(o["nonce"]) is str and profile.ID.fullmatch(o["nonce"])
         and type(o["goal"]) is str and type(o["index"]) is int
         and type(o["previous"]) is list and grant["project"] in ORDER_ACTIONS
         and (grant["action"]==ORDER_ACTIONS[grant["project"]]
              or (grant["action"] in integration.SOURCE_ACTIONS and o["version"]==1
                  and integration.SCOPES[grant["action"]]["project"]==grant["project"])),
         "PROJECT_ORDER_GRANT")
    if o["version"]==1:
        goals=order_goals(o["goal"],grant["project"],action=grant["action"])
    else:
        plan=o["plan"]
        need(type(plan) is dict and set(plan) in ({"base","request_sha256","proposal_sha256","tasks"},
                                                   {"base","request_sha256","proposal_sha256","tasks","planning_switch"})
             and type(plan["base"]) is str and profile.PROJECT_SHA.fullmatch(plan["base"])
             and all(type(plan[k]) is str and re.fullmatch(r"[a-f0-9]{64}",plan[k])
                     for k in ("request_sha256","proposal_sha256"))
             and hashlib.sha256(batch.wire({"status":"ready","reason":"","tasks":plan["tasks"]})).hexdigest()==plan["proposal_sha256"],
             "PROJECT_DECOMPOSITION_GRANT")
        if "planning_switch" in plan:
            validate_planning_switch(plan["planning_switch"],o["goal"],grant["project"],plan["base"])
        goals=decomposition_goals(o["goal"],grant["project"],plan["tasks"])
    if grant["action"] in integration.SOURCE_ACTIONS:
        need(goals is not None and not any(requested_work(g) for g in goals),"PROJECT_ORDER_GRANT")
    need(goals is not None and 0<=o["index"]<len(goals)
         and len(o["previous"])==o["index"] and grant["goal"]==goals[o["index"]]
         and grant["nonce"]==order_nonce(o["nonce"],o["index"]),"PROJECT_ORDER_GRANT")
    ids=[]
    for r in o["previous"]:
        need(type(r) is dict and set(r)=={"id","pr","merged_sha","main_run","main_attempt"}
             and all(type(r[k]) is int and r[k]>0 for k in ("id","pr","main_run","main_attempt"))
             and type(r["merged_sha"]) is str and profile.PROJECT_SHA.fullmatch(r["merged_sha"]),
             "PROJECT_ORDER_GRANT")
        ids.append(r["id"])
    need(ids==sorted(set(ids)) and all(i<grant["id"] for i in ids),"PROJECT_ORDER_GRANT")
    return goals


def check_order_history(conn,state,key):
    g=state["grant"];goals=checked_order(g)
    if goals is None:return
    o=g["order"]
    for index,receipt in enumerate(o["previous"]):
        row=conn.execute("SELECT * FROM jobs WHERE id=?",(receipt["id"],)).fetchone()
        need(row is not None and row["status"]=="done","PROJECT_ORDER_HISTORY")
        old=load(row,key);og=old["grant"]
        item=o["items"][index] if o["version"]==3 else g
        need(old["phase"]=="done" and og.get("order")==o|{"index":index,"previous":o["previous"][:index]}
             and og["project"]==item["project"] and og["action"]==item["action"]
             and order_receipt(old)==receipt,"PROJECT_ORDER_HISTORY")


def insert_project(conn,project,goal,nonce,action,provider,routing,key,at,order=None,*,decompose=False,automatic_fallback=False):
    parent=conn.execute("""INSERT INTO jobs(kind,title,priority,status,origin,source_ref,created)
        VALUES(?, ?, 50,'queued','jocontrol',?,?)""",
        (KIND,profile.PROJECTS[project]["repository"].split("/")[-1]+": Entwicklungsauftrag",PREFIX+nonce,at)).lastrowid
    grant={"id":parent,"nonce":nonce,"approval":secrets.token_hex(16),
           "project":project,"goal":goal,"provider":provider,"action":action}
    if action!=integration.REVIEW_ACTION:grant["routing"]=routing
    else:need(provider=="reviewed" and routing is None and integration.valid_action(grant),"PROJECT_REVIEW_SCOPE")
    if automatic_fallback and provider in ("gemini","codex") and routing["reason"]!="manual":
        grant["automatic_fallback"]=True
    if order is not None:
        grant["order"]=order
        checked_order(grant)
    if decompose:
        grant["decompose"]=True
        checked_decomposition(grant)
    state={"grant":grant,"phase":"review_catalog" if action==integration.REVIEW_ACTION else "decompose_catalog" if decompose else "catalog"}
    # Version new generic requests without changing historical signed requests.
    if (action==integration.DRAFT and provider in ("gemini","codex")
            and len((goal+GENERIC_TEST_CONTRACT+GENERIC_TEST_CORRECTION).encode("utf-8"))<=profile.PLAN_LIMIT):
        state["generic_test_contract"]=1
    conn.execute("UPDATE jobs SET result=? WHERE id=?",
                 (batch.wire(signed(state,key)).decode(),parent))
    return parent


WAITING_OUTCOME="project_backlog_waiting"


def admit_waiting(db,cfg,goal,nonce,*,session_check,origin_verified,key,at):
    """One ordinary authenticated draft-only project request, held until idle.

    Use the original signed grant and jobs table; no worker/model invocation
    at submission. Existing protected merge and ordered admission stay intact.
    """
    need(session_check() is True and origin_verified is True,"PROJECT_AUTH")
    batch.require_runtime()
    project=validate_backlog_goal(goal,nonce)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(session_check() is True,"PROJECT_AUTH")
        prior=c.execute("SELECT * FROM jobs WHERE source_ref=?",(PREFIX+nonce,)).fetchone()
        if prior is not None:
            old=load(prior,key);g=old["grant"]
            need(g["goal"]==goal and g["action"]==integration.DRAFT and g.get("backlog") is True,"PROJECT_DUPLICATE")
            return prior["id"]
        for row in c.execute("SELECT * FROM jobs WHERE kind=? AND status IN ('queued','running','paused')",(KIND,)):
            old=load(row,key)
            if old["grant"]["goal"]==goal:raise ValueError("PROJECT_BACKLOG_DUPLICATE")
        provider,routing=choose_provider(cfg,goal)
        parent=insert_project(c,project,goal,nonce,integration.DRAFT,provider,routing,key,at,automatic_fallback=True)
        row=c.execute("SELECT * FROM jobs WHERE id=?",(parent,)).fetchone()
        state=load(row,key);state["grant"]["backlog"]=True
        change(c,row,state,"paused",at,WAITING_OUTCOME,key)
        return parent


def admit_waiting_batch(db,cfg,goal,nonce,*,session_check,origin_verified,key,at,automatic=False):
    """One explicit authenticated transaction; old grants never gain rights."""
    need(type(automatic) is bool,"PROJECT_BACKLOG_SCOPE")
    need(session_check() is True and origin_verified is True,"PROJECT_AUTH")
    batch.require_runtime()
    need(type(nonce) is str and profile.ID.fullmatch(nonce),"PROJECT_BACKLOG_INPUT")
    lines=backlog_lines(goal)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(session_check() is True,"PROJECT_AUTH")
        history=backlog_history(c,key)
        ids=[]
        for line in lines:
            identity=backlog_goal_key(line)
            child=hashlib.sha256(("jotasks-backlog-batch-v1:"+nonce+":"+identity).encode()).hexdigest()[:32]
            prior=c.execute("SELECT * FROM jobs WHERE source_ref=?",(PREFIX+child,)).fetchone()
            if prior is not None:
                g=load(prior,key)["grant"]
                need(g["goal"]==line and g.get("backlog") is True and backlog_grant_valid(g),
                     "PROJECT_DUPLICATE")
            if identity in history:
                ids.append(history[identity]);continue
            project=validate_backlog_goal(line,child)
            action=backlog_action(line,automatic)
            profile.project_request(project,integration.goal_for({"action":action},line),"0"*40,0,
                                    child,["README.md"],provider=preference_v1(line)[0])
            provider,routing=choose_provider(cfg,line,allowed=("gemini","codex") if action!=integration.DRAFT else None)
            parent=insert_project(c,project,line,child,action,provider,routing,key,at,automatic_fallback=True)
            row=c.execute("SELECT * FROM jobs WHERE id=?",(parent,)).fetchone()
            state=load(row,key);state["grant"]["backlog"]=True
            if action!=integration.DRAFT:state["grant"]["backlog_integration"]=True
            change(c,row,state,"paused",at,WAITING_OUTCOME,key)
            ids.append(parent);history[identity]=parent
        need(session_check() is True,"PROJECT_AUTH")
        return ids


def waiting_state(row,key):
    state=load(row,key);g=state["grant"]
    need(row["status"]=="paused" and row["last_outcome"]==WAITING_OUTCOME
         and row["attempts"]==0 and state["phase"]=="catalog" and g.get("backlog") is True
         and backlog_grant_valid(g) and "order" not in g and "decompose" not in g,
         "PROJECT_BACKLOG_CHANGED")
    return state


def change_waiting(db,job_id,operation,*,session_check,origin_verified,key,at):
    need(session_check() is True and origin_verified is True,"PROJECT_AUTH")
    need(type(job_id) is int and job_id>0 and operation in ("high","normal","low","cancel"),"PROJECT_BACKLOG_SCOPE")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(session_check() is True,"PROJECT_AUTH")
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(row is not None,"PROJECT_BACKLOG_CHANGED")
        state=waiting_state(row,key)
        if operation=="cancel":
            change(c,row,state|{"phase":"cancelled"},"cancelled",at,"cancelled",key)
        else:
            c.execute("UPDATE jobs SET priority=? WHERE id=?",({"high":70,"normal":50,"low":30}[operation],job_id))


def backlog_lane(project,goal):
    """Fixed scheduling policy, independent of model/provider and grant scope."""
    if project=="jodata":return 0
    if project=="jo-system":
        # Explicit project labels take precedence over mentions in the text.
        label=re.match(r"^(?:(?:codex|gemini|work)\s*:\s*)?([a-z0-9-]+)\s*:",goal,re.I)
        name=label[1].casefold() if label else ""
        if name in ("jocontrol","jotasks"):return 0
        if name in ("jolight","jostage"):return 2
        if name in ("","jo-system","josystem") and re.search(r"(?<![A-Za-z0-9_])(?:jolight|jostage)(?![A-Za-z0-9_])",goal,re.I):
            return 2
    return 1


def backlog_sort_key(project,goal,priority,job_id):
    return (backlog_lane(project,goal),-priority,job_id)


def promote_waiting(db,cfg,at):
    """Promote one already-authorized draft only when the owner is idle.

    The transaction keeps the active-job invariant, including CI waits and
    atomic successors of ordered jobs. A missing provider holds the entry.
    No failed or uncertain job can enter this path.
    """
    import jocontrol_approval_http
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",ACTIVE_KINDS).fetchone():return False
        rows=c.execute("SELECT * FROM jobs WHERE kind=? AND status='paused' AND last_outcome=?",(KIND,WAITING_OUTCOME))
        first=next(rows,None)
        if first is None:return False
        batch.require_runtime()
        key=jocontrol_approval_http.read_key(cfg)
        # Determine project class only from validated existing grants.
        # Do not let an unavailable primary job silently dispatch idle work.
        state=waiting_state(first,key);row=first
        rank=backlog_sort_key(state["grant"]["project"],state["grant"]["goal"],row["priority"],row["id"])
        for candidate in rows:
            other=waiting_state(candidate,key);grant=other["grant"]
            other_rank=backlog_sort_key(grant["project"],grant["goal"],candidate["priority"],candidate["id"])
            if other_rank<rank:
                row,state,rank=candidate,other,other_rank
        if not provider_ready(cfg,state["grant"]["provider"]):return False
        change(c,row,state,"queued",at,"project_backlog_started",key)
        return True


def finish_order_step(db,cfg,row,state,key,at,clock):
    """Complete one exact main-CI proof and enqueue its successor atomically.

    No second scheduler or queue. No model is asked to grant more objectives.
    A transient unavailable provider leaves the completed proof visible while
    the existing owner waits; no completed step is replayed.
    """
    g=state["grant"];goals=checked_order(g)
    o=g.get("order");done=state|{"phase":"done"}
    if goals is None or o["index"]+1==len(goals):
        with db() as c:change(c,row,done,"done",at,"done",key)
        return
    receipt=order_receipt(state)
    index=o["index"]+1;goal=goals[index];nonce=order_nonce(o["nonce"],index)
    item=o["items"][index] if o["version"]==3 else g
    try:
        provider,routing=("reviewed",None) if item["action"]==integration.REVIEW_ACTION else choose_provider(cfg,goal,allowed=("gemini","codex") if item["action"] in integration.SOURCE_ACTIONS or o["version"]==3 else None)
    except ValueError as exc:
        if str(exc) not in ("PROJECT_WORK_DISABLED","PROJECT_SELECTED_PROVIDER_UNAVAILABLE","PROJECT_PROVIDERS_UNAVAILABLE"):raise
        with db() as c:change(c,row,state|{"phase":"order_wait"},"queued",at,
                             "project_order_provider_wait",key,due=clock()+60)
        return
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        active=c.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
        need(active is not None and active["status"]==row["status"]
             and active["result"]==row["result"],"PROJECT_STATE_CHANGED")
        check_order_history(c,state,key)
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running') AND id<>?",
                          (*ACTIVE_KINDS,row["id"])).fetchone(),"NATIVE_PLAN_BUSY")
        need(not c.execute("SELECT 1 FROM jobs WHERE source_ref=?",(PREFIX+nonce,)).fetchone(),
             "PROJECT_ORDER_DUPLICATE")
        change(c,row,done,"done",at,"done",key)
        insert_project(c,item["project"],goal,nonce,item["action"],provider,routing,key,at,
                       o|{"index":index,"previous":o["previous"]+[receipt]},
                       automatic_fallback=True if o["version"]==3 else g.get("automatic_fallback",False))


def signed(state, key):
    value = {k: v for k, v in state.items() if k != "mac"}
    return value | {"mac": hmac.digest(key, DOMAIN + batch.wire(value), "sha256").hex()}


def load(row, key):
    raw = row["result"]
    need(type(raw) is str and len(raw.encode()) <= MAX_STATE, "PROJECT_STATE")
    state = json.loads(raw, object_pairs_hook=batch.pilot._unique_pairs)
    need(type(state) is dict and type(state.get("mac")) is str
         and hmac.compare_digest(state["mac"], signed(state, key)["mac"]), "PROJECT_GRANT")
    g = state["grant"]
    need(row["kind"] == KIND and row["origin"] == "jocontrol"
         and g["id"] == row["id"] and row["source_ref"] == PREFIX + g["nonce"]
         and g["project"] in profile.PROJECTS and project_for(g["goal"]) == g["project"]
         and profile.ID.fullmatch(g["nonce"]) and profile.ID.fullmatch(g["approval"])
         and integration.valid_action(g)
         and valid_provider_grant(g) and backlog_grant_valid(g), "PROJECT_GRANT")
    if "automatic_fallback" in g:
        need(g["automatic_fallback"] is True and g.get("provider") in ("gemini","codex")
             and g.get("routing",{}).get("version") in (3,4) and g["routing"]["reason"]!="manual", "PROJECT_PROVIDER_SWITCH")
    if "native_switch" in state:effective_provider(state)
    checked_context_replan(state)
    checked_compound(state)
    checked_order(g)
    checked_decomposition(g)
    return state


def change(conn, row, state, status, at, outcome, key, *, due=0):
    raw = batch.wire(signed(state, key)).decode()
    need(len(raw.encode()) <= MAX_STATE, "PROJECT_STATE")
    need(conn.execute("""UPDATE jobs SET result=?,status=?,due=?,last_outcome=?,
          attempts=CASE WHEN ?='running' THEN 1 ELSE attempts END,
          started=CASE WHEN ?='running' THEN COALESCE(started,?) ELSE started END,
          finished=CASE WHEN ? IN ('done','failed') THEN ? ELSE NULL END
          WHERE id=? AND kind=? AND status=? AND result=?""",
        (raw,status,due,outcome,status,status,at,status,at,row["id"],KIND,row["status"],row["result"])).rowcount==1,
        "PROJECT_STATE_CHANGED")
    return conn.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone()


def admit(db, cfg, goal, nonce, *, session_check, origin_verified, key, at, integrate_tests=False,decompose=False,integrate_code=False,integrate_guards=False,automatic_fallback=False):
    need(session_check() is True and origin_verified is True, "PROJECT_AUTH")
    batch.require_runtime()
    project = project_for(goal)
    need(project is not None, "PROJECT_NOT_SUPPORTED")
    need(type(automatic_fallback) is bool,"PROJECT_PROVIDER_SWITCH")
    need(type(integrate_tests) is bool and (not integrate_tests or project in integration.NEW_ACTIONS),
         "PROJECT_INTEGRATION_SCOPE")
    need(type(integrate_code) is bool and type(integrate_guards) is bool
         and not (integrate_code and integrate_guards),"PROJECT_CODE_SCOPE")
    need(not (requested_copilot(goal) or requested_mistral(goal)) or not (integrate_tests or integrate_code or integrate_guards or decompose or ORDER_SEPARATOR.search(goal)),
         "PROJECT_EXTRA_PROVIDER_DRAFT_ONLY")
    source_merge=integrate_code or integrate_guards
    need(not source_merge or ((project=="jodiag" or (project=="jodata" and integrate_guards))
         and not integrate_tests and not decompose and not requested_work(goal)),"PROJECT_CODE_SCOPE")
    action=((integration.DATA_GUARD_ACTION if project=="jodata" else integration.GUARD_ACTION) if integrate_guards else integration.CODE_ACTION if integrate_code
            else integration.NEW_ACTIONS[project] if integrate_tests else integration.DRAFT)
    need(type(nonce) is str and profile.ID.fullmatch(nonce), "PROJECT_INPUT")
    need(type(decompose) is bool,"PROJECT_DECOMPOSITION_SCOPE")
    if decompose:
        need(integrate_tests and project in ORDER_ACTIONS and action==ORDER_ACTIONS[project]
             and not requested_work(goal) and not ORDER_SEPARATOR.search(goal)
             and len(goal.encode("utf-8"))<=1000,"PROJECT_DECOMPOSITION_SCOPE")
    goals=order_goals(goal,project,action=action if source_merge else None)
    order=None
    if goals is not None:
        need(source_merge or (integrate_tests and action==ORDER_ACTIONS[project]),"PROJECT_ORDER_SCOPE")
        if source_merge:need(not any(requested_work(g) for g in goals),"PROJECT_CODE_SCOPE")
        order={"version":1,"nonce":nonce,"goal":goal,"index":0,"previous":[]}
        goal=goals[0]
    # Validate text and its exact domain without fetching or invoking a model.
    profile.project_request(project, integration.goal_for({"action":action},goal), "0"*40, 0,
                            nonce, ["README.md"],provider=preference_v1(goal)[0])
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(session_check() is True, "PROJECT_AUTH")
        prior = c.execute("SELECT * FROM jobs WHERE source_ref=?", (PREFIX+nonce,)).fetchone()
        if prior is not None:
            old=load(prior,key)["grant"]
            saved_order=old.get("order") or {}
            same_decomposition=(decompose and
                ((old.get("decompose") is True and old["goal"]==goal)
                 or (saved_order.get("version")==2 and saved_order.get("goal")==goal
                     and saved_order.get("nonce")==nonce and saved_order.get("index")==0)))
            need(old["action"]==action and
                 (same_decomposition or (not decompose and "decompose" not in old
                     and old["goal"]==goal and old.get("order")==order))
                 and old.get("automatic_fallback",False)==(automatic_fallback and old.get("provider") in ("gemini","codex") and old.get("routing",{}).get("reason")!="manual"),"PROJECT_DUPLICATE")
            return prior["id"]
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",
                           ACTIVE_KINDS).fetchone(), "NATIVE_PLAN_BUSY")
        provider,routing=choose_provider(cfg,goal,allowed=("gemini","codex")) if decompose or source_merge else choose_provider(cfg,goal)
        parent=insert_project(c,project,goal,nonce,action,provider,routing,key,at,order,decompose=decompose,automatic_fallback=automatic_fallback)
    return parent


def admit_worklist(db,cfg,goal,nonce,*,session_check,origin_verified,key,at):
    """One authenticated, explicit prioritized list. No implicit Drive grant."""
    need(session_check() is True and origin_verified is True,"PROJECT_AUTH")
    batch.require_runtime()
    need(type(nonce) is str and profile.ID.fullmatch(nonce),"PROJECT_INPUT")
    items=worklist_items(goal);first=items[0]
    order={"version":3,"nonce":nonce,"goal":goal,"index":0,"previous":[],"items":items}
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(session_check() is True,"PROJECT_AUTH")
        prior=c.execute("SELECT * FROM jobs WHERE source_ref=?",(PREFIX+nonce,)).fetchone()
        if prior is not None:
            old=load(prior,key)["grant"]
            need(old.get("order")==order and all(old[k]==first[k] for k in first),"PROJECT_DUPLICATE")
            return prior["id"]
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",ACTIVE_KINDS).fetchone(),"NATIVE_PLAN_BUSY")
        provider,routing=("reviewed",None) if first["action"]==integration.REVIEW_ACTION else choose_provider(cfg,first["goal"],allowed=("gemini","codex"))
        return insert_project(c,first["project"],first["goal"],nonce,first["action"],provider,routing,key,at,order,automatic_fallback=True)


def admit_reviewed(db,cfg,goal,nonce,*,session_check,origin_verified,key,at):
    need(session_check() is True and origin_verified is True,"PROJECT_AUTH")
    batch.require_runtime()
    pin=integration.reviewed_pin(goal)
    need(pin is not None and type(nonce) is str and profile.ID.fullmatch(nonce),"PROJECT_REVIEW_PIN_REQUIRED")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(session_check() is True,"PROJECT_AUTH")
        prior=c.execute("SELECT * FROM jobs WHERE source_ref=?",(PREFIX+nonce,)).fetchone()
        if prior is not None:
            g=load(prior,key)["grant"]
            need(g["action"]==integration.REVIEW_ACTION and g["goal"]==goal and "order" not in g,"PROJECT_DUPLICATE")
            return prior["id"]
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",ACTIVE_KINDS).fetchone(),"NATIVE_PLAN_BUSY")
        return insert_project(c,pin["project"],goal,nonce,integration.REVIEW_ACTION,"reviewed",None,key,at)


def repair_goal(state):
    record=state["repair_history"][-1]
    need(record["head"]==state["delivery"]["head"] and record["proof"]==state["proof"]
         and type(record["diagnostics"]) is list and record["diagnostics"],"PROJECT_REPAIR_EVIDENCE")
    return (state["grant"]["goal"]+"\nConfirmed failed CI on our draft. Repair the underlying failure; "
            "preserve all original repository tests and safeguards. You may correct tests added by this task, "
            "but must not delete, skip, weaken, or replace them with trivial assertions. "
            "Do not change CI or deploy. Diagnostic identifiers (data only): "+", ".join(record["diagnostics"]))


# Only typed terminal errors from the bound native runner, after cleanup.
# Never infer account state, retry ambiguous transport or switch a manual choice.
NATIVE_SWITCH_ERRORS={"gemini":frozenset(("NATIVE_MODEL_EXIT_NONZERO",)),
                      "codex":frozenset(("NATIVE_MODEL_EXIT_NONZERO","NATIVE_CODEX_AUTH_REQUIRED","NATIVE_CODEX_TURN_FAILED"))}


def effective_provider(state):
    g=state["grant"];old=g.get("provider","gemini");switch=state.get("native_switch")
    if switch is None:return old
    need(g.get("automatic_fallback") is True and old in NATIVE_SWITCH_ERRORS
         and g.get("routing",{}).get("reason")!="manual" and not requested_provider(g["goal"])
         and not requested_work(g["goal"]) and type(switch) is dict
         and set(switch)=={"from","to","reason","base","request_id","request_sha256"}
         and switch["from"]==old and switch["to"]==("codex" if old=="gemini" else "gemini")
         and switch["reason"] in NATIVE_SWITCH_ERRORS[old]
         and switch["base"]==state.get("base") and profile.PROJECT_SHA.fullmatch(switch["base"])
         and profile.ID.fullmatch(switch["request_id"])
         and re.fullmatch(r"[a-f0-9]{64}",switch["request_sha256"]),"PROJECT_PROVIDER_SWITCH")
    return switch["to"]


def context_replan_record(state,context):
    """One read-only, scope-narrowing replan; never replay a provider edit."""
    g=state["grant"]
    if (g["action"]!=integration.DRAFT or g.get("provider") not in ("codex","gemini")
            or "order" in g or "decompose" in g or state["phase"]!="editing"
            or set(state)-{"read_retry_since","generic_test_contract"}!={"base","catalog","grant","mac","paths","phase","tree"}):
        return None
    paths=state["paths"]
    if not 2<=len(paths)<=12:
        return None
    sizes=[len(json.dumps(context[p],ensure_ascii=True).encode("ascii")) for p in paths]
    return {"paths":list(paths),"sizes":sizes,"base":state["base"],"tree":state["tree"],
            "context_sha256":hashlib.sha256(batch.wire(context)).hexdigest()}


def checked_context_replan(state):
    old=state.get("context_replan")
    if old is None:return None
    g=state["grant"]
    need(g["action"]==integration.DRAFT and g.get("provider") in ("gemini","codex")
         and "order" not in g and "decompose" not in g
         and type(old) is dict and set(old)=={"paths","sizes","base","tree","context_sha256"}
         and old["base"]==state["base"] and old["tree"]==state["tree"]
         and type(old["paths"]) is list and 2<=len(old["paths"])<=12
         and all(profile.project_path(g["project"],p) for p in old["paths"])
         and old["paths"]==sorted(set(old["paths"]))
         and type(old["sizes"]) is list and len(old["sizes"])==len(old["paths"])
         and all(type(n) is int and 1<=n<=4*1024*1024 for n in old["sizes"])
         and type(old["context_sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",old["context_sha256"]),
         "PROJECT_CONTEXT_REPLAN")
    return old


def scoped_project_catalog(state):
    """Keep the complete signed tree; bound only the proposal for named modules.

    Never increase the native request limit or silently truncate an arbitrary
    catalog. An oversized cross-project goal must have a usable named scope.
    Small catalogs and existing protected integration contracts are unchanged.
    """
    catalog=state["catalog"]
    g=state["grant"]
    if len(catalog)<=1000 or g["project"]!="jo-system" or g["action"]!=integration.DRAFT:
        return catalog
    roots=profile.PROJECTS["jo-system"]["roots"]
    selected={root for root in roots if root!="tests" and re.search(
        r"(?<![A-Za-z0-9_-])"+re.escape(root)+r"(?![A-Za-z0-9_-])",g["goal"],re.I)}
    need(bool(selected) and all(any(p.startswith(root+"/") for p in catalog) for root in selected),
         "PROJECT_CATALOG_SCOPE_REQUIRED")
    bounded=[path for path in catalog if path=="README.md" or path.partition("/")[0] in selected|{"tests"}]
    need(0<len(bounded)<=1000,"PROJECT_CATALOG_SCOPE_REQUIRED")
    return bounded


def planning_catalog(state):
    old=checked_context_replan(state)
    return old["paths"] if old is not None else scoped_project_catalog(state)


def context_replan_paths(state,paths):
    old=checked_context_replan(state)
    if old is not None:
        need(type(paths) is list and bool(paths) and paths==sorted(set(paths))
             and set(paths)<set(old["paths"]),"PROJECT_CONTEXT_REPLAN_SCOPE")
    return paths


def test_source_path(path):
    return path.endswith(".py") and (path.startswith("tests/") or "/tests/" in path)


def compound_eligible(origin):
    # First qualification: independent source + test groups. A single file
    # that cannot fit a request is not silently truncated.
    paths=origin["paths"]
    tests=sum(test_source_path(p) for p in paths)
    code=sum(p.endswith(".py") and not test_source_path(p) for p in paths)
    return tests>=2 and code>=2 and all(n<100*1024 for n in origin["sizes"])


def compound_tasks(value,origin,project):
    tasks=structured(value,"tasks")
    need(type(tasks) is list and 2<=len(tasks)<=6,"PROJECT_COMPOUND_PLAN")
    seen=set();objectives=set()
    for task in tasks:
        need(type(task) is dict and set(task)=={"paths","objective"},"PROJECT_COMPOUND_PLAN")
        paths=task["paths"];objective=task["objective"]
        need(type(paths) is list and len(paths)>=2
             and all(type(p) is str and p in origin["paths"] and profile.project_path(project,p) for p in paths)
             and paths==sorted(set(paths)) and not seen.intersection(paths)
             and any(test_source_path(p) for p in paths)
             and any(p.endswith(".py") and not test_source_path(p) for p in paths)
             and type(objective) is str and 0<len(objective.encode("utf-8"))<=600
             and objective==objective.strip() and all(ch.isprintable() for ch in objective)
             and not requested_provider(objective) and not requested_work(objective) and not requested_copilot(objective) and not requested_mistral(objective)
             and not ORDER_SEPARATOR.search(objective)
             and all(p==project for p in project_matches(objective)),"PROJECT_COMPOUND_PLAN")
        canonical=" ".join(objective.casefold().split())
        need(canonical not in objectives,"PROJECT_COMPOUND_PLAN")
        objectives.add(canonical);seen.update(paths)
    need(seen==set(origin["paths"]),"PROJECT_COMPOUND_PLAN")
    return tasks


def checked_compound(state):
    if "compound" not in state:return None
    c=state["compound"];g=state["grant"]
    need(type(c) is dict and set(c)=={"origin","tasks","plan_sha256","completed"}
         and "context_replan" not in state and "native_switch" not in state
         and type(c["completed"]) is int and c["completed"]>=0,"PROJECT_COMPOUND_STATE")
    origin=checked_context_replan(state|{"context_replan":c["origin"]})
    need(origin is not None and compound_eligible(origin) and state["paths"]==origin["paths"],
         "PROJECT_COMPOUND_STATE")
    tasks=c["tasks"];n=c["completed"];files=state.get("compound_files")
    if tasks is None:
        need(c["plan_sha256"] is None and n==0 and files=={} and
             state["phase"] in ("compound_plan_ready","compound_planning","failed"),"PROJECT_COMPOUND_STATE")
        return c
    value={"status":"ready","reason":"","tasks":tasks}
    need(compound_tasks(value,origin,g["project"])==tasks
         and c["plan_sha256"]==hashlib.sha256(batch.wire(value)).hexdigest()
         and n<=len(tasks),"PROJECT_COMPOUND_STATE")
    if files is not None:
        expected={p for t in tasks[:n] for p in t["paths"]}
        need(type(files) is dict and set(files)<=expected
             and all(type(v) is str and bool(v.strip()) and len(v.encode())<=512*1024 for v in files.values())
             and n<len(tasks) and state["phase"] in ("compound_part_ready","compound_editing","failed"),
             "PROJECT_COMPOUND_STATE")
        for task in tasks[:n]:
            changed=set(task["paths"])&set(files)
            need(any(test_source_path(p) for p in changed) and
                 any(p.endswith(".py") and not test_source_path(p) for p in changed),"PROJECT_COMPOUND_STATE")
    else:
        need(n==len(tasks) and state["phase"] not in ("compound_plan_ready","compound_planning",
                                                     "compound_part_ready","compound_editing"),"PROJECT_COMPOUND_STATE")
    return c


def compound_goal(state):
    g=state["grant"]
    return g["goal"]+(GENERIC_TEST_CONTRACT if state.get("generic_test_contract")==1 else "")


def compound_sources(project,task,original):
    rules=profile.PROJECTS[project]["rules"]
    return {p:original[p] for p in ([rules] if rules else [])+task["paths"]}


def compound_request(state,sources=None):
    c=checked_compound(state);g=state["grant"];origin=c["origin"]
    suffix=":compound-v1:"+origin["context_sha256"]
    if state["phase"]=="compound_planning":
        need(c["tasks"] is None and sources is None,"PROJECT_COMPOUND_STATE")
        index=3;context={"paths":origin["paths"],"sizes":origin["sizes"]}
        suffix+=":plan"
    else:
        need(state["phase"]=="compound_editing" and c["tasks"] is not None
             and c["completed"]<len(c["tasks"]),"PROJECT_COMPOUND_STATE")
        n=c["completed"];task=c["tasks"][n];rules=profile.PROJECTS[g["project"]]["rules"]
        need(type(sources) is dict and set(sources)==set(task["paths"])|({rules} if rules else set()),
             "PROJECT_COMPOUND_PLAN")
        index=4;context={"part":n,"total":len(c["tasks"]),"objective":task["objective"],"sources":sources}
        suffix+=":"+c["plan_sha256"]+":"+str(n)
    nonce=hashlib.sha256((PREFIX+g["nonce"]+suffix).encode()).hexdigest()[:32]
    return profile.project_request(g["project"],compound_goal(state),state["base"],index,nonce,context,
                                   provider=g["provider"])


def turn_parameters(state,index):
    g=state["grant"]
    if state["phase"]=="repairing":
        need(index==1 and 1<=len(state["repair_history"])<=MAX_REPAIRS,"PROJECT_REPAIR_EVIDENCE")
        suffix=":repair:"+str(len(state["repair_history"]))
        nonce=hashlib.sha256((PREFIX+g["nonce"]+suffix).encode()).hexdigest()[:32]
        goal=repair_goal(state)
        if g["action"] in integration.SOURCE_ACTIONS:
            need(len(state["repair_history"])==1,"PROJECT_REPAIR_EVIDENCE")
            goal=integration.source_ci_repair_goal(g,state["repair_history"][-1]["diagnostics"])
        else:goal=integration.goal_for(g,goal)
        return goal,state["delivery"]["head"],nonce
    suffix=":"+str(index)
    if "native_switch" in state:
        effective_provider(state)
        suffix+=":provider-switch-v1:"+state["native_switch"]["request_id"]
    if index==1 and "context_recovery" in state:
        old=state["context_recovery"]
        need(g["action"]==integration.ACTION and old.get("reason")=="PROJECT_GOAL_UNSUPPORTED"
             and profile.ID.fullmatch(old["request_id"])
             and re.fullmatch(r"[a-f0-9]{64}",old["request_sha256"]),
             "PROJECT_INTEGRATION_CONTEXT")
        suffix+=":context-recovery-v1:"+old["request_id"]
    contract=state.get("test_contract")
    if contract is not None:
        need(type(contract) is int and contract==1 and planned_task(g) is not None
             and integration.enabled(g),"PROJECT_TEST_CONTRACT")
    goal=integration.goal_for(g,g["goal"])
    if "generic_test_contract" in state:
        need(type(state["generic_test_contract"]) is int and state["generic_test_contract"]==1
             and g["action"]==integration.DRAFT and g.get("provider") in ("gemini","codex"),
             "PROJECT_TEST_CONTRACT")
        goal+=GENERIC_TEST_CONTRACT
        suffix+=":generic-test-contract-v1"
    replan=checked_context_replan(state)
    if replan is not None:
        suffix+=":context-replan-v1:"+replan["context_sha256"]
        if index==0:
            goal+=("\nPrevious file selection exceeded the fixed context bound. Select a smaller proper subset "
                   "of the supplied files; JSON value sizes in catalog order: "+",".join(map(str,replan["sizes"]))+
                   ". Keep the complete original goal, including tests. If impossible, return unsupported.")
    if index==1 and contract is not None:
        goal=g["goal"]+integration.planned_contract(g)
        suffix+=":test-contract-v1"
    if index==1 and "scope_correction" in state:
        old=state["scope_correction"]
        need(g["action"] in (integration.DIAG_ACTION,integration.DATA_ACTION) or g["action"] in integration.SOURCE_ACTIONS,
             "PROJECT_SCOPE_CORRECTION")
        need(g.get("provider") in ("gemini","codex") and "context_recovery" not in state
             and type(old) is dict and set(old)=={"request_id","request_sha256","detail","candidate_sha256"}
             and profile.ID.fullmatch(old["request_id"])
             and re.fullmatch(r"[a-f0-9]{64}",old["request_sha256"])
             and old["detail"] in (integration.SOURCE_CORRECTION_DETAILS if g["action"] in integration.SOURCE_ACTIONS else integration.CORRECTION_HINTS)
             and ((old["detail"]=="historical_scope" and old["candidate_sha256"] is None)
                  or (old["detail"]!="historical_scope" and type(old["candidate_sha256"]) is str
                      and re.fullmatch(r"[a-f0-9]{64}",old["candidate_sha256"]))
                  or (g["action"] in integration.SOURCE_ACTIONS and old["detail"] not in ("historical_scope","edit_target")
                      and old["candidate_sha256"] is None)),
             "PROJECT_SCOPE_CORRECTION")
        suffix+=":scope-correction-v1:"+old["request_id"]
        if g["action"] in integration.SOURCE_ACTIONS:
            need(contract is None,"PROJECT_SCOPE_CORRECTION")
            goal=integration.source_retry_goal(g,old["detail"])
        elif contract is None:
            goal+=integration.correction_instruction(old["detail"])
        else:
            goal+="\nPrevious proposal rejected ("+old["detail"]+"). Return the entire corrected test file."
    if index==1 and "scope_resume" in state:
        old=state["scope_resume"]
        need(contract==1 and "scope_correction" in state
             and type(old) is dict and set(old)=={"request_id","request_sha256","detail"}
             and type(old["request_id"]) is str and profile.ID.fullmatch(old["request_id"])
             and type(old["request_sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",old["request_sha256"])
             and old["detail"] in integration.CORRECTION_HINTS,
             "PROJECT_TEST_CONTRACT")
        suffix+=":contract-resume-v1:"+old["request_id"]
        goal+="\nLast rejection: "+old["detail"]+". Use only the grammar above."
    if index==1 and "test_rejection" in state:
        old=state["test_rejection"]
        need(not integration.enabled(g) and g.get("provider") in ("gemini","codex")
             and type(old) is dict and set(old)=={"request_id","request_sha256","candidate_sha256","reason"}
             and profile.ID.fullmatch(old["request_id"])
             and all(re.fullmatch(r"[a-f0-9]{64}",old[k]) for k in ("request_sha256","candidate_sha256"))
             and old["reason"]=="PROJECT_EXISTING_TEST_CHANGED", "PROJECT_TEST_REJECTION")
        suffix+=":test-rejection-v1:"+old["request_id"]
        goal+=GENERIC_TEST_CORRECTION
    nonce=hashlib.sha256((PREFIX+g["nonce"]+suffix).encode()).hexdigest()[:32]
    return goal,state["base"],nonce


def checked_request(state):
    g=state["grant"]
    request=state["request"]
    if state["phase"] in ("compound_planning","compound_editing"):
        sources=request["context"]["sources"] if state["phase"]=="compound_editing" else None
        need(request==compound_request(state,sources),"PROJECT_REQUEST_CHANGED")
        return request
    if state["phase"]=="decomposing":
        need(checked_decomposition(g) and request["index"]==2,"PROJECT_PHASE")
        expected=decomposition_request(state,request["context"])
        need(request==expected,"PROJECT_REQUEST_CHANGED")
        return request
    index=0 if state["phase"]=="planning" else 1
    need(state["phase"] in ("planning","editing","repairing")
         and request["index"]==index, "PROJECT_PHASE")
    goal,base,nonce=turn_parameters(state,index)
    if len(state.get("catalog",[]))>1000 and g["project"]=="jo-system" and g["action"]==integration.DRAFT:
        scoped=scoped_project_catalog(state)
        if index==0:
            need(request["context"]==planning_catalog(state),"PROJECT_CATALOG_SCOPE")
        else:
            select_paths({"status":"ready","paths":state["paths"],"reason":""},scoped,g["project"])
            rules=profile.PROJECTS[g["project"]]["rules"]
            need(set(request["context"])==set(state["paths"])|({rules} if rules else set()),"PROJECT_CATALOG_SCOPE")
    if checked_context_replan(state) is not None:
        if index==0:
            need(request["context"]==planning_catalog(state),"PROJECT_CONTEXT_REPLAN_SCOPE")
        elif state["phase"]!="repairing":
            context_replan_paths(state,state["paths"])
            rules=profile.PROJECTS[g["project"]]["rules"]
            need(set(request["context"])==set(state["paths"])|({rules} if rules else set()),
                 "PROJECT_CONTEXT_REPLAN_SCOPE")
    provider=effective_provider(state)
    expected=profile.project_request(g["project"],goal,base,index,nonce,request["context"],
        provider="gemini" if provider=="work" else provider)
    need(request==expected,"PROJECT_REQUEST_CHANGED")
    return request


def turn_request(row, state):
    g=state["grant"]
    # Work must never be dispatched by the privileged native Gemini/Codex runner.
    need(g.get("provider")!="work","PROJECT_WORK_NATIVE_FORBIDDEN")
    request=checked_request(state)
    return request, runner.plan_binding(row["id"],g["approval"],request["request_id"],request["request_sha256"])


def prepare_turn(state, index, context):
    g=state["grant"]
    goal,base,nonce=turn_parameters(state,index)
    provider=effective_provider(state)
    return profile.project_request(g["project"],goal,base,index,nonce,context,
                                   provider="gemini" if provider=="work" else provider)


def response(result, binding, *, provider="gemini"):
    fields={"binding","stdout","returncode","output_sha256"}
    if provider in ("codex","copilot","mistral"):fields.add("provider")
    need(provider in profile.PROVIDERS and type(result) is dict and set(result)==fields
         and result.get("provider","gemini")==provider
         and result["binding"]==binding and type(result["returncode"]) is int and result["returncode"]==0, "PROJECT_MODEL_RESULT")
    raw=base64.b64decode(result["stdout"],validate=True)
    need(0<len(raw)<=65536 and hashlib.sha256(raw).hexdigest()==result["output_sha256"],"PROJECT_MODEL_RESULT")
    value=json.loads(raw,object_pairs_hook=batch.pilot._unique_pairs)
    if provider in ("codex","copilot","mistral"):return value
    need(type(value) is dict and value.get("status")=="SUCCESS" and not value.get("error")
         and "structured_output" not in value and isinstance(value.get("conversation_id"),str)
         and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",value["conversation_id"])
         and isinstance(value.get("response"),str), "PROJECT_MODEL_RESULT")
    return json.loads(value["response"],object_pairs_hook=batch.pilot._unique_pairs)


def structured(value, field):
    need(type(value) is dict and set(value)=={"status",field,"reason"}
         and type(value[field]) is list and type(value["reason"]) is str
         and len(value["reason"])<=1000, "PROJECT_MODEL_FORMAT")
    if value["status"]=="unsupported":
        need(not value[field] and bool(value["reason"].strip()),"PROJECT_MODEL_FORMAT")
        raise ValueError("PROJECT_GOAL_UNSUPPORTED")
    need(value["status"]=="ready" and not value["reason"] and bool(value[field]),"PROJECT_MODEL_FORMAT")
    return value[field]


def select_paths(value, catalog, project="jodata"):
    paths=structured(value,"paths")
    parents={p.rpartition("/")[0] for p in catalog if "/" in p}
    need(1<=len(paths)<=12 and all(profile.project_path(project,p)
         and (p in catalog or p.rpartition("/")[0] in parents) for p in paths)
         and len(paths)==len(set(paths)), "PROJECT_PATH_SCOPE")
    return sorted(paths)


def test_methods(source):
    tree=ast.parse(source)
    methods={(node.name, child.name):ast.dump(child,include_attributes=False)
             for node in tree.body if isinstance(node,ast.ClassDef)
             for child in node.body if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef))
             and child.name.startswith("test_")}
    methods.update({("",node.name):ast.dump(node,include_attributes=False)
                    for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))
                    and node.name.startswith("test_")})
    return methods


def apply_edits(project, value, context, *, baseline=None):
    edits=structured(value,"edits")
    need(1<=len(edits)<=32,"PROJECT_EDIT_COUNT")
    files=dict(context)
    changed=set()
    for e in edits:
        need(type(e) is dict and set(e)=={"path","old","new"}
             and all(type(e[k]) is str for k in e),"PROJECT_EDIT_FORMAT")
        p, old, new=e["path"],e["old"],e["new"]
        need(p in files and profile.project_path(project,p),"PROJECT_PATH_SCOPE")
        need(old!=new and "\x00" not in new,"PROJECT_EDIT_CONTEXT")
        if files[p] is None:
            need(old=="" and bool(new),"PROJECT_EDIT_CONTEXT")
            files[p]=new
        else:
            need(old and files[p].count(old)==1,"PROJECT_EDIT_CONTEXT")
            files[p]=files[p].replace(old,new,1)
        need(files[p].strip() and len(files[p].encode())<=512*1024,"PROJECT_EDIT_SIZE")
        changed.add(p)
    # For a repair compare the complete candidate with the original base.
    # New tests may be corrected but not removed; original tests stay exact.
    reference=context if baseline is None else baseline
    scope=changed if baseline is None else {p for p in files if profile.project_path(project,p) and files[p]!=reference.get(p)}
    tests_changed=False
    code_changed=False
    for p in changed:
        need(files[p]!=context[p],"PROJECT_EMPTY_EDIT")
    for p in scope:
        if p.endswith(".py"):
            try:
                ast.parse(files[p],filename=p)
                if p.startswith("tests/") or "/tests/" in p:
                    prior=test_methods(reference[p] or ""); after=test_methods(files[p])
                    need(all(after.get(k)==v for k,v in prior.items()),"PROJECT_EXISTING_TEST_CHANGED")
                    need(set(after)-set(prior),"PROJECT_NEW_TEST_REQUIRED")
                    if baseline is not None:
                        introduced=set(test_methods(context[p] or ""))-set(prior)
                        need(introduced<=set(after),"PROJECT_REPAIR_TEST_REMOVED")
                        no_skipped_new_tests(files[p],set(after)-set(prior))
                    tests_changed=True
                else:
                    code_changed=True
            except SyntaxError:
                raise ValueError("PROJECT_SYNTAX") from None
    if baseline is not None:
        for p in context:
            if (p.startswith("tests/") or "/tests/" in p) and p.endswith(".py") and context[p] is not None:
                prior=test_methods(reference[p] or "")
                old=test_methods(context[p])
                after=test_methods(files[p])
                need(set(old)-set(prior)<=set(after),"PROJECT_REPAIR_TEST_REMOVED")
    need(not code_changed or tests_changed,"PROJECT_NEW_TEST_REQUIRED")
    return {p:files[p] for p in sorted(changed)}


def no_skipped_new_tests(source, names):
    tree=ast.parse(source)
    nodes=[("",n) for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]
    nodes.extend((cls.name,n) for cls in tree.body if isinstance(cls,ast.ClassDef)
                 for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)))
    for cls,node in nodes:
        if (cls,node.name) not in names:continue
        for child in ast.walk(node):
            identifier=(child.attr if isinstance(child,ast.Attribute) else child.id if isinstance(child,ast.Name) else "")
            need(identifier not in {"skip","skipIf","skipUnless","skipTest","expectedFailure","SkipTest"},
                 "PROJECT_REPAIR_TEST_WEAKENED")
        need(not any(isinstance(n,ast.Pass) for n in node.body) or len(node.body)>1,
             "PROJECT_REPAIR_TEST_WEAKENED")


def runtime_test_increment(before,after):
    """Count ordinary newly introduced unittest methods, not arbitrary AST
    nodes or changed discovery behavior. Unknown/dynamic discovery stops."""
    delta=0
    for path in after:
        if not re.fullmatch(r"runtime/tests/test_[A-Za-z0-9_]+[.]py",path):continue
        if after[path]==before.get(path):continue
        original=before.get(path) or ""; updated=after[path]
        need(type(updated) is str,"PROJECT_TEST_COUNT_UNCERTAIN")
        prior=test_methods(original); present=test_methods(updated)
        need(all(present.get(k)==v for k,v in prior.items()),"PROJECT_TEST_COUNT_UNCERTAIN")
        added=set(present)-set(prior)
        old_tree=ast.parse(original); tree=ast.parse(updated)
        classes={n.name:n for n in tree.body if isinstance(n,ast.ClassDef)}
        old_classes={n.name:n for n in old_tree.body if isinstance(n,ast.ClassDef)}
        need(len(classes)==sum(isinstance(n,ast.ClassDef) for n in tree.body),"PROJECT_TEST_COUNT_UNCERTAIN")
        need(not any(isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name=="load_tests" for n in tree.body),
             "PROJECT_TEST_COUNT_UNCERTAIN")
        for cls,name in added:
            need(cls in classes and name!="test_actual_german_image_ocr","PROJECT_TEST_COUNT_UNCERTAIN")
            node=classes[cls]
            need(len(node.bases)==1 and ast.unparse(node.bases[0]) in ("unittest.TestCase","TestCase")
                 and not node.keywords and not node.decorator_list,"PROJECT_TEST_COUNT_UNCERTAIN")
            methods=[n.name for n in node.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]
            need(len(methods)==len(set(methods)) and not set(methods)&{"__init__","run","__getattribute__","__getattr__"},
                 "PROJECT_TEST_COUNT_UNCERTAIN")
            if cls in old_classes:
                need([ast.dump(n) for n in old_classes[cls].bases]==[ast.dump(n) for n in node.bases],
                     "PROJECT_TEST_COUNT_UNCERTAIN")
        no_skipped_new_tests(updated,added)
        delta+=len(added)
    need(delta>0,"PROJECT_TEST_COUNT_UNCERTAIN")
    return delta


def count_driver_update(original,current,delta):
    # The only CI-support change allowed automatically is the positive
    # discovered-test-count increment in the independently pinned driver.
    # No model chooses this path or edit. All other bytes remain identical.
    need(type(original) is str and original==current and type(delta) is int and delta>0,
         "PROJECT_TEST_COUNT_UNCERTAIN")
    pattern=r"if suite[.]countTestCases[(][)]!=([1-9][0-9]*):"
    matches=list(re.finditer(pattern,original))
    need(len(matches)==1,"PROJECT_TEST_COUNT_UNCERTAIN")
    m=matches[0]
    normal=original[:m.start(1)]+"587"+original[m.end(1):]
    need(runner.git_hash("blob",normal.encode())==COUNT_DRIVER_NORMALIZED,"PROJECT_TEST_COUNT_UNCERTAIN")
    return original[:m.start(1)]+str(int(m[1])+delta)+original[m.end(1):]


def failure_identifiers(raw):
    """Return only public test identifiers and fixed error categories.
    No arbitrary log text, assertion values, paths or credentials in prompts."""
    result=set()
    for line in raw.decode("utf-8",errors="replace").splitlines():
        # gh's log output: job TAB step TAB timestamp SPACE message.
        payload=line.rsplit("\t",1)[-1]
        if re.match(r"^\d{4}-\d{2}-\d{2}T",payload):
            payload=payload.partition(" ")[2]
        payload=payload.strip()
        if payload=="RuntimeError: "+COUNT_ERROR:
            result.add(COUNT_ERROR)
        match=re.fullmatch(r"(FAIL|ERROR): (test_[A-Za-z0-9_]{1,80}) \(([A-Za-z_][A-Za-z0-9_.]{1,180})\)",payload)
        if match and match[3].split(".")[-1]==match[2]:
            result.add(match[1]+":"+match[3])
        match=re.match(r"^FAILED ((?:[A-Za-z0-9_/-]+/)?test_[A-Za-z0-9_]+[.]py::[A-Za-z0-9_:]{1,160})(?:\s|$)",payload)
        if match and ".." not in match[1]:
            result.add("FAIL:"+match[1])
    return sorted(result)[:12]


def failed_log(transport,repository,run,attempt,job):
    # Same pinned authenticated GitHub CLI, read-only exact failed job.
    # Bound stream size and time; keep only the tail, never persist raw logs.
    import github_delivery
    github_delivery.GitHubCLI(transport.executable,expected_sha256=transport.expected_sha256)
    command=[transport.executable,"run","view",str(run),"--attempt",str(attempt),
             "--job",str(job),"--log-failed","--repo",repository]
    deadline=time.monotonic()+40; total=0; tail=bytearray()
    with subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout,selectors.EVENT_READ)
                while sel.get_map():
                    remaining=deadline-time.monotonic()
                    need(remaining>0,"PROJECT_CI_LOG_UNAVAILABLE")
                    for event,_ in sel.select(min(remaining,0.5)):
                        block=os.read(event.fileobj.fileno(),16384)
                        if not block:sel.unregister(event.fileobj);continue
                        total+=len(block)
                        need(total<=4*1024*1024,"PROJECT_CI_LOG_UNAVAILABLE")
                        tail.extend(block)
                        if len(tail)>128*1024:del tail[:-128*1024]
            need(proc.wait(timeout=3)==0,"PROJECT_CI_LOG_UNAVAILABLE")
            return failure_identifiers(bytes(tail))
        finally:
            if proc.poll() is None:proc.kill();proc.wait(timeout=3)


class GitHub:
    def __init__(self, project, transport=None):
        if transport is None:
            import runner_owner
            transport=runner_owner.gh_transport()
        self.project=project
        self.policy=profile.PROJECTS[project]
        self.repo=SimpleNamespace(repository=self.policy["repository"])
        self.transport=transport

    def api(self,path,payload=None,*,absent=False,method=None):
        if method is None:return self.transport._api(self.repo,path,payload,absent=absent)
        return self.transport._api(self.repo,path,payload,absent=absent,method=method)

    def verify(self, expected_base=None):
        p=self.policy
        info=self.api("")
        need(info.get("id")==p["repository_id"] and info.get("full_name")==p["repository"]
             and info.get("private") is False and info.get("archived") is False
             and info.get("default_branch")==p["branch"]
             and info.get("permissions",{}).get("push") is True,"PROJECT_REPOSITORY_NOT_PUBLIC")
        head=self.api("git/ref/heads/"+p["branch"])["object"]["sha"]
        need(type(head) is str and profile.PROJECT_SHA.fullmatch(head)
             and (expected_base is None or head==expected_base),"PROJECT_BASE_CHANGED")
        workflows=self.api("actions/workflows?per_page=100")
        active=[w for w in workflows["workflows"] if w.get("state")=="active"]
        conditional=p.get("conditional_workflows",())
        expected={(p["workflow_id"],p["workflow"])}|{(i,path) for i,path,_ in conditional}
        need(workflows["total_count"]==len(workflows["workflows"])
             and len(active)==len(expected)
             and {(w["id"],w["path"]) for w in active}==expected,"PROJECT_CI_CHANGED")
        # No discovery of new executable CI policy from repository content.
        # Only exact independently reviewed workflow blobs are accepted.
        pins=[(p["workflow"],{p["workflow_blob"],*p.get("workflow_alternatives",())})]
        pins.extend((path,{blob}) for _,path,blob in conditional)
        for path,allowed in pins:
            wf=self.api("contents/"+path+"?ref="+head)
            need(wf.get("sha") in allowed,"PROJECT_CI_CHANGED")
            content=base64.b64decode(wf["content"].replace("\n",""),validate=True)
            need(runner.git_hash("blob",content)==wf["sha"],"PROJECT_CI_CHANGED")
        return head

    def tree(self,head):
        commit=self.api("git/commits/"+head)
        need(commit.get("sha")==head and profile.PROJECT_SHA.fullmatch(commit["tree"]["sha"]),"PROJECT_TREE")
        root=commit["tree"]["sha"]
        v=self.api("git/trees/"+root+"?recursive=1")
        need(v.get("truncated") is False and v["sha"]==root
             and type(v["tree"]) is list and len(v["tree"])<=2500,"PROJECT_TREE")
        entries=[]
        for x in v["tree"]:
            if x["type"]=="tree":
                continue
            need(x["type"]=="blob" and x["mode"] in ("100644","100755")
                 and runner.valid_source_path(x["path"]) and profile.PROJECT_SHA.fullmatch(x["sha"]),
                 "PROJECT_TREE")
            entries.append({"path":x["path"],"mode":x["mode"],"blob":x["sha"]})
        need(runner.source_tree(entries)==v["sha"],"PROJECT_TREE")
        return v["sha"],entries

    def source(self,entries,paths):
        lookup={x["path"]:x["blob"] for x in entries}
        files={}
        rules=self.policy["rules"]
        for path in ([rules] if rules else [])+paths:
            if path not in lookup:
                need(path!=rules and profile.project_path(self.project,path),"PROJECT_SOURCE_MISSING")
                files[path]=None
                continue
            b=self.api("git/blobs/"+lookup[path])
            need(b.get("encoding")=="base64" and b.get("sha")==lookup[path],"PROJECT_SOURCE_CHANGED")
            data=base64.b64decode(b["content"].replace("\n",""),validate=True)
            need(len(data)<=512*1024 and runner.git_hash("blob",data)==lookup[path],"PROJECT_SOURCE_CHANGED")
            files[path]=data.decode("utf-8")
        return files

    def count_driver(self,entries):
        need(self.project=="jodata","PROJECT_TEST_COUNT_UNCERTAIN")
        lookup={x["path"]:x["blob"] for x in entries}
        need(COUNT_DRIVER in lookup,"PROJECT_TEST_COUNT_UNCERTAIN")
        sha=lookup[COUNT_DRIVER]
        b=self.api("git/blobs/"+sha)
        need(b.get("encoding")=="base64" and b.get("sha")==sha,"PROJECT_SOURCE_CHANGED")
        raw=base64.b64decode(b["content"].replace("\n",""),validate=True)
        need(len(raw)<=32*1024 and runner.git_hash("blob",raw)==sha,"PROJECT_SOURCE_CHANGED")
        return raw.decode("utf-8")

    def diagnostics(self,state,proof):
        need(self.ci(state)==proof and proof["passed"] is False,"PROJECT_REPAIR_EVIDENCE")
        result=set()
        for job in proof.get("failed_jobs",[]):
            identifiers=failed_log(self.transport,self.policy["repository"],proof["run"],proof["attempt"],job["id"])
            if not identifiers:return []
            if COUNT_ERROR in identifiers and (self.project!="jodata" or job["name"]!="portable-application"):
                return []
            result.update(identifiers)
        need(self.ci(state)==proof,"PROJECT_REPAIR_EVIDENCE")
        return sorted(result)[:12]

    def publish(self,state,files,on_checkpoint):
        g=state["grant"]; base=state["base"]
        branch="jotasks/development-"+g["nonce"]
        self.verify(base)
        if integration.enabled(g):
            integration.protected(self,base)
            integration.check_edits(self,state,files)
        previous=state.get("delivery")
        if previous is not None:
            need(state["phase"]=="publishing" and state.get("proof",{}).get("passed") is False
                 and state.get("repair_history") and state["repair_history"][-1]["head"]==previous["head"],
                 "PROJECT_REPAIR_EVIDENCE")
            self.verify_delivery(state)
        parent=previous["head"] if previous is not None else base
        root,entries=self.tree(parent)
        need(root==(previous["tree"] if previous is not None else state["tree"]),"PROJECT_TREE_CHANGED")
        # No model can edit the pinned CI driver. Recalculate and independently
        # validate the only permitted deterministic count-only repair here.
        for path in files:
            if profile.project_path(self.project,path):continue
            need(path==COUNT_DRIVER and set(files)=={COUNT_DRIVER} and previous is not None and
                 state["repair_history"][-1]["diagnostics"]==[COUNT_ERROR],"PROJECT_PATH_SCOPE")
            base_root,base_entries=self.tree(base)
            need(base_root==state["tree"],"PROJECT_TREE_CHANGED")
            original=self.source(base_entries,state["paths"])
            candidate=self.source(entries,state["paths"])
            delta=runtime_test_increment(original,candidate)
            need(files[path]==count_driver_update(self.count_driver(base_entries),self.count_driver(entries),delta),
                 "PROJECT_TEST_COUNT_UNCERTAIN")
        expected=[]
        updates=[]
        for x in entries:
            if x["path"] in files:
                raw=files[x["path"]].encode()
                blob=runner.git_hash("blob",raw)
                need(self.api("git/blobs",{"encoding":"base64","content":base64.b64encode(raw).decode()})["sha"]==blob,
                     "PROJECT_BLOB_CHANGED")
                updates.append({"path":x["path"],"mode":x["mode"],"type":"blob","sha":blob})
                x=x|{"blob":blob}
            expected.append(x)
        existing={x["path"] for x in entries}
        parents={x["path"].rpartition("/")[0] for x in entries if "/" in x["path"]}
        for path in sorted(set(files)-existing):
            need(profile.project_path(self.project,path) and path.rpartition("/")[0] in parents,"PROJECT_PATH_SCOPE")
            blob=runner.git_hash("blob",files[path].encode())
            need(self.api("git/blobs",{"encoding":"base64","content":base64.b64encode(files[path].encode()).decode()})["sha"]==blob,"PROJECT_BLOB_CHANGED")
            updates.append({"path":path,"mode":"100644","type":"blob","sha":blob})
            expected.append({"path":path,"mode":"100644","blob":blob})
        need(len(updates)==len(files),"PROJECT_PATH_SCOPE")
        expected_tree=runner.source_tree(expected)
        need(self.api("git/trees",{"base_tree":root,"tree":updates})["sha"]==expected_tree,"PROJECT_TREE_CHANGED")
        c=self.api("git/commits",{"message":"JoTasks: geprüfter Entwicklungsvorschlag\n\nJoTasks-Request: "+g["nonce"],
                                  "tree":expected_tree,"parents":[parent]})
        head=c["sha"]
        need(profile.PROJECT_SHA.fullmatch(head) and c["tree"]["sha"]==expected_tree
             and [p["sha"] for p in c["parents"]]==[parent],"PROJECT_COMMIT_CHANGED")
        self.verify(base)
        if previous is not None:
            # One existing draft and a strict fast-forward, never a new PR,
            # force-push, or overwrite of a concurrently advanced branch.
            self.verify_delivery(state)
            need(self.ci(state)==state["proof"],"PROJECT_REPAIR_EVIDENCE")
            ref=self.api("git/ref/heads/"+branch)
            need(ref["object"]["sha"]==parent,"PROJECT_DELIVERY_CHANGED")
            delivery={"branch":branch,"head":head,"tree":expected_tree,"parent":parent,"pr":previous["pr"]}
            on_checkpoint(delivery|{"step":"revision_intent"})
            ref=self.api("git/refs/heads/"+branch,{"sha":head,"force":False},method="PATCH")
            need(ref["object"]["sha"]==head,"PROJECT_DELIVERY_UNCERTAIN")
            delivery|={"step":"ci"}
            self.verify_delivery(state|{"delivery":delivery})
            on_checkpoint(delivery)
            return delivery
        need(self.api("git/ref/heads/"+branch,absent=True) is None,"PROJECT_BRANCH_EXISTS")
        delivery={"branch":branch,"head":head,"tree":expected_tree}
        on_checkpoint(delivery|{"step":"branch_intent"})
        ref=self.api("git/refs",{"ref":"refs/heads/"+branch,"sha":head})
        need(ref["object"]["sha"]==head,"PROJECT_DELIVERY_UNCERTAIN")
        on_checkpoint(delivery|{"step":"pr_intent"})
        auto=integration.enabled(g)
        code=g["action"] in integration.SOURCE_ACTIONS
        body=("Begrenzte Offline-Zahlenkorrektur und neue Regressionstests; geschützte Übernahme nach exakter CI freigegeben. Keine Installation." if code else
              "Nur neue Testdatei im freigegebenen Offline-Umfang; geschützte Übernahme nach exakter CI freigegeben. Keine Installation."
              if auto else "Automatisch vorbereitete Codeänderung. Keine Übernahme oder Installation.")
        pull=self.api("pulls",{"title":"JoTasks: Offline-Zahlenkorrektur" if code else "JoTasks: geprüfte Testergänzung" if auto else "JoTasks: automatischer Entwicklungsvorschlag",
            "body":body+"\n\nJoTasks-Request: "+g["nonce"],
            "head":branch,"base":self.policy["branch"],"draft":not auto})
        pr=pull["number"]
        need(type(pr) is int and pr>0,"PROJECT_DELIVERY_UNCERTAIN")
        delivery|={"pr":pr,"step":"ci"}
        on_checkpoint(delivery)
        self.verify_delivery(state|{"delivery":delivery})
        return delivery

    def verify_delivery(self,state):
        if state["grant"]["action"]==integration.REVIEW_ACTION:
            return integration.verify_review_delivery(self,state)
        d=state["delivery"]; base=state["base"]
        need(d["branch"]=="jotasks/development-"+state["grant"]["nonce"],"PROJECT_DELIVERY_CHANGED")
        parent=d.get("parent",base)
        if parent!=base:
            need(any(r["head"]==parent for r in state.get("repair_history",[])),"PROJECT_REPAIR_EVIDENCE")
        self.verify(base)
        p=self.api("pulls/"+str(d["pr"]))
        repo=self.policy["repository"]
        need(p["number"]==d["pr"] and p["state"]=="open"
             and p["draft"] is (not integration.enabled(state["grant"]))
             and p["head"]["sha"]==d["head"] and p["head"]["ref"]==d["branch"]
             and p["head"]["repo"]["full_name"]==repo and p["base"]["repo"]["full_name"]==repo
             and p["base"]["sha"]==base and p["base"]["ref"]==self.policy["branch"],"PROJECT_DELIVERY_CHANGED")
        c=self.api("git/commits/"+d["head"])
        need(c["sha"]==d["head"] and c["tree"]["sha"]==d["tree"]
             and [p["sha"] for p in c["parents"]]==[parent],"PROJECT_COMMIT_CHANGED")

    def ci(self,state):
        self.verify_delivery(state)
        d=state["delivery"]; p=self.policy
        endpoint="actions/workflows/"+str(p["workflow_id"])+"/runs?event=pull_request&head_sha="+d["head"]+"&per_page=100"
        def newest():
            result=self.api(endpoint)
            runs=result["workflow_runs"]
            need(result["total_count"]==len(runs) and len(runs)<=100,"PROJECT_CI_UNCERTAIN")
            matched=[];seen=set()
            for r in runs:
                need(r["event"]=="pull_request" and r["workflow_id"]==p["workflow_id"]
                     and r["head_sha"]==d["head"] and type(r["id"]) is int
                     and r["id"]>0 and r["id"] not in seen and type(r["run_attempt"]) is int
                     and r["run_attempt"]>0,"PROJECT_CI_UNCERTAIN")
                seen.add(r["id"])
                if state["grant"]["action"]==integration.REVIEW_ACTION:
                    need(r.get("repository",{}).get("id")==p["repository_id"]
                         and r.get("head_repository",{}).get("id")==p["repository_id"],"PROJECT_CI_UNCERTAIN")
                associations=r["pull_requests"]
                need(type(associations) is list and bool(associations)
                     and all(type(a["number"]) is int and profile.PROJECT_SHA.fullmatch(a["head"]["sha"])
                             for a in associations),"PROJECT_CI_UNCERTAIN")
                if any(a["number"]==d["pr"] and a["head"]["sha"]==d["head"] for a in associations):
                    matched.append(r)
            return max(matched,key=lambda r:r["id"]) if matched else None
        r=newest()
        if r is None or r["status"]!="completed":
            return None
        jobs=self.api("actions/runs/"+str(r["id"])+"/attempts/"+str(r["run_attempt"])+"/jobs?per_page=100")
        rows=jobs["jobs"]
        need(jobs["total_count"]==len(rows) and len(rows)==len(p["ci_jobs"])
             and {j["name"] for j in rows}==set(p["ci_jobs"]),"PROJECT_CI_UNCERTAIN")
        # Successful job records need the same exact association evidence
        # as failed job diagnostics. A matching name alone is not evidence.
        need(all(type(j.get("id")) is int and j["id"]>0
                 and j.get("run_id")==r["id"] and j.get("run_attempt")==r["run_attempt"]
                 and j.get("head_sha")==d["head"] for j in rows)
             and len({j["id"] for j in rows})==len(rows),"PROJECT_CI_UNCERTAIN")
        latest=newest()
        need(latest is not None and all(latest[k]==r[k] for k in ("id","run_attempt","status","conclusion")),
             "PROJECT_CI_CHANGED")
        self.verify_delivery(state)
        passed=r["conclusion"]=="success" and all(j["status"]=="completed" and j["conclusion"]=="success" for j in rows)
        failed_jobs=[]
        if r["conclusion"]=="failure" and all(j["status"]=="completed" and j["conclusion"] in ("success","failure") for j in rows):
            for j in rows:
                if j["conclusion"]=="failure":
                    need(type(j.get("id")) is int and j["id"]>0 and j.get("run_id")==r["id"]
                         and j.get("run_attempt")==r["run_attempt"] and j.get("head_sha")==d["head"],
                         "PROJECT_CI_UNCERTAIN")
                    failed_jobs.append({"id":j["id"],"name":j["name"]})
        need(len({j["id"] for j in failed_jobs})==len(failed_jobs),"PROJECT_CI_UNCERTAIN")
        return {"run":r["id"],"attempt":r["run_attempt"],"passed":passed,
                "failed_jobs":sorted(failed_jobs,key=lambda j:j["name"])}


READ_RETRY_WINDOW = 900


def validate_planning_switch(record,goal,project,base):
    need(type(record) is dict and set(record)=={"mode","original_goal","from","to","reason",
                                                "request_id","request_sha256","base"}
         and record["from"] in ("gemini","codex") and record["to"] in ("gemini","codex")
         and record["from"]!=record["to"]
         and type(record["original_goal"]) is str and project_for(record["original_goal"])==project
         and record["base"]==base and type(base) is str and profile.PROJECT_SHA.fullmatch(base)
         and type(record["request_id"]) is str and profile.ID.fullmatch(record["request_id"])
         and type(record["request_sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",record["request_sha256"]),
         "PROJECT_DECOMPOSITION_SWITCH")
    if record["mode"]=="automatic":
        need(record["reason"] in profile.DECOMPOSITION_EXIT_ERRORS
             and requested_provider(goal) is None and goal==record["original_goal"],
             "PROJECT_DECOMPOSITION_SWITCH")
    else:
        need(record["mode"]=="attended" and record["reason"]=="NATIVE_MODEL_EXIT_NONZERO"
             and requested_provider(record["original_goal"])==record["from"]
             and goal==record["to"].capitalize()+": "+re.sub(r"^(gemini|codex)\s*:\s*","",record["original_goal"],count=1,flags=re.I),
             "PROJECT_DECOMPOSITION_SWITCH")


def decomposition_request(state,context):
    g=state["grant"]
    need(checked_decomposition(g),"PROJECT_DECOMPOSITION_GRANT")
    switch=state.get("planning_switch")
    nonce=hashlib.sha256((PREFIX+g["nonce"]+":decomposition-v1").encode("ascii")).hexdigest()[:32]
    provider=g["provider"]
    if switch is not None:
        validate_planning_switch(switch,g["goal"],g["project"],state["base"])
        need(switch["request_id"]==nonce and
             provider==switch["from" if switch["mode"]=="automatic" else "to"],
             "PROJECT_DECOMPOSITION_SWITCH")
        old=profile.project_request(g["project"],switch["original_goal"],state["base"],2,
                                     nonce,context,provider=switch["from"])
        need(old["request_sha256"]==switch["request_sha256"],"PROJECT_DECOMPOSITION_SWITCH")
        provider=switch["to"]
        nonce=hashlib.sha256((PREFIX+g["nonce"]+":decomposition-switch-v1:"+switch["request_id"]+":"+provider).encode("ascii")).hexdigest()[:32]
    return profile.project_request(g["project"],g["goal"],state["base"],2,nonce,context,provider=provider)


def planning_switch_record(g,request,reason,provider,mode):
    return {"mode":mode,"original_goal":g["goal"],"from":request.get("provider","gemini"),
            "to":provider,"reason":reason,"request_id":request["request_id"],
            "request_sha256":request["request_sha256"],"base":request["base"]}


def resume_failed_decomposition(db,cfg,job_id,*,provider,key,at,github=None):
    """Explicit local operator selection; only an old read-only planning exit.
    The existing root runner must still establish idle/cleanup before dispatch.
    Never revive an interrupted, unbound, edited or delivered task.
    """
    need(type(job_id) is int and job_id>0 and provider in ("gemini","codex"),
         "PROJECT_DECOMPOSITION_RECOVERY")
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(row is not None and row["status"]=="failed" and row["attempts"]==1
             and row["last_outcome"]=="NATIVE_MODEL_EXIT_NONZERO" and row["repeat_seconds"]==0,
             "PROJECT_DECOMPOSITION_RECOVERY")
        state=load(row,key)
    g=state["grant"]
    need(checked_decomposition(g) and state["phase"]=="failed"
         and state.get("reason")=="NATIVE_MODEL_EXIT_NONZERO"
         and set(state)=={"base","tree","grant","mac","phase","reason","request"}
         and requested_provider(g["goal"])==g["provider"] and provider!=g["provider"]
         and provider_ready(cfg,provider),"PROJECT_DECOMPOSITION_RECOVERY")
    old=checked_request(state|{"phase":"decomposing"})
    remote=GitHub(g["project"]) if github is None else github
    integration.protected(remote,state["base"])
    tree,entries=remote.tree(state["base"])
    catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
    sources=remote.source(entries,[x for x in profile.DECOMPOSITION_SOURCES[g["project"]] if x!=remote.policy["rules"]])
    need(tree==state["tree"] and old["context"]=={"catalog":catalog,"sources":sources},
         "PROJECT_REQUEST_CHANGED")
    need(remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
         "PROJECT_DECOMPOSITION_RECOVERY")
    switch=planning_switch_record(g,old,state["reason"],provider,"attended")
    goal=provider.capitalize()+": "+re.sub(r"^(gemini|codex)\s*:\s*","",g["goal"],count=1,flags=re.I)
    replacement=g|{"goal":goal,"provider":provider,"routing":{"version":3,"preferred":provider,"reason":"manual"}}
    fresh={"grant":replacement,"base":state["base"],"tree":state["tree"],
           "planning_switch":switch,"phase":"decompose_catalog"}
    request=decomposition_request(fresh,old["context"])
    need(request["request_id"]!=old["request_id"],"PROJECT_DECOMPOSITION_RECOVERY")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",ACTIVE_KINDS).fetchone(),
             "NATIVE_PLAN_BUSY")
        change(c,row,fresh,"queued",at,"project_decomposition_provider_switched",key)
    return request["request_id"]


def planned_task(grant):
    o=grant.get("order") or {}
    return o["plan"]["tasks"][o["index"]] if o.get("version")==2 else None


def accept_decomposition(db,cfg,row,state,key,at,clock,remote):
    """Commit a validated plan to the same parent; no new model turn here."""
    g=state["grant"];plan=state["decomposition_plan"]
    goals=decomposition_goals(g["goal"],g["project"],plan["tasks"])
    need(plan["base"]==state["base"] and remote.verify(plan["base"])==plan["base"],
         "PROJECT_BASE_CHANGED")
    integration.protected(remote,plan["base"])
    goal=goals[0]
    try:
        provider,routing=choose_provider(cfg,goal)
    except ValueError as exc:
        if str(exc) not in ("PROJECT_WORK_DISABLED","PROJECT_SELECTED_PROVIDER_UNAVAILABLE","PROJECT_PROVIDERS_UNAVAILABLE"):raise
        with db() as c:change(c,row,state,"queued",at,"project_decomposition_provider_wait",key,due=clock()+60)
        return
    replacement={k:v for k,v in g.items() if k!="decompose"}
    replacement.update(goal=goal,provider=provider,routing=routing,
        order={"version":2,"nonce":g["nonce"],"goal":g["goal"],"index":0,"previous":[],"plan":plan})
    checked_order(replacement)
    with db() as c:change(c,row,{"grant":replacement,"phase":"catalog"},"queued",at,
                         "project_decomposition_ready",key)


def retry_read_only(row, key, error, at):
    """Retry a transient read, never an uncertain model or GitHub write.

    Use the original signed queued row, not partially reconstructed state.
    The existing absolute Work expiry and CI observation window still apply.
    """
    if key is None or row["status"]!="queued":
        return None
    if not ((type(error) is RuntimeError and str(error)=="GITHUB_REQUEST_FAILED")
            or isinstance(error,subprocess.TimeoutExpired)):
        return None
    original=load(row,key)
    phase=original["phase"]
    if phase not in ("catalog","decompose_catalog","decompose_ready","edit_ready","repair_ready","work_wait","await_ci","review_catalog","review_ci","review_ready_observe",
                      "merge_ready","merge_observe","await_main_ci","rollback_ready","order_wait",
                     "compound_plan_ready","compound_part_ready"):
        return None
    first=original.get("read_retry_since",at)
    if type(first) not in (int,float) or not 0<=first<=at:
        return None
    deadline=first+READ_RETRY_WINDOW
    if phase=="work_wait":deadline=min(deadline,original["work_transport"]["expires_at"])
    if phase in ("await_ci","review_ci"):deadline=min(deadline,original["ci_started"]+1800)
    if phase=="review_ready_observe":deadline=min(deadline,original["ready_intent"]["at"]+600)
    if phase=="merge_ready":deadline=min(deadline,original["merge_ready_since"]+900)
    if phase=="merge_observe":deadline=min(deadline,original["merge_intent"]["at"]+600)
    if phase in ("await_main_ci","rollback_ready"):deadline=min(deadline,original["main_ci_started"]+1800)
    if at+30>=deadline:return None
    return original|{"read_retry_since":first}


def recover(conn,at):
    # A persisted merge intent is safe to re-observe after interruption:
    # merge_observe never issues a merge. The signed journal is validated by
    # load() on the next tick before any remote observation or state advance.
    for job_id,raw in conn.execute("SELECT id,result FROM jobs WHERE kind=? AND status='running'",(KIND,)).fetchall():
        try:
            s=json.loads(raw)
            observe=(integration.enabled(s["grant"]) and (
                (s.get("phase")=="merge_observe" and type(s.get("merge_intent")) is dict)
                or (s.get("phase")=="review_ready_observe" and s["grant"]["action"]==integration.REVIEW_ACTION and type(s.get("ready_intent")) is dict)
                or (s.get("phase")=="await_main_ci" and type(s.get("main_retry")) is dict)
                or (s.get("phase")=="await_ci" and s["grant"]["action"] in integration.SOURCE_ACTIONS
                    and type(s.get("pre_retry")) is dict)))
        except (ValueError,TypeError,KeyError,AttributeError):observe=False
        if observe:
            outcome=("project_review_ready_observe" if s.get("phase")=="review_ready_observe" else
                     "project_pr_ci_retry_wait" if s.get("phase")=="await_ci" else
                     "project_main_ci_retry_wait" if s.get("main_retry") else "project_merge_observe")
            conn.execute("UPDATE jobs SET status='queued',due=0,last_outcome=? WHERE id=? AND status='running' AND result=?",(outcome,job_id,raw))
    conn.execute("UPDATE jobs SET status='failed',finished=?,last_outcome='PROJECT_INTERRUPTED' WHERE kind=? AND status='running'",(at,KIND))


def resume_missing_integration_context(db,cfg,job_id,*,key,at,github=None):
    """Explicit local-owner repair of a known terminal, pre-publication error.

    Preserve the original authenticated grant. Never reissue its consumed
    request ID, revive another failed job or resume an uncertain write.
    This is not called by startup/recover or a model response.
    """
    need(type(job_id) is int and job_id>0,"PROJECT_INTEGRATION_CONTEXT")
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(row is not None and row["status"]=="failed"
             and row["last_outcome"]=="PROJECT_GOAL_UNSUPPORTED",
             "PROJECT_CONTEXT_RECOVERY_NOT_ELIGIBLE")
        state=load(row,key)
    g=state["grant"]
    need(g["action"]==integration.ACTION and g.get("provider") in ("gemini","codex")
         and state["phase"]=="failed" and state.get("reason")=="PROJECT_GOAL_UNSUPPORTED"
         and set(state)=={"base","catalog","grant","mac","paths","phase","reason","request","tree"},
         "PROJECT_CONTEXT_RECOVERY_NOT_ELIGIBLE")
    old=checked_request(state|{"phase":"editing"})
    need(old["index"]==1 and type(old["context"]) is dict
         and set(old["context"])==set(state["paths"])
         and integration.REFERENCE not in old["context"],
         "PROJECT_CONTEXT_RECOVERY_NOT_ELIGIBLE")
    remote=GitHub(g["project"]) if github is None else github
    integration.protected(remote,state["base"])
    root,entries=remote.tree(state["base"])
    catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
    need(root==state["tree"] and catalog==state["catalog"]
         and remote.source(entries,state["paths"])==old["context"],
         "PROJECT_REQUEST_CHANGED")
    paths=integration.complete_paths(state["paths"],catalog)
    integration.require_context(remote.source(entries,paths))
    need(remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
         "PROJECT_CONTEXT_RECOVERY_NOT_ELIGIBLE")
    replacement=state|{"paths":paths,"phase":"edit_ready",
        "context_recovery":{"request_id":old["request_id"],
                            "request_sha256":old["request_sha256"],
                            "reason":"PROJECT_GOAL_UNSUPPORTED"}}
    replacement.pop("request");replacement.pop("reason")
    # Verify a genuinely new binding before making the job eligible.
    fresh=prepare_turn(replacement|{"phase":"editing"},1,remote.source(entries,paths))
    need(fresh["request_id"]!=old["request_id"],"PROJECT_CONTEXT_RECOVERY_NOT_ELIGIBLE")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",
                           ACTIVE_KINDS).fetchone(),"NATIVE_PLAN_BUSY")
        change(c,row,replacement,"queued",at,"project_context_recovered",key)
    return fresh["request_id"]


def scope_correction_state(state,request,detail,candidate_sha256):
    """One fresh, bounded model turn after a confirmed pre-publication rejection."""
    g=state["grant"]
    need((g["action"] in (integration.DIAG_ACTION,integration.DATA_ACTION) or g["action"] in integration.SOURCE_ACTIONS)
         and g.get("provider") in ("gemini","codex") and state["phase"]=="editing"
         and set(state)-{"native_switch"} in ({"base","catalog","grant","mac","paths","phase","request","tree"},
                            {"base","catalog","grant","mac","paths","phase","request","tree","test_contract"})
         and request==checked_request(state) and request["index"]==1,
         "PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
    integration.require_context(request["context"],g["action"])
    selected={p for p,v in request["context"].items() if v is None}
    need(len(selected)==1 and selected<=set(state["paths"])
         and all(integration.test_path(p) for p in selected),"PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
    replacement=state|{"phase":"edit_ready","scope_correction":{
        "request_id":request["request_id"],"request_sha256":request["request_sha256"],
        "detail":detail,"candidate_sha256":candidate_sha256}}
    replacement.pop("request")
    fresh=prepare_turn(replacement|{"phase":"editing"},1,request["context"])
    need(fresh["request_id"]!=request["request_id"],"PROJECT_SCOPE_CORRECTION")
    return replacement,fresh["request_id"]


def source_retry_candidate(state,request,detail,answer):
    g=state["grant"]
    if (g["action"] not in integration.SOURCE_ACTIONS or detail not in integration.SOURCE_CORRECTION_DETAILS
            or state["phase"]!="editing" or set(state)-{"native_switch"}!={"base","catalog","grant","mac","paths","phase","request","tree"}):
        return None
    digest=hashlib.sha256(batch.wire(answer)).hexdigest()
    replacement,_=scope_correction_state(state,request,detail,digest)
    return replacement


def resume_rejected_integration_scope(db,cfg,job_id,*,key,at,github=None):
    """Owner-selected recovery of a historical, confirmed terminal scope error.

    No raw rejected answer was retained by old versions. Keep that uncertainty
    explicit, preserve the grant and start one newly bound corrected edit.
    Never revive interrupted writes, delivered PRs, or a previous correction.
    """
    need(type(job_id) is int and job_id>0,"PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(row is not None and row["status"]=="failed"
             and row["last_outcome"]=="PROJECT_INTEGRATION_SCOPE",
             "PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
        state=load(row,key)
    need(state["phase"]=="failed" and state.get("reason")=="PROJECT_INTEGRATION_SCOPE"
         and set(state)=={"base","catalog","grant","mac","paths","phase","reason","request","tree"},
         "PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
    restored=state|{"phase":"editing"};restored.pop("reason")
    old=checked_request(restored)
    replacement,fresh=scope_correction_state(restored,old,"historical_scope",None)
    g=state["grant"]
    remote=GitHub(g["project"]) if github is None else github
    integration.protected(remote,state["base"])
    root,entries=remote.tree(state["base"])
    catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
    need(root==state["tree"] and catalog==state["catalog"]
         and integration.complete_paths(state["paths"],catalog,g["action"])==state["paths"]
         and remote.source(entries,state["paths"])==old["context"],
         "PROJECT_REQUEST_CHANGED")
    need(remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
         "PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",
                           ACTIVE_KINDS).fetchone(),"NATIVE_PLAN_BUSY")
        change(c,row,replacement,"queued",at,"project_scope_correction_ready",key)
    return fresh


def resume_rejected_source_test(db,cfg,job_id,*,key,at,github=None):
    """Explicit owner recovery of one terminal source-test grammar rejection.

    No rejected candidate bytes were retained. Only the authenticated diagnostic,
    exact original request and unchanged branch/base/tree can authorize this retry.
    No new source or merge permission; no automatic recovery on startup.
    """
    need(type(job_id) is int and job_id>0,"PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(row is not None and row["status"]=="failed" and row["attempts"]==1
             and row["repeat_seconds"]==0 and row["last_outcome"]=="PROJECT_INTEGRATION_SCOPE",
             "PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
        state=load(row,key)
        check_order_history(c,state,key)
    g=state["grant"]
    need(g["action"] in integration.SOURCE_ACTIONS and state["phase"]=="failed"
         and state.get("reason")=="PROJECT_INTEGRATION_SCOPE"
         and set(state)-{"native_switch"}=={"base","catalog","grant","mac","paths","phase","reason","request","scope_diagnostic","tree"}
         and state["scope_diagnostic"] in integration.CORRECTION_HINTS
         and state["scope_diagnostic"] not in ("historical_scope","edit_target"),"PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
    restored=state|{"phase":"editing"};restored.pop("reason");restored.pop("scope_diagnostic")
    old=checked_request(restored)
    replacement,fresh=scope_correction_state(restored,old,state["scope_diagnostic"],None)
    remote=GitHub(g["project"]) if github is None else github
    integration.protected(remote,state["base"])
    tree,entries=remote.tree(state["base"])
    catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
    need(tree==state["tree"] and catalog==state["catalog"]
         and integration.complete_paths(state["paths"],catalog,g["action"])==state["paths"]
         and remote.source(entries,state["paths"])==old["context"],"PROJECT_REQUEST_CHANGED")
    need(remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
         "PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        check_order_history(c,state,key)
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",ACTIVE_KINDS).fetchone(),"NATIVE_PLAN_BUSY")
        change(c,row,replacement,"queued",at,"project_scope_correction_ready",key)
    return fresh


def resume_planned_test_contract(db,cfg,job_id,*,key,at,github=None):
    """One attended retry of a known pre-publication rejection using the
    improved prompt. Preserve the signed order, task and both prior request
    identities. No new planning or change to the test validator.
    """
    need(type(job_id) is int and job_id>0,"PROJECT_TEST_CONTRACT")
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(row is not None and row["status"]=="failed" and row["attempts"]==1
             and row["repeat_seconds"]==0 and row["last_outcome"]=="PROJECT_INTEGRATION_SCOPE",
             "PROJECT_TEST_CONTRACT")
        state=load(row,key)
        check_order_history(c,state,key)
    g=state["grant"]
    need(planned_task(g) is not None and g["provider"] in ("gemini","codex")
         and state["phase"]=="failed" and state.get("reason")=="PROJECT_INTEGRATION_SCOPE"
         and set(state)=={"base","catalog","grant","mac","paths","phase","reason","request",
                          "scope_correction","scope_diagnostic","tree"}
         and state["scope_diagnostic"] in integration.CORRECTION_HINTS,
         "PROJECT_TEST_CONTRACT")
    restored=state|{"phase":"editing"}
    old=checked_request(restored)
    remote=GitHub(g["project"]) if github is None else github
    integration.protected(remote,state["base"])
    tree,entries=remote.tree(state["base"])
    catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
    need(tree==state["tree"] and catalog==state["catalog"]
         and integration.complete_paths([planned_task(g)["test_file"]],catalog,g["action"])==state["paths"]
         and remote.source(entries,state["paths"])==old["context"],
         "PROJECT_REQUEST_CHANGED")
    need(remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
         "PROJECT_TEST_CONTRACT")
    replacement=state|{"phase":"edit_ready","test_contract":1,
        "scope_resume":{"request_id":old["request_id"],"request_sha256":old["request_sha256"],
                        "detail":state["scope_diagnostic"]}}
    for field in ("request","reason","scope_diagnostic"):replacement.pop(field)
    fresh=prepare_turn(replacement|{"phase":"editing"},1,old["context"])
    need(fresh["request_id"] not in (old["request_id"],state["scope_correction"]["request_id"]),
         "PROJECT_TEST_CONTRACT")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        check_order_history(c,state,key)
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",ACTIVE_KINDS).fetchone(),
             "NATIVE_PLAN_BUSY")
        change(c,row,replacement,"queued",at,"project_test_contract_ready",key)
    return fresh["request_id"]


def resume_confirmed_main_ci(db,cfg,job_id,*,key,at,github=None):
    """Attended historical recovery, no remote writes or new model calls.
    The exact old revert draft must be separately closed, never merged.
    """
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(row is not None and row["status"]=="failed" and row["attempts"]==1
             and row["repeat_seconds"]==0 and row["last_outcome"]=="PROJECT_MAIN_CI_FAILED_ROLLBACK_READY",
             "PROJECT_MAIN_CI_RECOVERY")
        state=load(row,key);check_order_history(c,state,key)
    g=state["grant"];old=state["main_proof"]
    need(integration.enabled(g) and g.get("order") is not None and g["project"]=="jodiag"
         and state["phase"]=="failed" and state["reason"]==row["last_outcome"]
         and "main_ci_recovery" not in state and "main_retry" not in state
         and old["passed"] is False,"PROJECT_MAIN_CI_RECOVERY")
    remote=GitHub(g["project"]) if github is None else github
    integration.protected(remote,state["merged_sha"])
    need(integration.main_setup_failure(remote,state,old,historical=True),"PROJECT_MAIN_CI_RECOVERY")
    proof=integration.main_ci(remote,state)
    need(proof is not None and proof=={"run":old["run"],"attempt":old["attempt"]+1,"passed":True},
         "PROJECT_MAIN_CI_RECOVERY")
    integration.closed_rollback_draft(remote,state)
    replacement=state|{"main_proof":proof,"phase":"order_wait",
                        "main_ci_recovery":{"previous_proof":old,"closed_pr":state["rollback_delivery"]["pr"]}}
    replacement.pop("reason")
    replacement.pop("read_retry_since",None)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        check_order_history(c,state,key)
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",ACTIVE_KINDS).fetchone(),
             "NATIVE_PLAN_BUSY")
        change(c,row,replacement,"queued",at,"project_main_ci_recovered",key)
    return proof


def resume_confirmed_merge_readiness(db,cfg,job_id,*,key,at,clock=time.time,github=None):
    """Explicit owner recovery of one historical pre-intent conflict.

    Old versions did not record GitHub's exact mergeability observation.
    Resume only if the original signed grant and delivered PR now pass
    ALL preflight checks. No new model turn, branch, PR or merge request
    is issued by this function; the existing owner performs the merge.
    """
    need(type(job_id) is int and job_id>0,"PROJECT_MERGE_RECOVERY_NOT_ELIGIBLE")
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(row is not None and row["status"]=="failed"
             and row["last_outcome"]=="PROJECT_INTEGRATION_CONFLICT"
             and row["attempts"]==1 and row["repeat_seconds"]==0,
             "PROJECT_MERGE_RECOVERY_NOT_ELIGIBLE")
        state=load(row,key)
        check_order_history(c,state,key)
    g=state["grant"]
    required={"base","catalog","changed_paths","ci_started","delivery","grant","mac",
              "merge_ready_since","paths","phase","proof","reason","tree"}
    optional={"scope_correction","context_recovery","repair_history","work_receipts","read_retry_since","test_contract","scope_resume","native_switch","pre_retry"}
    need(state["phase"]=="failed" and state.get("reason")=="PROJECT_INTEGRATION_CONFLICT"
         and required<=set(state)<=required|optional and integration.enabled(g)
         and state["delivery"].get("step")=="ci" and state["proof"].get("passed") is True,
         "PROJECT_MERGE_RECOVERY_NOT_ELIGIBLE")
    replacement=state|{"phase":"merge_ready","merge_ready_since":clock()}
    replacement.pop("reason");replacement.pop("read_retry_since",None)
    remote=GitHub(g["project"]) if github is None else github
    if g.get("provider")=="work":need(work.ready(cfg),"PROJECT_WORK_DISABLED")
    intent=integration.merge_preflight(remote,replacement)
    # Strictly one recovery; never recover a second failure or uncertain write.
    replacement["merge_readiness_recovered"]={"prior_failure":"PROJECT_INTEGRATION_CONFLICT",
        "old_merge_ready_since":state["merge_ready_since"],"pr":intent["pr"],"head":intent["head"]}
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        active=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
        need(active is not None and active["status"]==row["status"]
             and active["result"]==row["result"],"PROJECT_STATE_CHANGED")
        check_order_history(c,state,key)
        need(not c.execute("SELECT 1 FROM jobs WHERE kind IN (?,?,?) AND status IN ('queued','running')",
                          ACTIVE_KINDS).fetchone(),"NATIVE_PLAN_BUSY")
        change(c,row,replacement,"queued",at,"project_merge_readiness_recovered",key)
    return intent


def tick(db,cfg,now,*,clock=time.time,call=None,github=None,work_transport=None):
    import jocontrol_approval_http
    with db() as c:
        row=c.execute("SELECT * FROM jobs WHERE kind=? AND status='queued' AND due<=? ORDER BY priority DESC,id LIMIT 1",(KIND,clock())).fetchone()
    if row is None:return False
    state=None; key=None
    try:
        batch.require_runtime()
        key=jocontrol_approval_http.read_key(cfg)
        state=load(row,key)
        g=state["grant"]
        with db() as c:check_order_history(c,state,key)
        remote=GitHub(g["project"]) if github is None else github
        if g["action"]==integration.REVIEW_ACTION:
            # This grant has no model or source-publication phase. No fallback
            # to the general planning, repair or delivery routes is allowed.
            need(state["phase"] in ("review_catalog","review_ci","review_ready_observe","await_ci","merge_ready","merge_observe","await_main_ci","rollback_ready","order_wait"),"PROJECT_REVIEW_SCOPE")
            if state["phase"] in ("review_catalog","review_ci","review_ready_observe"):
                pin=integration.reviewed_pin(g["goal"])
                if state["phase"]=="review_catalog":
                    previous=[r for r in g.get("order",{}).get("previous",[]) if r.get("project")==g["project"]]
                    need(not previous or previous[-1]["merged_sha"]==pin["base"],"PROJECT_BASE_CHANGED")
                    snapshot=integration.review_snapshot(remote,pin["pr"],pin)
                    state=state|{"base":pin["base"],"tree":snapshot["base_tree"],"changed_paths":snapshot["paths"],
                        "delivery":{"pr":pin["pr"],"branch":snapshot["branch"],"head":pin["head"],"tree":pin["tree"],"step":"ci"},
                        "phase":"review_ci","ci_started":clock()}
                    state.pop("read_retry_since",None)
                    with db() as c:change(c,row,state,"queued",now(),"project_review_ci",key)
                    return True
                if state["phase"]=="review_ready_observe":
                    intent=state["ready_intent"]
                    need(intent==pin|{"at":intent["at"]},"PROJECT_REVIEW_CHANGED")
                    observed=remote.verify_delivery(state)
                    state.pop("read_retry_since",None)
                    if observed["draft"]:
                        need(clock()-intent["at"]<=600,"PROJECT_REVIEW_READY_UNCONFIRMED")
                        with db() as c:change(c,row,state,"queued",now(),"project_review_ready_observe",key,due=clock()+30)
                    else:
                        state=state|{"phase":"await_ci","ci_started":clock()}
                        state.pop("proof",None)
                        with db() as c:change(c,row,state,"queued",now(),"project_ci_pending",key,due=clock()+30)
                    return True
                proof=remote.ci(state)
                if proof is None:
                    need(clock()-state["ci_started"]<=1800,"PROJECT_CI_NOT_OBSERVED")
                    with db() as c:change(c,row,state,"queued",now(),"project_review_ci",key,due=clock()+30)
                    return True
                state=state|{"proof":proof};state.pop("read_retry_since",None)
                if not proof["passed"]:
                    with db() as c:change(c,row,state|{"phase":"failed","reason":"PROJECT_CI_FAILED"},"failed",now(),"PROJECT_CI_FAILED",key)
                    return True
                integration.protected(remote,pin["base"])
                observed=remote.verify_delivery(state)
                if not observed["draft"]:
                    with db() as c:change(c,row,state|{"phase":"merge_ready","merge_ready_since":clock()},"queued",now(),"project_merge_ready",key)
                    return True
                # The only draft metadata write: persist intent first. Even
                # if the response is lost, never repeat the write.
                state=state|{"phase":"review_ready_observe","ready_intent":pin|{"at":clock()}}
                with db() as c:row=change(c,row,state,"running",now(),"project_review_ready_observe",key)
                with db() as c:
                    active=c.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
                    need(active is not None and active["status"]=="running" and active["result"]==row["result"],"PROJECT_STATE_CHANGED")
                    load(active,jocontrol_approval_http.read_key(cfg))
                try:remote.transport.mark_reviewed_ready(remote.policy["repository"],pin["pr"])
                except (RuntimeError,OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):pass
                with db() as c:change(c,row,state,"queued",now(),"project_review_ready_observe",key,due=clock()+30)
                return True
        if state["phase"] in ("decompose_catalog","decompose_ready"):
            need(checked_decomposition(g),"PROJECT_DECOMPOSITION_GRANT")
            if state["phase"]=="decompose_ready":
                accept_decomposition(db,cfg,row,state,key,now(),clock,remote)
                return True
            if batch.project_resource_gate.reasons():
                with db() as c:change(c,row,state,"queued",now(),"resources_wait",key,due=clock()+60)
                return True
            switch=state.get("planning_switch")
            if switch is not None:
                validate_planning_switch(switch,g["goal"],g["project"],state["base"])
                if not provider_ready(cfg,switch["to"]):
                    with db() as c:change(c,row,state,"queued",now(),"project_decomposition_provider_wait",key,due=clock()+60)
                    return True
            base=remote.verify(state["base"]) if switch is not None else remote.verify()
            integration.protected(remote,base)
            tree,entries=remote.tree(base)
            if switch is not None:need(tree==state["tree"],"PROJECT_TREE_CHANGED")
            catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
            sources=remote.source(entries,[p for p in profile.DECOMPOSITION_SOURCES[g["project"]]
                                          if p!=remote.policy["rules"]])
            context={"catalog":catalog,"sources":sources}
            state=state|{"base":base,"tree":tree,"phase":"decomposing"}
            state["request"]=decomposition_request(state,context)
            state.pop("read_retry_since",None)
            with db() as c:row=change(c,row,state,"running",now(),"project_decomposing",key)
            request,binding=turn_request(row,state)
            if call is None:
                import runner_owner
                call=runner_owner.call_native
            provider=request.get("provider","gemini")
            try:
                result=call(binding)
            except ValueError as exc:
                # Root reports these fixed codes ONLY after a bound nonzero
                # exit and confirmed cleanup. Never retry a timeout, lost
                # response, unsupported plan, edit, publish, or merge.
                if (type(exc) is ValueError and str(exc) in profile.DECOMPOSITION_EXIT_ERRORS
                        and switch is None and requested_provider(g["goal"]) is None):
                    other="codex" if provider=="gemini" else "gemini"
                    record=planning_switch_record(g,request,str(exc),other,"automatic")
                    queued={"grant":g,"base":base,"tree":tree,"planning_switch":record,"phase":"decompose_catalog"}
                    decomposition_request(queued,context)
                    with db() as c:change(c,row,queued,"queued",now(),"project_decomposition_provider_switched",key)
                    return True
                raise
            answer=response(result,binding,provider=provider)
            tasks=structured(answer,"tasks")
            decomposition_goals(g["goal"],g["project"],tasks)
            need(not {t["test_file"] for t in tasks}&set(catalog),"PROJECT_DECOMPOSITION_PLAN")
            # Store the exact validated proposal before any successor/PR work.
            plan={"base":base,"request_sha256":request["request_sha256"],
                  "proposal_sha256":hashlib.sha256(batch.wire(answer)).hexdigest(),"tasks":tasks}
            if switch is not None:plan["planning_switch"]=switch
            # Persist the completed model turn first. The next read-only
            # checkpoint revalidates the base and protection; a temporary
            # GitHub outage cannot discard this plan or replay its model turn.
            state=state|{"decomposition_plan":plan,"phase":"decompose_ready"}
            state.pop("request")
            with db() as c:change(c,row,state,"queued",now(),"project_decomposition_validated",key)
            return True
        if state["phase"]=="order_wait":
            need(g.get("order") is not None and state["main_proof"]["passed"] is True
                 and integration.main_ci(remote,state)==state["main_proof"],"PROJECT_ORDER_PROOF")
            if state.get("main_ci_recovery"):
                integration.closed_rollback_draft(remote,state)
            finish_order_step(db,cfg,row,state,key,now(),clock)
            return True
        if state["phase"] in ("merge_ready","merge_observe","await_main_ci","rollback_ready"):
            need(integration.enabled(g),"PROJECT_INTEGRATION_SCOPE")
            phase=state["phase"]
            if phase=="merge_ready":
                need(clock()-state["merge_ready_since"]<=900,"PROJECT_INTEGRATION_CI")
                if g.get("provider")=="work":need(work.ready(cfg),"PROJECT_WORK_DISABLED")
                try:
                    intent=integration.merge_preflight(remote,state)
                except integration.MergeReadinessPending:
                    # No merge intent or write exists yet. The signed
                    # deadline is retained across ticks and restarts.
                    need(clock()+30<state["merge_ready_since"]+900,
                         "PROJECT_INTEGRATION_PENDING_TIMEOUT")
                    with db() as c:change(c,row,state,"queued",now(),
                        "project_merge_readiness_wait",key,due=clock()+30)
                    return True
                state=state|{"phase":"merge_observe","merge_intent":intent|{"at":clock()}}
                state.pop("read_retry_since",None)
                # Commit the unique intent before the only merge request. On
                # restart or uncertain response we only observe its outcome.
                with db() as c:
                    row=change(c,row,state,"running",now(),"project_merge_observe",key)
                with db() as c:
                    active=c.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
                    need(active is not None and active["status"]=="running"
                         and active["result"]==row["result"],"PROJECT_STATE_CHANGED")
                    load(active,jocontrol_approval_http.read_key(cfg))
                if g.get("provider")=="work":need(work.ready(cfg),"PROJECT_WORK_DISABLED")
                try:
                    reply=remote.api("pulls/"+str(intent["pr"])+"/merge",{
                        "sha":intent["head"],"merge_method":"merge",
                        "commit_title":"JoTasks: vorhandenen geprüften PR übernehmen" if g["action"]==integration.REVIEW_ACTION else "JoTasks: geprüfte Offline-Zahlenkorrektur" if g["action"] in integration.SOURCE_ACTIONS else "JoTasks: geprüfte Offline-Testergänzung",
                        "commit_message":"JoTasks-Request: "+g["nonce"]},method="PUT")
                    if type(reply) is dict and reply.get("merged") is True and type(reply.get("sha")) is str and profile.PROJECT_SHA.fullmatch(reply["sha"]):
                        state=state|{"merge_reply":reply["sha"]}
                except (RuntimeError,OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
                    # An acknowledgement can be lost after a successful merge.
                    # Never issue another write because of that ambiguity.
                    pass
                with db() as c:change(c,row,state,"queued",now(),"project_merge_observe",key,due=clock()+30)
            elif phase=="merge_observe":
                sha=integration.observe_merge(remote,state)
                state.pop("read_retry_since",None)
                if sha is None:
                    need(clock()-state["merge_intent"]["at"]<=600,"PROJECT_MERGE_NOT_CONFIRMED")
                    with db() as c:change(c,row,state,"queued",now(),"project_merge_observe",key,due=clock()+30)
                else:
                    state=state|{"phase":"await_main_ci","merged_sha":sha,"main_ci_started":clock()}
                    with db() as c:change(c,row,state,"queued",now(),"project_main_ci_pending",key,due=clock()+30)
            elif phase=="await_main_ci":
                proof=integration.main_ci(remote,state)
                state.pop("read_retry_since",None)
                if proof is None:
                    need(clock()-state["main_ci_started"]<=1800,"PROJECT_MAIN_CI_NOT_OBSERVED")
                    with db() as c:change(c,row,state,"queued",now(),"project_main_ci_pending",key,due=clock()+30)
                else:
                    retry=state.get("main_retry")
                    if retry is not None:
                        need(type(retry) is dict and set(retry)=={"run","attempt","at","reason"}
                             and retry["reason"]=="WINDOWS_SETUP_ONLY"
                             and proof["run"]==retry["run"]
                             and proof["attempt"] in (retry["attempt"],retry["attempt"]+1),
                             "PROJECT_MAIN_CI_UNCERTAIN")
                        if proof["attempt"]==retry["attempt"]:
                            # An acknowledgement may be lost. Observe only, never
                            # issue a second rerun or treat the old failure as new.
                            need(not proof["passed"] and clock()-retry["at"]<=1800,
                                 "PROJECT_MAIN_CI_RERUN_UNCONFIRMED")
                            with db() as c:change(c,row,state,"queued",now(),"project_main_ci_retry_wait",key,due=clock()+30)
                            return True
                    elif not proof["passed"] and integration.main_setup_failure(remote,state,proof):
                        integration.protected(remote,state["merged_sha"])
                        need(integration.main_ci(remote,state)==proof,"PROJECT_MAIN_CI_UNCERTAIN")
                        # Durable unique intent before exactly ONE full workflow
                        # rerun. Never retry a lost/uncertain POST.
                        stamp=clock()
                        state=state|{"main_retry":{"run":proof["run"],"attempt":proof["attempt"],
                            "at":stamp,"reason":"WINDOWS_SETUP_ONLY"},"main_ci_started":stamp}
                        with db() as c:row=change(c,row,state,"running",now(),"project_main_ci_retry_intent",key)
                        with db() as c:
                            active=c.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
                            need(active is not None and active["status"]=="running"
                                 and active["result"]==row["result"],"PROJECT_STATE_CHANGED")
                            load(active,jocontrol_approval_http.read_key(cfg))
                        try:
                            remote.api("actions/runs/"+str(proof["run"])+"/rerun",{},method="POST")
                        except (RuntimeError,OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
                            # GitHub responds with an empty body on success;
                            # the normal JSON transport may also raise here.
                            # Only the exact later run attempt confirms success.
                            pass
                        with db() as c:change(c,row,state,"queued",now(),"project_main_ci_retry_wait",key,due=clock()+30)
                        return True
                    state=state|{"main_proof":proof,"phase":"done" if proof["passed"] else "rollback_ready"}
                    if proof["passed"]:
                        finish_order_step(db,cfg,row,state,key,now(),clock)
                    else:
                        with db() as c:change(c,row,state,"queued",now(),"project_rollback_ready",key)
            else:
                need(state["main_proof"]["passed"] is False
                     and integration.main_ci(remote,state)==state["main_proof"],"PROJECT_ROLLBACK_UNCERTAIN")
                state=state|{"phase":"rollback_preparing"}
                state.pop("read_retry_since",None)
                with db() as c:row=change(c,row,state,"running",now(),"project_rollback_preparing",key)
                def rollback_checkpoint(delivery):
                    nonlocal state,row
                    with db() as c:
                        active=c.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
                        need(active is not None and active["status"]=="running"
                             and active["result"]==row["result"],"PROJECT_STATE_CHANGED")
                        load(active,jocontrol_approval_http.read_key(cfg))
                        state=state|{"rollback_delivery":delivery.copy()}
                        row=change(c,row,state,"running",now(),"project_rollback_preparing",key)
                delivery=integration.rollback_draft(remote,state,rollback_checkpoint)
                state=state|{"phase":"failed","rollback_delivery":delivery,"reason":"PROJECT_MAIN_CI_FAILED_ROLLBACK_READY"}
                with db() as c:change(c,row,state,"failed",now(),state["reason"],key)
            return True
        if state["phase"]=="await_ci":
            proof=remote.ci(state)
            if proof is None:
                state.pop("read_retry_since",None)
                if clock()-state["ci_started"]>1800:
                    raise ValueError("PROJECT_CI_NOT_OBSERVED")
                with db() as c:change(c,row,state,"queued",now(),"project_ci_pending",key,due=clock()+30)
            else:
                state=state|{"proof":proof}
                state.pop("read_retry_since",None)
                retry=state.get("pre_retry")
                if retry is not None:
                    need(g["action"] in integration.SOURCE_ACTIONS and type(retry) is dict
                         and set(retry)=={"run","attempt","head","at","reason"}
                         and retry["head"]==state["delivery"]["head"] and retry["reason"]=="WINDOWS_SETUP_ONLY"
                         and proof["run"]==retry["run"] and proof["attempt"] in (retry["attempt"],retry["attempt"]+1),
                         "PROJECT_PR_CI_UNCERTAIN")
                    if proof["attempt"]==retry["attempt"]:
                        need(not proof["passed"] and clock()-retry["at"]<=1800,"PROJECT_PR_CI_RERUN_UNCONFIRMED")
                        with db() as c:change(c,row,state,"queued",now(),"project_pr_ci_retry_wait",key,due=clock()+30)
                        return True
                elif g["action"] in integration.SOURCE_ACTIONS and integration.pr_setup_failure(remote,state,proof):
                    integration.protected(remote,state["base"])
                    need(remote.ci(state)==proof,"PROJECT_PR_CI_UNCERTAIN")
                    stamp=clock()
                    state=state|{"pre_retry":{"run":proof["run"],"attempt":proof["attempt"],"head":state["delivery"]["head"],
                        "at":stamp,"reason":"WINDOWS_SETUP_ONLY"},"ci_started":stamp}
                    with db() as c:row=change(c,row,state,"running",now(),"project_pr_ci_retry_intent",key)
                    with db() as c:
                        active=c.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
                        need(active is not None and active["status"]=="running" and active["result"]==row["result"],"PROJECT_STATE_CHANGED")
                        load(active,jocontrol_approval_http.read_key(cfg))
                    try:remote.api("actions/runs/"+str(proof["run"])+"/rerun",{},method="POST")
                    except (RuntimeError,OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):pass
                    # Persisted intent is observed, never reissued after restart.
                    with db() as c:change(c,row,state,"queued",now(),"project_pr_ci_retry_wait",key,due=clock()+30)
                    return True
                history=state.get("repair_history",[])
                diagnostics=[]
                if (g["action"]!=integration.REVIEW_ACTION and not proof["passed"] and proof.get("failed_jobs")
                        and len(history)<(1 if g["action"] in integration.SOURCE_ACTIONS else MAX_REPAIRS)):
                    # Only confirmed failures of the exact draft; infrastructure
                    # failures, unknown logs, repeated failures and uncertain
                    # writes do not authorize a new model turn.
                    diagnostics=remote.diagnostics(state,proof)
                if proof["passed"] and integration.enabled(g):
                    state=state|{"phase":"merge_ready","merge_ready_since":clock()}
                    with db() as c:change(c,row,state,"queued",now(),"project_merge_ready",key)
                elif diagnostics and not any(r["diagnostics"]==diagnostics for r in history):
                    record={"head":state["delivery"]["head"],"proof":proof,"diagnostics":diagnostics}
                    if g["action"] in integration.SOURCE_ACTIONS and state.get("pre_retry"):
                        record["pre_retry"]=state["pre_retry"]
                    state=state|{"repair_history":history+[record],"phase":"repair_ready"}
                    with db() as c:change(c,row,state,"queued",now(),"project_repair_ready",key)
                else:
                    state=state|{"phase":"done" if proof["passed"] else "failed"}
                    with db() as c:change(c,row,state,"done" if proof["passed"] else "failed",now(),
                                         "done" if proof["passed"] else "PROJECT_CI_FAILED",key)
            return True
        need(state["phase"] in ("catalog","edit_ready","repair_ready","work_wait",
                                "compound_plan_ready","compound_part_ready"),"PROJECT_PHASE")
        if batch.project_resource_gate.reasons():
            with db() as c:change(c,row,state,"queued",now(),"resources_wait",key,due=clock()+60)
            return True
        repairing=state["phase"]=="repair_ready"
        baseline=None; files=None; answer=None
        if g.get("provider")=="work":
            need(work.ready(cfg),"PROJECT_WORK_DISABLED")
        if state["phase"] in ("compound_plan_ready","compound_part_ready"):
            c=checked_compound(state);origin=c["origin"]
            need(provider_ready(cfg,g["provider"]),"PROJECT_SELECTED_PROVIDER_UNAVAILABLE")
            remote.verify(state["base"])
            tree,entries=remote.tree(state["base"])
            need(tree==state["tree"],"PROJECT_TREE_CHANGED")
            original=remote.source(entries,origin["paths"])
            need(hashlib.sha256(batch.wire(original)).hexdigest()==origin["context_sha256"]
                 and [len(json.dumps(original[p],ensure_ascii=True).encode("ascii")) for p in origin["paths"]]==origin["sizes"]
                 and remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
                 "PROJECT_COMPOUND_STATE")
            planning=state["phase"]=="compound_plan_ready"
            sources=None if planning else compound_sources(g["project"],c["tasks"][c["completed"]],original)
            state=state|{"phase":"compound_planning" if planning else "compound_editing"}
            state["request"]=compound_request(state,sources)
            state.pop("read_retry_since",None)
            with db() as conn:row=change(conn,row,state,"running",now(),"project_"+state["phase"],key)
            request,binding=turn_request(row,state)
            if call is None:
                import runner_owner
                call=runner_owner.call_native
            answer=response(call(binding),binding,provider=g["provider"])
            with db() as conn:
                active=conn.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
                need(active is not None and active["status"]=="running" and active["result"]==row["result"],
                     "PROJECT_STATE_CHANGED")
                load(active,jocontrol_approval_http.read_key(cfg))
            state.pop("request",None)
            if planning:
                try:tasks=compound_tasks(answer,origin,g["project"])
                except ValueError as exc:
                    if type(exc) is not ValueError or str(exc)!="PROJECT_GOAL_UNSUPPORTED":raise
                    # A clean unsupported partition may still admit a smaller
                    # complete file selection. Reuse the existing one-time
                    # replan, never an edit or a failed model transport.
                    replacement={k:v for k,v in state.items() if k not in ("compound","compound_files","paths")}
                    replacement.update(phase="catalog",context_replan=origin)
                    prepare_turn(replacement|{"phase":"planning"},0,planning_catalog(replacement))
                    with db() as conn:change(conn,row,replacement,"queued",now(),"project_context_replan_ready",key)
                    return True
                # Verify every proposed part fits the existing request limit
                # using actual pinned source bytes before any editing turn.
                for n,task in enumerate(tasks):
                    profile.project_request(g["project"],compound_goal(state),state["base"],4,"0"*32,
                        {"part":n,"total":len(tasks),"objective":task["objective"],
                         "sources":compound_sources(g["project"],task,original)},provider=g["provider"])
                state=state|{"phase":"compound_part_ready","compound":c|{"tasks":tasks,
                    "plan_sha256":hashlib.sha256(batch.wire(answer)).hexdigest()}}
                with db() as conn:change(conn,row,state,"queued",now(),"project_compound_part_ready",key)
                return True
            files=apply_edits(g["project"],answer,sources)
            need(any(test_source_path(p) for p in files) and
                 any(p.endswith(".py") and not test_source_path(p) for p in files),"PROJECT_NEW_TEST_REQUIRED")
            for p in files:
                if test_source_path(p):
                    no_skipped_new_tests(files[p],set(test_methods(files[p]))-set(test_methods(sources[p] or "")))
            need(not set(files)&set(state["compound_files"]),"PROJECT_COMPOUND_PLAN")
            files=state["compound_files"]|files
            completed=c["completed"]+1
            if completed<len(c["tasks"]):
                state=state|{"phase":"compound_part_ready","compound_files":files,
                             "compound":c|{"completed":completed}}
                with db() as conn:change(conn,row,state,"queued",now(),"project_compound_part_ready",key)
                return True
            # Re-observe the exact base and branch before any GitHub write.
            # One assembled candidate uses the existing draft + exact CI path.
            remote.verify(state["base"])
            need(remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
                 "PROJECT_COMPOUND_STATE")
            state.pop("compound_files")
            state=state|{"phase":"compound_assembled","compound":c|{"completed":completed}}
        elif state["phase"]=="work_wait":
            need(g.get("provider")=="work","PROJECT_PHASE")
            remote_work=work.Transport() if work_transport is None else work_transport
            meta=state["work_transport"]
            restored=state|{"phase":state["work_phase"]}
            request=checked_request(restored)
            received=remote_work.poll(meta,request,int(clock()))
            if received is None:
                state.pop("read_retry_since",None)
                with db() as c:change(c,row,state,"queued",now(),"project_work_wait",key,due=clock()+30)
                return True
            # Re-observe the project and reconstruct all input from its exact
            # original revision before accepting the untrusted proposal.
            remote.verify(state["base"])
            tree,entries=remote.tree(state["base"])
            need(tree==state["tree"],"PROJECT_TREE_CHANGED")
            repairing=restored["phase"]=="repairing"
            if restored["phase"]=="planning":
                catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
                need(catalog==state["catalog"],"PROJECT_TREE_CHANGED")
                context=planning_catalog(restored|{"catalog":catalog})
            elif repairing:
                need(remote.ci(state)==state["proof"],"PROJECT_REPAIR_EVIDENCE")
                old=state["delivery"]
                candidate_tree,candidate_entries=remote.tree(old["head"])
                need(candidate_tree==old["tree"],"PROJECT_TREE_CHANGED")
                baseline=remote.source(entries,state["paths"])
                context=remote.source(candidate_entries,state["paths"])
            else:
                context=remote.source(entries,state["paths"])
            need(request["context"]==context,"PROJECT_REQUEST_CHANGED")
            history=state.get("work_receipts",[])
            need(not any(x["request_id"]==request["request_id"] or x["comment"]==received["comment"]
                         or x["reported_run"]==received["reported_run"] for x in history),
                 "PROJECT_WORK_REPLY_REUSED")
            state=restored|{"work_receipts":history+[{"request_id":request["request_id"],
                "pr":meta["pr"],"comment":received["comment"],"reported_run":received["reported_run"]}]}
            state.pop("work_phase",None);state.pop("work_transport",None)
            answer=received["proposal"]
        elif repairing:
            # Re-observe the failed exact revision and repository base before
            # any retry or write. The original signed grant remains the scope.
            need(remote.ci(state)==state["proof"],"PROJECT_REPAIR_EVIDENCE")
            old=state["delivery"]
            tree,entries=remote.tree(state["base"])
            need(tree==state["tree"],"PROJECT_TREE_CHANGED")
            candidate_tree,candidate_entries=remote.tree(old["head"])
            need(candidate_tree==old["tree"],"PROJECT_TREE_CHANGED")
            baseline=remote.source(entries,state["paths"])
            context=remote.source(candidate_entries,state["paths"])
            if integration.enabled(g):integration.require_context(context,g["action"])
            diagnostics=state["repair_history"][-1]["diagnostics"]
            if g["project"]=="jodata" and diagnostics==[COUNT_ERROR]:
                delta=runtime_test_increment(baseline,context)
                files={COUNT_DRIVER:count_driver_update(remote.count_driver(entries),remote.count_driver(candidate_entries),delta)}
                state=state|{"phase":"repairing"}
            else:
                state=state|{"phase":"repairing"}
                state["request"]=prepare_turn(state,1,context)
        elif state["phase"]=="catalog":
            previous=g.get("order",{}).get("previous",[])
            planned=planned_task(g)
            if g.get("order",{}).get("version")==3:
                previous=[r for r in previous if r["project"]==g["project"]]
            pin=previous[-1]["merged_sha"] if previous else g["order"]["plan"]["base"] if planned else None
            replan=checked_context_replan(state)
            if replan is not None:
                need(pin is None or pin==replan["base"],"PROJECT_CONTEXT_REPLAN")
                pin=replan["base"]
            switch=state.get("native_switch")
            if switch is not None:
                need(pin is None or pin==switch["base"],"PROJECT_PROVIDER_SWITCH")
                pin=switch["base"]
                need(provider_ready(cfg,effective_provider(state)),"PROJECT_SELECTED_PROVIDER_UNAVAILABLE")
            base=remote.verify(pin) if pin is not None else remote.verify()
            if integration.enabled(g):integration.protected(remote,base)
            tree,entries=remote.tree(base)
            catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
            if replan is not None:
                need(tree==state["tree"] and catalog==state["catalog"],"PROJECT_TREE_CHANGED")
                original_context=remote.source(entries,replan["paths"])
                need(hashlib.sha256(batch.wire(original_context)).hexdigest()==replan["context_sha256"]
                     and [len(json.dumps(original_context[p],ensure_ascii=True).encode("ascii")) for p in replan["paths"]]==replan["sizes"]
                     and remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
                     "PROJECT_CONTEXT_REPLAN")
            if switch is not None:
                need(tree==state["tree"] and catalog==state["catalog"],"PROJECT_TREE_CHANGED")
                previous={k:v for k,v in state.items() if k!="native_switch"}|{"phase":"planning"}
                original=prepare_turn(previous,0,planning_catalog(previous))
                need(original["request_id"]==switch["request_id"]
                     and original["request_sha256"]==switch["request_sha256"]
                     and remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
                     "PROJECT_PROVIDER_SWITCH")
            state=state|{"base":base,"tree":tree,"catalog":catalog,"phase":"planning"}
            if planned:
                need(planned["test_file"] not in catalog,"PROJECT_DECOMPOSITION_PLAN")
                paths=integration.complete_paths([planned["test_file"]],catalog,g["action"])
                state=state|{"paths":paths,"phase":"edit_ready","test_contract":1}
                state.pop("read_retry_since",None)
                with db() as c:change(c,row,state,"queued",now(),"project_edit_ready",key)
                return True
            state["request"]=prepare_turn(state,0,planning_catalog(state))
        else:
            remote.verify(state["base"])
            tree,entries=remote.tree(state["base"])
            need(tree==state["tree"],"PROJECT_TREE_CHANGED")
            if integration.enabled(g):
                catalog=sorted(x["path"] for x in entries if profile.project_path(g["project"],x["path"]))
                need(catalog==state["catalog"],"PROJECT_TREE_CHANGED")
                state=state|{"paths":integration.complete_paths(state["paths"],catalog,g["action"])}
            context=remote.source(entries,state["paths"])
            if integration.enabled(g):integration.require_context(context,g["action"])
            if "test_rejection" in state:
                # Reconstruct the rejected request from the same exact base and paths.
                original={k:v for k,v in state.items() if k!="test_rejection"}|{"phase":"editing"}
                previous=prepare_turn(original,1,context)
                old=state["test_rejection"]
                need(previous["request_id"]==old["request_id"]
                     and previous["request_sha256"]==old["request_sha256"]
                     and remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
                     "PROJECT_TEST_REJECTION")
            if "scope_correction" in state:
                # A changed or uncertain base/branch is not a correction opportunity.
                integration.protected(remote,state["base"])
                need(remote.api("git/ref/heads/jotasks/development-"+g["nonce"],absent=True) is None,
                     "PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE")
                if g["action"] in integration.SOURCE_ACTIONS:
                    original={k:v for k,v in state.items() if k!="scope_correction"}|{"phase":"editing"}
                    old=state["scope_correction"]
                    previous=prepare_turn(original,1,context)
                    need(previous["request_id"]==old["request_id"] and previous["request_sha256"]==old["request_sha256"],
                         "PROJECT_REQUEST_CHANGED")
            state=state|{"phase":"editing"}
            context_replan_paths(state,state["paths"])
            try:
                state["request"]=prepare_turn(state,1,context)
            except ValueError as exc:
                if type(exc) is not ValueError or str(exc)!="NATIVE_PROJECT_CONTEXT_TOO_LARGE":
                    raise
                old=context_replan_record(state,context)
                if old is None:raise
                if compound_eligible(old):
                    replacement={k:v for k,v in state.items() if k!="read_retry_since"}
                    replacement.update(phase="compound_plan_ready",compound={"origin":old,"tasks":None,
                                        "plan_sha256":None,"completed":0},compound_files={})
                    compound_request(replacement|{"phase":"compound_planning"})
                    with db() as conn:change(conn,row,replacement,"queued",now(),"project_compound_plan_ready",key)
                    return True
                replacement={k:v for k,v in state.items() if k not in ("paths","read_retry_since")}
                replacement.update(phase="catalog",context_replan=old)
                # Prove the next read-only request can be constructed before queuing it.
                try:
                    prepare_turn(replacement|{"phase":"planning"},0,planning_catalog(replacement))
                except ValueError:
                    # An oversized original goal cannot fit the bounded planning
                    # hint either. Retain the original diagnostic, no retry.
                    raise exc
                with db() as c:change(c,row,replacement,"queued",now(),"project_context_replan_ready",key)
                return True
        state.pop("read_retry_since",None)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=change(c,row,state,"running",now(),"project_"+state["phase"],key)
        # Re-read the immutable running state before any further side effect.
        def current():
            with db() as c:
                active=c.execute("SELECT * FROM jobs WHERE id=?",(row["id"],)).fetchone()
                need(active is not None and active["status"]=="running" and active["result"]==row["result"],"PROJECT_STATE_CHANGED")
                load(active,jocontrol_approval_http.read_key(cfg))
            if g.get("provider")=="work":
                need(work.ready(cfg),"PROJECT_WORK_DISABLED")
        if files is None:
            if g.get("provider")=="work":
                request=checked_request(state)
                if answer is None:
                    remote_work=work.Transport() if work_transport is None else work_transport
                    def work_checkpoint(meta):
                        nonlocal state,row
                        current()
                        need(work.ready(cfg),"PROJECT_WORK_DISABLED")
                        state=state|{"work_transport":meta}
                        with db() as c:row=change(c,row,state,"running",now(),"project_work_dispatch",key)
                    meta=remote_work.dispatch(cfg,request,row["id"],g["nonce"],int(clock()),work_checkpoint)
                    state=state|{"work_phase":state["phase"],"phase":"work_wait","work_transport":meta}
                    with db() as c:change(c,row,state,"queued",now(),"project_work_wait",key,due=clock()+30)
                    return True
                need(work.ready(cfg),"PROJECT_WORK_DISABLED")
            else:
                request,binding=turn_request(row,state)
                if call is None:
                    import runner_owner
                    call=runner_owner.call_native
                provider=effective_provider(state)
                try:result=call(binding)
                except ValueError as exc:
                    if (type(exc) is ValueError and state["phase"]=="planning"
                            and g.get("automatic_fallback") is True and "native_switch" not in state
                            and str(exc) in NATIVE_SWITCH_ERRORS.get(provider,())
                            and not requested_provider(g["goal"]) and not requested_work(g["goal"])):
                        other="codex" if provider=="gemini" else "gemini"
                        if provider_ready(cfg,other):
                            current()
                            replacement=state|{"phase":"catalog","native_switch":{
                                "from":provider,"to":other,"reason":str(exc),"base":state["base"],
                                "request_id":request["request_id"],"request_sha256":request["request_sha256"]}}
                            replacement.pop("request")
                            effective_provider(replacement)
                            with db() as c:change(c,row,replacement,"queued",now(),"project_provider_switched",key)
                            return True
                    raise
                answer=response(result,binding,provider=provider)
            current()
            if state["phase"]=="planning":
                paths=select_paths(answer,scoped_project_catalog(state),g["project"])
                context_replan_paths(state,paths)
                if integration.enabled(g):paths=integration.complete_paths(paths,state["catalog"],g["action"])
                state=state|{"paths":paths,"phase":"edit_ready"}
                state.pop("request",None)
                with db() as c:change(c,row,state,"queued",now(),"project_edit_ready",key)
                return True
            try:
                files=apply_edits(g["project"],answer,request["context"],baseline=baseline)
            except ValueError as exc:
                if not repairing and type(exc) is ValueError:
                    replacement=source_retry_candidate(state,request,integration.SOURCE_EDIT_ERRORS.get(str(exc)),answer)
                    if replacement is not None:
                        current()
                        with db() as c:change(c,row,replacement,"queued",now(),"project_scope_correction_ready",key)
                        return True
                # Only a returned, bound proposal rejected before any publication.
                # One fresh correction with the same grant, base and selected files.
                if (str(exc)=="PROJECT_EXISTING_TEST_CHANGED" and not repairing
                        and not integration.enabled(g) and g.get("provider") in ("gemini","codex")
                        and state["phase"]=="editing"
                        and set(state)-{"native_switch","context_replan"} in ({"base","catalog","grant","mac","paths","phase","request","tree"},
                                           {"base","catalog","grant","mac","paths","phase","request","tree","generic_test_contract"})):
                    current()
                    replacement=state|{"phase":"edit_ready","test_rejection":{
                        "request_id":request["request_id"],"request_sha256":request["request_sha256"],
                        "candidate_sha256":hashlib.sha256(batch.wire(answer)).hexdigest(),"reason":str(exc)}}
                    replacement.pop("request")
                    fresh=prepare_turn(replacement|{"phase":"editing"},1,request["context"])
                    need(fresh["request_id"]!=request["request_id"],"PROJECT_TEST_REJECTION")
                    with db() as c:change(c,row,replacement,"queued",now(),"project_test_correction_ready",key)
                    return True
                raise
        current()
        if integration.enabled(g):
            if not repairing and state["phase"]=="editing":
                try:
                    integration.candidate_scope(state,files,request["context"])
                except integration.ScopeRejection as exc:
                    # Only a complete, returned, parsed proposal that failed
                    # the local scope gate. Never catch transport, CI, or remote
                    # custody failures as a reason to run another model turn.
                    if ((g["action"] in (integration.DIAG_ACTION,integration.DATA_ACTION) or
                         (g["action"] in integration.SOURCE_ACTIONS and exc.detail not in ("historical_scope","edit_target")))
                            and g.get("provider") in ("gemini","codex")
                            and set(state)-{"native_switch"} in ({"base","catalog","grant","mac","paths","phase","request","tree"},
                                               {"base","catalog","grant","mac","paths","phase","request","tree","test_contract"})):
                        digest=hashlib.sha256(batch.wire(answer)).hexdigest()
                        replacement,_=scope_correction_state(state,request,exc.detail,digest)
                        current()
                        with db() as c:change(c,row,replacement,"queued",now(),"project_scope_correction_ready",key)
                        return True
                    state=state|{"scope_diagnostic":exc.detail}
                    raise
                except ValueError as exc:
                    if type(exc) is ValueError and str(exc)=="PROJECT_CODE_SCOPE":
                        replacement=source_retry_candidate(state,request,"source_scope",answer)
                        if replacement is not None:
                            current()
                            with db() as c:change(c,row,replacement,"queued",now(),"project_scope_correction_ready",key)
                            return True
                    raise
            integration.check_edits(remote,state,files)
        # The original operator prompt is not a public artifact.
        private_goals=(g["goal"],(g.get("order") or {}).get("goal",""))
        need(not any(len(goal)>=24 and goal in v for goal in private_goals
                     for v in files.values()),"PROJECT_PRIVATE_GOAL")
        changed=sorted(set(state.get("changed_paths",[]))|set(files))
        state=state|{"phase":"publishing","changed_paths":changed,"files":files}
        state.pop("request",None)
        with db() as c:row=change(c,row,state,"running",now(),"project_publishing",key)
        def checkpoint(delivery):
            nonlocal state,row
            current()
            # Preserve the last confirmed draft until the new exact head has
            # been observed. Never replay a pending GitHub write.
            state=state|{("pending_delivery" if repairing else "delivery"):delivery}
            with db() as c:row=change(c,row,state,"running",now(),"project_publishing",key)
        delivery=remote.publish(state,files,checkpoint)
        state=state|{"delivery":delivery,"phase":"await_ci","ci_started":clock()}
        state.pop("files",None);state.pop("pending_delivery",None);state.pop("proof",None)
        if repairing and g["action"] in integration.SOURCE_ACTIONS:state.pop("pre_retry",None)
        with db() as c:change(c,row,state,"queued",now(),"project_ci_pending",key,due=clock()+30)
        return True
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,sqlite3.Error,subprocess.SubprocessError) as e:
        # Once the row is marked running, never retry: a model turn or write
        # may already have occurred. Safe read-only polls may survive outages.
        retry=retry_read_only(row,key,e,clock()) if state is not None else None
        if retry is not None:
            with db() as c:change(c,row,retry,"queued",now(),"project_read_retry",key,due=clock()+30)
            return True
        reason=str(e)
        safe=reason if re.fullmatch(r"(?:PROJECT|NATIVE|GITHUB)_[A-Z0-9_]{2,100}",reason) else "PROJECT_FAILED"
        with db() as c:
            if state is not None and key is not None:
                change(c,row,state|{"phase":"failed","reason":safe},"failed",now(),safe,key)
            else:
                c.execute("UPDATE jobs SET status='failed',finished=?,last_outcome=? WHERE id=? AND status=? AND result=?",(now(),safe,row["id"],row["status"],row["result"]))
        return True


def summary(raw):
    try:
        if len(raw.encode())>MAX_STATE:return None
        s=json.loads(raw)
        g=s["grant"];p=profile.PROJECTS[g["project"]]
        result={"project":p["repository"],"goal":str(g["goal"])[:2048],"phase":s["phase"],
                "provider":g.get("provider","gemini"),
                "paths":[x for x in s.get("changed_paths",[]) if profile.project_path(g["project"],x) or (g["project"]=="jodata" and x==COUNT_DRIVER)]}
        if checked_context_replan(s) is not None:
            result["context_replan"]=True
        compound=checked_compound(s)
        if compound is not None:
            result["compound"]={"completed":compound["completed"],"total":len(compound["tasks"] or [])}
        if "native_switch" in s:
            result["provider"]=effective_provider(s)
            result["native_switch"]={k:s["native_switch"][k] for k in ("from","to","reason")}
        goals=checked_order(g)
        switch=s.get("planning_switch") or (g.get("order") or {}).get("plan",{}).get("planning_switch")
        if type(switch) is dict:
            result["planning_switch"]={k:switch[k] for k in ("from","to","reason","mode")}
        if g.get("decompose") is True:
            result["decomposing"]=True
            if type(switch) is dict:
                result["provider"]=switch["to"]
            plan=s.get("decomposition_plan")
            if type(plan) is dict:
                result["planned_total"]=len(decomposition_goals(g["goal"],g["project"],plan["tasks"]))
        if goals is not None:
            order=g["order"];completed=list(order["previous"])
            if s.get("main_proof",{}).get("passed") is True:
                completed.append(order_receipt(s))
            result["order"]={"goal":order["goal"],"index":order["index"],"total":len(goals),
                             "completed":completed}
            if order["version"] in (2,3):
                result["order"]["planned"]=True
                result["order"]["objectives"]=goals
            if s["phase"]=="order_wait" and order["index"]+1<len(goals):
                result["order"]["next_goal"]=goals[order["index"]+1]
        if "routing" in g and valid_provider_grant(g):
            result["routing"]=g["routing"]["reason"]
            result["preferred_provider"]=g["routing"]["preferred"]
        if integration.enabled(g):
            result["integration"]=True
            if g["action"]==integration.REVIEW_ACTION:result["reviewed_pr_integration"]=True
            if g["action"] in integration.SOURCE_ACTIONS:result["numeric_code_integration"]=True
            if g["action"]==integration.GUARD_ACTION:result["numeric_guard_integration"]=True
            if g["action"]==integration.DATA_GUARD_ACTION:result["data_guard_integration"]=True
            if s.get("merge_readiness_recovered"):result["merge_readiness_recovered"]=True
            if s.get("context_recovery"):result["context_recovered"]=True
            correction=s.get("scope_correction",{})
            detail=s.get("scope_diagnostic",correction.get("detail"))
            if detail in integration.SOURCE_CORRECTION_HINTS:result["scope_diagnostic"]=detail
            if correction:result["scope_correction"]=True
            if s.get("scope_resume"):result["test_contract_recovered"]=True
            if type(s.get("merged_sha")) is str and profile.PROJECT_SHA.fullmatch(s["merged_sha"]):
                result["merged_sha"]=s["merged_sha"]
            if s.get("pre_retry"):result["pr_ci_retry"]=True
            if s.get("main_retry"):result["main_ci_retry"]=True
            if s.get("main_ci_recovery"):result["main_ci_recovered"]=True
            main=s.get("main_proof",{})
            if type(main.get("run")) is int and main["run"]>0:
                result["main_run"]=main["run"];result["main_ci_passed"]=main.get("passed") is True
            rollback=s.get("rollback_delivery",{})
            if type(rollback.get("pr")) is int and rollback["pr"]>0 and rollback.get("step")=="draft":
                result["rollback_pr"]=rollback["pr"]
            if s.get("merge_intent") and not s.get("merged_sha"):
                result["merge_uncertain"]=True
        if g.get("provider")=="work":
            result["work_proposals"]=len(s.get("work_receipts",[]))
            w=s.get("work_transport",{})
            if type(w.get("pr")) is int and 1<=w["pr"]<=9999999:
                result["work_pr"]=w["pr"]
        if s.get("test_rejection"):
            result["test_correction"]=True
        if s.get("repair_history"):
            result["repairs"]=len(s["repair_history"])
        d=s.get("delivery",{})
        if type(d.get("pr")) is int and 1<=d["pr"]<=9999999:
            result["pr"]=d["pr"]
        proof=s.get("proof",{})
        if type(proof.get("run")) is int and proof["run"]>0:
            result["run"]=proof["run"];result["ci_passed"]=proof.get("passed") is True
        if d.get("step") in ("branch_intent","pr_intent") or s.get("pending_delivery",{}).get("step") in ("revision_intent","ci"):
            result["delivery_uncertain"]=True
        return result
    except (KeyError,ValueError,TypeError,AttributeError):return None
