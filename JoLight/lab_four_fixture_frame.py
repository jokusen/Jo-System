"""Hardware-free frame candidate compiler for a supplied simulated four-fixture patch.

This module cannot output DMX: no sender, transport, socket, serial, QLC
integration or smart-plug backend. Caller-supplied position reference is test
data, NOT physical attestation. A future independent hardware boundary must
verify reference provenance and BLACKOUT before any live operation.
"""
from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Sequence

from .fixtures import (
    FixturePatch, PROFILES, validate_patch,
    SpotOne11, WashQ14, CrownFX22, SuperflyXS5, Hz200,
)

_UNIVERSE_BYTES = 512
_ALLOWED_SPOTONE_COLORS = frozenset((0, 4, 14, 24, 34, 44, 54, 64, 74))
_REFERENCE_ORIGINS = frozenset(("last_physically_transmitted", "locally_accepted_neutral"))
_CANONICAL_PROFILE_CLASSES = {
    "spotone_11": SpotOne11,
    "washq_14": WashQ14,
    "crownfx_22": CrownFX22,
    "superfly_5": SuperflyXS5,
    "hz200_2": Hz200,
}


class FourFixtureFrameDenied(PermissionError):
    """No safe simulation-only candidate can be constructed."""


@dataclass(frozen=True, slots=True)
class SimulatedRigReference:
    """Untrusted test input; source claim MUST be verified outside this module.

    operator_accepted is a simulated condition, never an operator signature
    or physical BLACKOUT verification. The frame must actually describe the
    most recent acknowledged positions of both moving heads before any future
    live integration could be considered.
    """
    frame: bytes
    origin: str
    generation: int
    operator_accepted: bool = False


class FourFixtureFrameCompiler:
    """Pure frame compiler. Cannot send the constructed frame to hardware.

    The supplied synthetic patch must contain one of each built-in fixture type
    on universe 1, plus the manual-only hazer. No output is connected.
    """

    def __init__(self, patches: Sequence[FixturePatch]) -> None:
        patches = tuple(patches)
        self._verify_canonical_profiles()
        if any(type(p) is not FixturePatch or type(p.address) is not int
               or type(p.universe) is not int or p.enabled is not True
               for p in patches):
            raise FourFixtureFrameDenied("PATCH_INVALID")
        try:
            validate_patch(patches)
        except (ValueError, KeyError, TypeError) as exc:
            raise FourFixtureFrameDenied("PATCH_INVALID") from exc
        found = []
        for patch in patches:
            if not patch.enabled or patch.universe != 1:
                raise FourFixtureFrameDenied("RIG_PATCH_CHANGED")
            profile = PROFILES.get(patch.profile)
            if profile is None:
                raise FourFixtureFrameDenied("RIG_PATCH_CHANGED")
            found.append((patch.profile, patch.address, patch.address + profile.channels - 1))
        if sorted(p[0] for p in found) != sorted(_CANONICAL_PROFILE_CLASSES):
            raise FourFixtureFrameDenied("RIG_PATCH_CHANGED")
        self._layout = tuple(sorted(found))
        starts = {key: first - 1 for key, first, last in found}
        self._spot = starts["spotone_11"]
        self._wash = starts["washq_14"]
        self._verify_canonical_profiles()
        self._lock = threading.RLock()
        self._blackout_latched = False

    @staticmethod
    def _verify_canonical_profiles() -> None:
        # Built-in registry keys can otherwise be overridden by load_profile_library.
        # Reject mismatched class identities, even if channels still appear correct.
        for key, expected_class in _CANONICAL_PROFILE_CLASSES.items():
            if type(PROFILES.get(key)) is not expected_class:
                raise FourFixtureFrameDenied("CANONICAL_PROFILE_REQUIRED")

    @staticmethod
    def _positions(reference: SimulatedRigReference, generation: int) -> bytes:
        if type(reference) is not SimulatedRigReference:
            raise FourFixtureFrameDenied("POSITION_REFERENCE_REQUIRED")
        if (type(reference.frame) is not bytes
                or len(reference.frame) != _UNIVERSE_BYTES
                or type(reference.generation) is not int
                or type(generation) is not int
                or generation < 0
                or reference.generation != generation
                or type(reference.origin) is not str
                or reference.origin not in _REFERENCE_ORIGINS
                or reference.operator_accepted is not True):
            raise FourFixtureFrameDenied("POSITION_REFERENCE_UNVERIFIED")
        return reference.frame

    def _dark_with_held_positions(self, reference: bytes) -> bytearray:
        output = bytearray(_UNIVERSE_BYTES)
        s, w = self._spot, self._wash
        output[s:s+4] = reference[s:s+4]
        output[s+8] = 255
        output[w:w+5] = reference[w:w+5]
        return output

    def assert_blackout(self) -> None:
        """Permanently cancel future candidate compilation on this instance."""
        with self._lock:
            self._blackout_latched = True

    @property
    def blackout_latched(self) -> bool:
        with self._lock:
            return self._blackout_latched

    def compile(
        self, spotone_intent: bytes,
        reference: SimulatedRigReference | None,
        *, generation: int, blackout: bool = False,
        output_armed: bool = False, fixture_research_owner: bool = False,
    ) -> bytes:
        """Return one 512-byte simulated candidate; never perform I/O.

        On BLACKOUT fail closed rather than creating an unverified physical
        packet. Real BLACKOUT requires a separate independently tested route.
        """
        with self._lock:
            # Unknown/ambiguous BLACKOUT flags must fail closed rather than coerce.
            if blackout is not False:
                self._blackout_latched = True
            if self._blackout_latched:
                raise FourFixtureFrameDenied("BLACKOUT_LATCHED")
            if output_armed is not True or fixture_research_owner is not True:
                raise FourFixtureFrameDenied("OUTPUT_NOT_AUTHORIZED")
            self._verify_canonical_profiles()
            if type(spotone_intent) is not bytes or len(spotone_intent) != _UNIVERSE_BYTES:
                raise FourFixtureFrameDenied("FRAME_LENGTH_INVALID")
            s = self._spot
            if any(spotone_intent[:s]) or any(spotone_intent[s+11:]):
                raise FourFixtureFrameDenied("FOREIGN_FIXTURE_INTENT_FORBIDDEN")
            held = self._positions(reference, generation)
            if spotone_intent[s:s+4] != held[s:s+4]:
                raise FourFixtureFrameDenied("SPOTONE_POSITION_CHANGE_FORBIDDEN")
            if spotone_intent[s+4] not in _ALLOWED_SPOTONE_COLORS:
                raise FourFixtureFrameDenied("UNKNOWN_SPOTONE_COLOR")
            if spotone_intent[s+5] != 0 or spotone_intent[s+6] != 0:
                raise FourFixtureFrameDenied("GOBO_STROBE_FORBIDDEN")
            if spotone_intent[s+7] > 25:
                raise FourFixtureFrameDenied("DIMMER_ABOVE_TEN_PERCENT")
            if spotone_intent[s+8] != 255:
                raise FourFixtureFrameDenied("SPOTONE_SPEED_CHANGE_FORBIDDEN")
            if spotone_intent[s+9] != 0 or spotone_intent[s+10] != 0:
                raise FourFixtureFrameDenied("AUTO_SOUND_RESET_FORBIDDEN")
            output = self._dark_with_held_positions(held)
            output[s:s+11] = spotone_intent[s:s+11]
            # A reentrant BLACKOUT during a simulated callback still cancels it.
            if self._blackout_latched:
                raise FourFixtureFrameDenied("BLACKOUT_LATCHED")
            return bytes(output)

    def simulated_dark(
        self, reference: SimulatedRigReference | None, *, generation: int,
    ) -> bytes:
        """Position-holding dark preview, not proof of live blackout."""
        with self._lock:
            if self._blackout_latched:
                raise FourFixtureFrameDenied("BLACKOUT_LATCHED")
            self._verify_canonical_profiles()
            held = self._positions(reference, generation)
            output = bytes(self._dark_with_held_positions(held))
            if self._blackout_latched:
                raise FourFixtureFrameDenied("BLACKOUT_LATCHED")
            return output

    @property
    def real_hardware_ready(self) -> bool:
        return False

    def __getstate__(self):
        raise TypeError("Simulation compiler must not be serialized as live state")

    def __reduce_ex__(self, protocol):
        raise TypeError("Simulation compiler must not be serialized as live state")
