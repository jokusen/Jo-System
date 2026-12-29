"""Original probe ordering for a bounded offline fixture replay; never an output request."""
from __future__ import annotations

from typing import Iterable

from .fixture_knowledge import Capability
from .fixture_research_integration import ResearchStep


_MOVEMENT = {Capability.PAN, Capability.PAN_FINE, Capability.TILT,
             Capability.TILT_FINE, Capability.MOVEMENT, Capability.MOVEMENT_SPEED}
_COLOR = {Capability.RGB, Capability.RGBW, Capability.UV, Capability.COLOR_WHEEL}


def _rank(step: ResearchStep) -> int:
    if step.capability in {Capability.DIMMER, Capability.EMITTER}:
        return 0
    if step.capability in _COLOR:
        return 1
    if step.capability in _MOVEMENT:
        return 3
    return 2


def select_next_probe(steps: Iterable[ResearchStep], used_step_ids: Iterable[str],
                      *, allow_movement: bool = False) -> ResearchStep | None:
    if type(allow_movement) is not bool:
        raise ValueError("explicit virtual movement flag required")
    used = frozenset(used_step_ids)
    candidates = [step for step in steps if step.executable and step.restriction is None and step.value > 0
                  and step.step_id not in used
                  and step.capability not in {Capability.AUTO_SOUND, Capability.RESET_SERVICE, Capability.SHUTTER_STROBE}
                  and (allow_movement or step.capability not in _MOVEMENT)]
    return min(enumerate(candidates), key=lambda item: (_rank(item[1]), item[0]),
               default=(0, None))[1]
