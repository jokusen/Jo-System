from __future__ import annotations

import time

from .fixtures import PROFILES
from .output_ownership import OutputOwner


_REFERENCE_SETTLE_SECONDS = 0.12
_REFERENCE_MOVEMENT_SETTLE_SECONDS = 0.75


class EngineResearchProbeOutput:
    """Explicit fixture-research adapter for the engine safety gates."""

    def __init__(self, engine, patch, *, owner=None,
                 mechanical_clearance_confirmed=False,
                 patch_fingerprint=None, route=None, settle_seconds=None):
        if type(mechanical_clearance_confirmed) is not bool:
            raise PermissionError("Mechanische Freigabe muss explizit boolesch sein")
        profile = PROFILES[patch.profile]
        if ({"haze", "fan"} & set(profile.capabilities)
                or any(str(channel.kind).lower() in {"haze", "fan"} for channel in getattr(profile, "mapping", ()))):
            raise PermissionError("Nebel und Lüfter bleiben ausschließlich manuell bedienbar")
        self.engine = engine
        self.patch = patch
        self.mechanical_clearance_confirmed = mechanical_clearance_confirmed
        self.patch_fingerprint = patch_fingerprint
        self.route = route
        self.owner = owner if owner is not None else object()
        self._released = False
        self.settle_seconds = settle_seconds
        self._last_probe_had_movement = False
        self.engine.acquire_test_override(self.owner)

    def _validate_binding(self):
        if self._released:
            raise RuntimeError("DMX-Testausgabe dieser Sitzung wurde beendet")
        current_owner = getattr(self.engine, "_test_override_owner", self.owner)
        output_owner = getattr(self.engine, "output_owner", OutputOwner.AUTONOMOUS_TEST)
        if (current_owner is not self.owner
                or output_owner is not OutputOwner.AUTONOMOUS_TEST):
            self._released = True
            raise RuntimeError("DMX-Testfreigabe dieser Sitzung wurde widerrufen")
        if (self.patch_fingerprint is not None
                and self.engine.patch_fingerprint() != self.patch_fingerprint):
            raise RuntimeError("Live-Patch wurde geändert; Lernlauf erneut vorbereiten")
        if self.route is not None:
            current_route = (self.engine.sender.target_ip, self.engine.sender.port,
                             self.engine.sender.universe)
            if current_route != self.route:
                raise RuntimeError("Art-Net-Ziel wurde geändert; reale Freigabe ist widerrufen")

    def _wait_for_settle(self, delay: float, *, phase: str) -> None:
        deadline = time.monotonic() + max(0.0, float(delay))
        while True:
            self._validate_binding()
            if getattr(self.engine.state, "blackout", False) or not self.engine.state.output_enabled:
                raise RuntimeError(f"{phase} durch BLACKOUT/Ausgabe AUS abgebrochen")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.02, remaining))

    def apply_probe(self, state):
        self._validate_binding()
        if not self.engine.state.output_enabled:
            raise PermissionError("DMX-Ausgabe ist nicht ausdrücklich eingeschaltet")
        if getattr(self.engine.state, "blackout", False):
            raise PermissionError("Fixture-Forschung ist während BLACKOUT gesperrt")
        if self.engine.state.show_active or self.engine.show_stop_transition_active:
            raise PermissionError("Die normale Show muss vor der Fixture-Forschung vollständig gestoppt sein")
        if (not self.engine.has_transmitted_reference
                and not self.mechanical_clearance_confirmed):
            raise PermissionError(
                "Keine übertragene Pan/Tilt-Referenz; mechanische Freigabe erforderlich")
        profile = PROFILES[self.patch.profile]
        dark = self.engine.safe_dark_frame()
        start = self.patch.address - 1
        values = list(dark[start:start + profile.channels])
        for channel, value in state.items():
            channel = int(channel)
            if channel < 1 or channel > profile.channels:
                raise ValueError("Probe-Kanal liegt außerhalb des Fixture-Profils")
            values[channel - 1] = max(0, min(255, int(value)))
        frame = self.engine.fixture_research_frame(
            self.patch.name, values, lab_authorized=True,
            allow_position_takeover=self.mechanical_clearance_confirmed)
        generation = self.engine.set_test_override(frame, owner=self.owner)
        self.engine.wait_for_test_override_transmission(generation, timeout=1.0)
        if hasattr(profile, "mapping"):
            movement_kinds = {"pan","pan_fine","tilt","tilt_fine","move_speed_slowfast","move_speed_fastslow"}
            movement_channels = {int(channel.number) for channel in profile.mapping
                                 if str(channel.kind).lower() in movement_kinds}
        elif profile.key in {"spotone_11","washq_14"}:
            movement_channels = {1,2,3,4}
        elif profile.key == "superfly_5":
            movement_channels = {4}
        else:
            movement_channels = set()
        movement = any(int(channel) in movement_channels for channel in state)
        self._last_probe_had_movement = movement
        delay = self.settle_seconds
        if delay is None:
            delay = _REFERENCE_MOVEMENT_SETTLE_SECONDS if movement else _REFERENCE_SETTLE_SECONDS
        self._wait_for_settle(delay, phase="Fixture-Settling")

    def safe_dark(self, state):
        if not self._released:
            self.engine.cancel_test_override(send_dark=True, owner=self.owner)
            delay = (_REFERENCE_MOVEMENT_SETTLE_SECONDS
                     if self._last_probe_had_movement else _REFERENCE_SETTLE_SECONDS)
            self._wait_for_settle(delay, phase="Safe-Dark-Settling")
            self._last_probe_had_movement = False

    def fixture_state(self):
        profile = PROFILES[self.patch.profile]
        start = self.patch.address - 1
        frame = self.engine.last_transmitted_frame
        return ({index + 1: value for index, value in enumerate(
                 frame[start:start + profile.channels])} if frame is not None else {})

    def release(self):
        if not self._released:
            self.engine.release_test_override(self.owner, send_dark=True)
            self._released = True
