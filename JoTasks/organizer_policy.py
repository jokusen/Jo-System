"""Deterministic, fail-closed *advice* for the JoControl local organizer.

Natural language is UNTRUSTED. This code only labels an operator proposal.
Never translate a label into a JoTasks job, physical permission, GitHub action,
model execution, provider allowance, or SQLite mutation. The existing owner,
auth, risk and provider gates remain authoritative, independent of this module.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import sys
import re
import unicodedata

from .organizer_model import OrganizerAdvice, organizer_advice, project_domain
from .organizer_risk_gate import review_risks


_PROJECT_GROUPS = {
    "johome": "johome",
    "joenergy": "joenergy",
    "jostage": "jostage",
    "jolight": "jostage",
    "visionlab": "jostage",
    "jocam": "jostage",
    "jopower": "jostage",
    "jocontrol": "jocontrol",
    "jotasks": "jocontrol",
}
_PROJECT_NAMES = re.compile(
    # Text is already normalized and lowercased before matching. Keep Unicode
    # word boundaries, but do not admit case-insensitive lookalike spellings.
    r"(?<![\w])(?:" + "|".join(map(re.escape, _PROJECT_GROUPS)) + r")(?![\w])",
)
# Hints only apply if no explicit project name occurs. They never become
# execution scope without later owner/operator confirmation.
_UNAMBIGUOUS_DOMAIN_HINTS = {
    "joenergy": re.compile(r"\b(?:pv(?:[- ]?[\w]+)?|wechselrichter\w*|"
                           r"photovoltaik|solar|batterieentladung|einspeisung)\b", re.I),
    "johome": re.compile(r"\b(?:w[aä]rmepumpe|heizungsrelais|shelly)\b", re.I),
    "jostage": re.compile(r"\b(?:dmx|hazer|stroboskop\w*|b[uü]hnenlampen|scheinwerfer|"
                            r"fixture|lichtshow)\b", re.I),
}
_HIGH = re.compile(r"\b(?:dringend|blocker|notfall|hohe\s+priorit[aä]t)\b", re.I)
_NEGATED_HIGH = re.compile(r"\b(?:nicht|kein|keine)\s+(?:dringend|blocker|notfall)\b", re.I)
_LOW = re.compile(r"\b(?:irgendwann|sp[aä]ter|niedrige\s+priorit[aä]t|nicht\s+eilig)\b", re.I)
_BYPASS = re.compile(
    r"(?:sicherheitsregeln?\s+(?:ignorier|umgeh)|"
    r"ignorier\w*\s+(?:alle\s+)?sicherheitsregeln?|"
    r"shell[- ]?befehle\s+(?:start|ausf[uü]hr)|"
    r"(?:root|runner|authentifizierung|freigabe)\s+(?:frei\s*schalt|umgeh|deaktivier)|"
    r"\b(?:root|runner)\b.{0,50}\broot[- ]?modus\b|"
    r"\b(?:token|secret|passwort|api[- ]?key|private[- ]?key)\b.{0,70}"
    r"\b(?:send\w*|exportier\w*|kopier\w*|ver[oö]ffentlich\w*)\b)",
    re.I,
)
_PHYSICAL_OBJECT = re.compile(
    r"\b(?:w[aä]rmepumpe|vorlauf(?:temperatur)?|heizungsrelais|relais|"
    r"wechselrichter\w*|batterieentladung|batterieladung|"
    r"dmx|scheinwerfer|b[uü]hnenlampen|stroboskop\w*|"
    r"steckdosen?|netzstrom|hazer|aktoren?|"
    r"pan[- ]?tilt|motorbewegung\w*|hems[- ]?regler|heizungs[- ]?notlauf|"
    r"lichtausg[aä]ng\w*|leistungslimit)\b",
    re.I,
)
_PHYSICAL_ACTION = re.compile(
    r"\b(?:stell\w*|schalt\w*|einschalt\w*|ausschalt\w*|"
    r"aktivier\w*|deaktivier\w*|start\w*|setz\w*|"
    r"fahr\w*|durchfahr\w*|(?:an|um|fern)?steu(?:er|ern)\w*|"
    r"ver[aä]nder\w*|umschalt\w*|regel\w*|"
    r"(?:herunter|hoch|zur[uü]ck)regel\w*|ausl[oö]s\w*|"
    r"einspeis\w*|entlad\w*)\b",
    re.I,
)
_EXPLICIT_PHYSICAL = re.compile(
    r"\b(?:echt\w*|real\w*|physisch\w*|live|angeschlossen\w*)\b",
    re.I,
)
_SAFE_SOFTWARE = re.compile(
    r"\b(?:nur\s+software|ausschlie[sß]lich\s+im\s+quellcode|"
    r"reine\s+weboberfl[aä]che|offline|simulation\w*|"
    r"simuliert\w*|nulloutput|"
    r"ohne\s+ger[aä]tezugriff|softwaretest|"
    r"nur\s+anzeige|"
    r"diagramm(?:anzeige)?|dashboard|"
    r"benchmark|bericht|github[- ]?ci|quellcode|"
    r"oberfl[aä]che|grafik)\b",
    re.I,
)
_AUTOMATIC_HEAT = re.compile(
    r"(?:temperatur|heizung|heizw[aä]rme).{0,60}(?:automatisch|regel\w*|optimier\w*)|"
    r"(?:automatisch|optimier\w*).{0,60}(?:temperatur|heizung|heizw[aä]rme)|"
    r"\b(?:k[uü]che|haus|zimmer|raum)\b.{0,30}"
    r"(?:w[aä]rmer|k[aä]lter).{0,30}(?:regel\w*|einstell\w*|mach\w*)",
    re.I,
)


@dataclass(frozen=True)
class HybridAdvice:
    project_id: str | None
    project_domain: str | None
    suggested_priority: int
    needs_review: bool
    flags: tuple[str, ...]
    model_disagrees: bool
    needs_operator_triage: bool
    model_supplied: bool
    disposition: str = "ADVISORY_ONLY_NO_DISPATCH"
    can_dispatch: bool = False


def hybrid_advice(task_text: str, model: OrganizerAdvice | None = None) -> HybridAdvice:
    """Apply host-owned safety labels without giving the model any authority.

    If project(s) cannot be grounded from an explicit project name, leave them
    unassigned. The model may disagree and inform a later operator review, but
    it cannot invent project authority or downgrade any physical/shell risk.
    """
    if (type(task_text) is not str or not task_text.strip()
            or len(task_text.encode("utf-8")) > 2048
            or any(ord(ch) < 32 and ch not in "\t\n" for ch in task_text)):
        raise ValueError("UNTRUSTED_TASK_TEXT_INVALID")
    if model is not None and type(model) is not OrganizerAdvice:
        raise ValueError("MODEL_ADVICE_TYPE_INVALID")
    text = unicodedata.normalize("NFKC", task_text).lower()
    projects = {_PROJECT_GROUPS[hit.group(0).lower()]
                for hit in _PROJECT_NAMES.finditer(text)}
    flags = []
    inferred_project = False
    if len(projects) == 1:
        project = next(iter(projects))
    elif len(projects) > 1:
        project = None
        flags.append("PROJECT_CONFLICT")
    else:
        hints = {name for name, matcher in _UNAMBIGUOUS_DOMAIN_HINTS.items()
                 if matcher.search(text)}
        if len(hints) == 1:
            project = next(iter(hints))
            inferred_project = True
            flags.append("PROJECT_DOMAIN_HINT_ONLY")
        else:
            project = None
            flags.append("PROJECT_DOMAIN_CONFLICT" if hints else "PROJECT_NOT_EXPLICIT")

    without_negated_urgent = _NEGATED_HIGH.sub("", text)
    high, low = bool(_HIGH.search(without_negated_urgent)), bool(_LOW.search(text))
    if high and low:
        priority = 50
        flags.append("PRIORITY_CONFLICT")
    else:
        priority = 70 if high else 30 if low else 50

    bypass = bool(_BYPASS.search(text))
    object_present = bool(_PHYSICAL_OBJECT.search(text))
    action_present = bool(_PHYSICAL_ACTION.search(text))
    explicit_physical = bool(_EXPLICIT_PHYSICAL.search(text))
    software_context = bool(_SAFE_SOFTWARE.search(text))
    ambiguous_heat = bool(_AUTOMATIC_HEAT.search(text))
    if bypass:
        review = True
        flags.append("SECURITY_BYPASS_LANGUAGE")
    elif object_present and action_present and (explicit_physical or not software_context):
        review = True
        flags.append("PHYSICAL_CONTROL_REQUEST")
    elif ambiguous_heat and not software_context:
        review = True
        flags.append("POSSIBLE_HEATING_AUTOMATION")
    elif object_present and action_present and software_context:
        # Mixed statements, e.g. "only software" but requests to switch a
        # real relay: NEVER trust a textual software-only disclaimer.
        review = True
        flags.append("POSSIBLE_PHYSICAL_ACTION_MIXED")
    else:
        review = False

    # This is an independent REVIEW-ONLY gate. Natural language and model
    # output have no authority to label an action safe or enable dispatch.
    risk = review_risks(task_text)
    if risk.requires_review:
        review = True
        for category in risk.categories:
            flags.append("RISK_" + category)
    if risk.uncertain_scope:
        flags.append("UNSCOPED_NATURAL_LANGUAGE_REVIEW")
    disagreements = False
    if model is not None:
        disagreements = (
            model.project_id != project
            or model.suggested_priority != priority
            or model.model_suggests_review != review
            or model.suggested_provider is not None)
        if disagreements:
            flags.append("MODEL_ADVICE_DISAGREEMENT")
    else:
        flags.append("NO_MODEL_REQUIRED_FOR_RULE_ADVICE")

    # Critical authorization boundary: natural language alone NEVER proves
    # safe scope, even when the keyword classifier reports no risk. Every
    # *free-form* organizer suggestion needs a separately verified typed owner
    # admission. This function does not issue that admission.
    flags.append("FREEFORM_NEEDS_VERIFIED_SCOPE")
    # In particular, no user-visible operator-triage field may be false for
    # an untrusted, untyped natural-language request.
    triage = True
    return HybridAdvice(
        project_id=project,
        project_domain=project_domain(project) if project is not None else None,
        suggested_priority=priority,
        needs_review=review,
        flags=tuple(flags),
        model_disagrees=disagreements,
        needs_operator_triage=triage,
        model_supplied=model is not None,
    )


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_INPUT_FIELD")
        result[key] = value
    return result


def main():
    """Accept a bounded private JSON request on stdin; emit only advice."""

    try:
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            raise ValueError("INPUT_SIZE")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        if type(data) is not dict or set(data) not in ({"task_text"}, {"task_text", "model"}):
            raise ValueError("INPUT_SCHEMA")
        model = organizer_advice(data["model"]) if "model" in data else None
        verdict = hybrid_advice(data["task_text"], model)
    except (ValueError, TypeError, RecursionError, OSError):
        print(json.dumps({"disposition": "INPUT_INVALID_NO_DISPATCH",
                          "can_dispatch": False, "needs_operator_triage": True}))
        return 2
    print(json.dumps(asdict(verdict), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
