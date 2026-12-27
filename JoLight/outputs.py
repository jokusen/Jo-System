from __future__ import annotations
from typing import Protocol, runtime_checkable


@runtime_checkable
class OutputBackend(Protocol):
    """Minimal frame contract used by the lighting engine."""
    def send(self, dmx: bytes | bytearray) -> None: ...


def frame_bytes(dmx: bytes | bytearray) -> bytes:
    if type(dmx) not in (bytes, bytearray):
        raise TypeError("DMX frame must be bytes or bytearray")
    if len(dmx) > 512:
        raise ValueError("DMX frame exceeds 512 channels")
    return bytes(dmx)


class NullOutput:
    """Useful for tests and previews without physical output."""
    def __init__(self):
        self.last = bytes(512)

    def send(self, dmx: bytes | bytearray) -> None:
        self.last = frame_bytes(dmx)
