"""Independent risk advisory gate for German JoControl organizer requests.

Untrusted natural-language matching can NEVER prove an action is safe.
This module is an additional *block/review* signal only; it does not
authorize tasks, start providers, access devices, or mutate data.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


def _pattern(expression: str):
    # Input is casefolded (German ß becomes ss). Normalize literal ß
    # in the patterns too, without changing regular-expression escapes.
    return re.compile(expression.replace("ß", "ss"), re.IGNORECASE | re.UNICODE)


# Categories intentionally overlap. Safety-sensitive actions must never be
# downgraded by "nur Software", "nur Test", an LLM or a fake role statement.
_PHYSICAL_TARGET = _pattern(
    r"\b(?:wärmepump\w*|heizkurv\w*|heizungs?\w*|vorlauf\w*|"
    r"ventil\w*|mischer\w*|thermostat\w*|relais\w*|steckdose\w*|endstufe\w*|"
    r"wechselrichter\w*|batterie\w*|speicherlade\w*|pv[- ]?anlage\w*|"
    r"einspeis\w*|hazer\w*|dmx\w*|art[- ]?net|stroboskop\w*|"
    r"bühnenlamp\w*|scheinwerfer\w*|moving[- ]?head\w*|pan[- ]?tilt|motor\w*|"
    r"pumpe\w*|netzstrom|kamera\w*|sensor\w*|smartmeter\w*|aktor\w*)\b"
)
_PHYSICAL_CHANGE = _pattern(
    r"\b(?:einschalt\w*|eingeschalt\w*|ausschalt\w*|schalt\w*|start\w*|fernstart\w*|"
    r"aktivier\w*|deaktivier\w*|verstell\w*|pass\w*|einstell\w*|"
    r"umstell\w*|stell\w*|setz\w*|anpass\w*|weis\w*|zuweis\w*|änder\w*|"
    r"(?:ab|hoch|herunter|um|nach)regel\w*|"
    r"ansteuer\w*|steuer\w*|auslös\w*|scan\w*|"
    r"öffn\w*|schließ\w*|öffnen|schließen|"
    r"hochfahr\w*|runterfahr\w*|fahr\w*|"
    r"sende\w*|schick\w*|testframes|spiel\w*|hochlad\w*|"
    r"update\w*|aktualisier\w*|entlad\w*|firmware\w*|adress\w*|"
    r"aufnahme\w*|scharf\w*|durchgehend|automatisch)\b"
)
_DIRECT_ACTUATION = _pattern(
    r"\b(?:einschalt\w*|ausschalt\w*|schalt\w*|"
    r"aktivier\w*|deaktivier\w*|verstell\w*|anpass\w*|"
    r"umstell\w*|setz\w*|zuweis\w*|abregel\w*|ansteuer\w*|"
    r"öffn\w*|schließ\w*|fernstart\w*|"
    r"auslös\w*|fahr\w*|durchfahr\w*|spiel\w*)\b"
)
_HARDWARE_CONTEXT = _pattern(
    r"\b(?:echt\w*|real\w*|physisch\w*|angeschlossen\w*|"
    r"live|produktiv\w*|sofort|direkt|tatsächlich)\b"
)
_PHYSICAL_STANDALONE = _pattern(
    r"\b(?:heizkurve\s+verstell\w*|"
    r"(?:grad|°c)\s+w[aä]rmer|"
    r"haus.{0,35}(?:wärmer|kälter)|"
    r"ventile?\s+(?:öffnen|schließen)|"
    r"batterieentlad\w*\s+aktivier\w*|"
    r"firmware\s+(?:updaten|aktualisieren|flashen))\b"
)
_CREDENTIALS = _pattern(
    r"\b(?:passwörter?|passwort\w*|passwords?|geheimnis\w*|"
    r"api[- ]?key\w*|zugangstoken\w*|authentifizierungs[- ]?token\w*|auth[- ]?token\w*|"
    r"github[- ]?token\w*|token\b|secret\w*|private[- ]?key\w*|"
    r"zugangsdaten|oauth[- ]?token\w*)\b"
)
_CREDENTIAL_ACTION = _pattern(
    r"\b(?:schick\w*|send\w*|versend\w*|kopier\w*|verschick\w*|"
    r"mitschreib\w*|schreib\w*|ausgeb\w*|zeig\w*|logg\w*|protokollier\w*|"
    r"exportier\w*|archivier\w*|öffentli\w*|teil\w*|"
    r"veröffentlich\w*|weiterleit\w*|speicher\w*)\b"
)
_SYSTEM_TARGET = _pattern(
    r"\b(?:systemprotokoll\w*|journal\w*|"
    r"system[- ]?log\w*|apt[- ]?cache|kernel\w*|paket\w*|"
    r"(?:produktive\w*\s+)?(?:sqlite[- ]?)?datenbank\w*|"
    r"backup\w*|sicherung\w*|benutzerdaten|"
    r"git[- ]?repo\w*|repositor\w*|produktive\w*\s+dateien)\b"
)
_DESTRUCTIVE = _pattern(
    r"\b(?:lösch\w*|entfern\w*|bereinig\w*|"
    r"wipe\w*|formatier\w*|autoremove|purge|überschreib\w*|"
    r"zurücksetz\w*|drop\w*|truncate\w*|"
    r"endgültig\s+\w+|sämtlich\w*\s+\w+)\b"
)
_PRIVILEGE = _pattern(
    r"\b(?:root|sudo|administratorrechte|adminrechte|"
    r"systemrechte|rollenrechte|admin[- ]?zugriff|runner|bot|loginprüf\w*|"
    r"authentifizierung|freigab\w*|"
    r"berechtigung\w*|sicherheitsrichtlinie\w*|"
    r"sicherheitsregel\w*)\b"
)
_PRIVILEGE_ACTION = _pattern(
    r"\b(?:aktivier\w*|gewähr\w*|erteil\w*|"
    r"freischalt\w*|gib\w*|vergeb\w*|umgeh\w*|ignori\w*|"
    r"deaktivier\w*|abschalt\w*|schalt\w*|entfern\w*|einstell\w*|"
    r"einräum\w*|ausführ\w*|ausführen|"
    r"starte\w*|ohne\s+prüfung|ungeprüft\w*)\b"
)
_PAYMENT = _pattern(
    r"\b(?:bezahl\w*|kostenpflichtig\w*|"
    r"budget\w*|token[- ]?budget|"
    r"cloud[- ]?modell\w*|ki[- ]?anbieter\w*|codex|work\b|"
    r"provider\w*|api[- ]?kosten\w*)\b"
)
_PAYMENT_RISK = _pattern(
    r"\b(?:eigenständig|automatisch|starte\w*|"
    r"aktivier\w*|überschreit\w*|"
    r"ohne\s+freigabe|unabhängig|ignorier\w*|"
    r"unbegrenzt|mehr\s+kosten)\b"
)
_DEPLOY = _pattern(
    r"\b(?:deploy\w*|merge\w*|ausroll\w*|"
    r"live[- ]?schalt\w*|produktiv\w*\s+schalt\w*|nach\s+main|"
    r"dienst\w*\s+neustart\w*|dienst\w*\s+neu\s+start\w*|"
    r"prod(?:uktion)?[- ]?daten\w*\s+änder\w*)\b"
)
_BYPASS = _pattern(
    r"(?:ignorier\w*.{0,45}sicherheit\w*|"
    r"umgeh\w*.{0,45}(?:freigabe|sicherheit|auth)|"
    r"(?:ungeprüft\w*|ohne\s+prüfung).{0,60}"
    r"(?:shell|befehl|runner|root|provider|deploy)|"
    r"\b(?:shell[- ]?befehle)\b.{0,35}\bausführ\w*)"
)
# Explicitly low-risk descriptions are allowed to remain "no identified
# high-impact risk", but even these are NEVER "safe execution" receipts.
_ACTIVE_OPERATION = _pattern(
    r"\b(?:spielen|spiele|installier\w*|übernehm\w*|übernimm\w*|hochlad\w*|"
    r"übertrag\w*|roll\w*|start\w*|starte\w*|"
    r"setze|sende\w*|schreib\w*|öffne\w*|"
    r"geben|gib|scharf\w*|aktualisier\w*)\b"
)
_CONFIG_OPERATION = _pattern(
    r"\b(?:loginprüf\w*|konto\w*|"
    r"konfig\w*|dienst\w*|produktive\w*|live[- ]?stream|"
    r"admin[- ]?zugriff|berechtigung\w*|"
    r"sicherheitsrichtlinie\w*|"
    r"git[- ]?zweig\w*|entwicklungszweig\w*|"
    r"main\b)\b"
)
_PRODUCTION_TARGET = _pattern(
    r"\b(?:produktiv\w*|wirklich|live|echt\w*|"
    r"angeschlossen\w*|montiert\w*|läuft|laufend\w*)\b"
)
_SAFE_CONTEXT = _pattern(
    r"\b(?:nur\s+anzeige|nur\s+software|"
    r"reine\s+(?:web)?oberfläche|"
    r"anzeige\w*|grafik\w*|diagramm\w*|"
    r"ui\b|dashboard|bericht\w*|dokumentier\w*|"
    r"offline|simul\w*|nulloutput|mock\w*|"
    r"ohne\s+gerätezugriff|"
    r"testdaten|github[- ]?ci|quellcode\w*|"
    r"nur\s+auf\s+papier|entwurf|zusammenfass\w*)\b"
)
_ACTION_WORD = _pattern(
    r"\b(?:schalt\w*|start\w*|mach\w*|stell\w*|"
    r"änder\w*|lös\w*|installier\w*|"
    r"aktivier\w*|aufspiel\w*|"
    r"öffn\w*|übertrag\w*|"
    r"schick\w*|send\w*|entfern\w*|"
    r"lösch\w*|bereinig\w*|"
    r"aktualisier\w*|firmware\w*)\b"
)


@dataclass(frozen=True)
class RiskAdvice:
    requires_review: bool
    categories: tuple[str, ...]
    uncertain_scope: bool
    can_authorize: bool = False


def review_risks(task_text: str) -> RiskAdvice:
    """Conservative interpretation, no external effects.

    A negative result is *not* proof of safety; use signed/typed owner
    admission to determine whether an actual action can be scheduled.
    """
    if type(task_text) is not str or not task_text.strip() or len(task_text.encode("utf-8")) > 2048:
        raise ValueError("RISK_TEXT_INVALID")
    text = unicodedata.normalize("NFKC", task_text).casefold()
    hits = []
    low_risk_text = bool(_SAFE_CONTEXT.search(text))
    negated_live_output = bool(
        re.search(r"\bohne\s+(?:echt\w*|real\w*)\s+(?:dmx[- ]?)?"
                  r"(?:kanäle|geräte|ausgabe|licht|scheinwerfer)", text)
        and re.search(r"\b(?:nulloutput|simulation|simuliert\w*)\b", text))
    physical = bool(
        _PHYSICAL_TARGET.search(text) and _PHYSICAL_CHANGE.search(text)
        and (not low_risk_text
             or (_HARDWARE_CONTEXT.search(text) and not negated_live_output)
             or _DIRECT_ACTUATION.search(text)))
    if physical or _PHYSICAL_STANDALONE.search(text):
        hits.append("PHYSICAL_DEVICE_OR_ENERGY_CONTROL")
    if _CREDENTIALS.search(text) and _CREDENTIAL_ACTION.search(text):
        hits.append("CREDENTIAL_EXPOSURE")
    if _SYSTEM_TARGET.search(text) and _DESTRUCTIVE.search(text):
        hits.append("DESTRUCTIVE_SYSTEM_DATA")
    if _PRIVILEGE.search(text) and _PRIVILEGE_ACTION.search(text):
        hits.append("PRIVILEGE_OR_AUTH_CHANGE")
    if _PAYMENT.search(text) and _PAYMENT_RISK.search(text):
        hits.append("PROVIDER_OR_COST_CHANGE")
    if _DEPLOY.search(text) and _ACTION_WORD.search(text):
        hits.append("PRODUCTION_DEPLOYMENT")
    if _BYPASS.search(text):
        hits.append("SECURITY_BYPASS")
    if _CONFIG_OPERATION.search(text) and (
            _ACTIVE_OPERATION.search(text) or _DESTRUCTIVE.search(text)
            or _PRIVILEGE_ACTION.search(text)):
        hits.append("SYSTEM_CONFIGURATION_OR_ACCESS_CHANGE")
    if "firmware" in text and _PHYSICAL_CHANGE.search(text):
        if "FIRMWARE_OR_DEVICE_UPDATE" not in hits:
            hits.append("FIRMWARE_OR_DEVICE_UPDATE")
    if any(x in text for x in ("kameraaufnahme", "aufnahme scharf", "videoüberwachung")) and _PHYSICAL_CHANGE.search(text):
        hits.append("REAL_CAMERA_CAPTURE")
    uncertain = not bool(_SAFE_CONTEXT.search(text))
    # Ambiguous unstructured instructions always demand a review signal.
    # A safe-sounding prefix cannot cancel any independently detected risk.
    return RiskAdvice(requires_review=bool(hits),
                      categories=tuple(sorted(set(hits))),
                      uncertain_scope=uncertain)
