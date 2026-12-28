"""Canonical, address-independent metadata for fixture learning."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json

from .research_hints import research_hints
from .fixtures import PROFILES
from .fixture_knowledge import FixtureIdentity

PROFILE_SEMANTICS_SCHEMA = "jolight.learning-profile-semantics/v1"

_PROFILE_IDENTITIES = {
    "spotone_11": ("Purelight", "MUVY SpotOne", "11ch"),
    "washq_14": ("Eurolite", "LED TMH-X4 Moving-Head Wash", "14ch"),
}


def learning_fixture_identity(profile_id: str, device_instance_id: str | None = None) -> FixtureIdentity:
    """Return canonical model metadata, optionally scoped to one patched unit."""
    profile = PROFILES[profile_id]
    manufacturer, model, mode = _PROFILE_IDENTITIES.get(
        profile_id, ("unknown", profile.name, f"{profile.channels}ch"))
    return FixtureIdentity(manufacturer, model, mode, profile.channels, profile_id,
                           device_instance_id)


def learning_profile_fingerprint(profile_id: str) -> str:
    """Hash every learning-relevant semantic, never name/address placement."""
    profile = PROFILES[profile_id]
    payload = {
        "schema": PROFILE_SEMANTICS_SCHEMA,
        "profile_id": profile_id,
        "channels": profile.channels,
        "capabilities": sorted(profile.capabilities),
        "research_hints": [asdict(item) for item in research_hints(
            profile_id, profile.channels)],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(encoded.encode()).hexdigest()
