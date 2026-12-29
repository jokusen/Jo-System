"""USB descriptor-only DMX cable candidate inventory.

Does not open a serial port, create an Art-Net interface, send a DMX frame,
claim output ownership or certify the E-stop/BLACKOUT path.
"""
from __future__ import annotations

from typing import Callable, Iterable

from .test_services import ServiceHealth


def inspect_passive_dmx_usb(
    expected_serial: str | None,
    *, ports_provider: Callable[[], Iterable[object]] | None = None,
) -> ServiceHealth:
    """Recognize exactly one identified FTDI USB UART by static metadata."""
    if (type(expected_serial) is not str or not expected_serial
            or expected_serial != expected_serial.strip()
            or len(expected_serial) > 128):
        return ServiceHealth(
            "local_dmx_usb_candidate", "DMX_USB_EXPECTED_SERIAL_REQUIRED", False,
            {"verification": "not_performed"},
        )
    if ports_provider is None:
        try:
            from serial.tools import list_ports
            ports_provider = list_ports.comports
        except ImportError:
            return ServiceHealth(
                "local_dmx_usb_candidate", "DMX_USB_PORT_ENUMERATION_UNAVAILABLE", False,
                {"verification": "failed"},
            )
    try:
        # PySerial list_ports.comports() inspects descriptors; never opens a port.
        candidates = [
            p for p in ports_provider()
            if (type(getattr(p, "vid", None)) is int
                and type(getattr(p, "pid", None)) is int
                and (p.vid, p.pid) == (0x0403, 0x6001)
                and getattr(p, "serial_number", None) == expected_serial
                and isinstance(getattr(p, "device", None), str)
                and bool(p.device.strip()))
        ]
        if len(candidates) != 1:
            raise ValueError("expected one matching FTDI descriptor")
    except Exception:
        return ServiceHealth(
            "local_dmx_usb_candidate", "DMX_USB_CANDIDATE_UNVERIFIED", False,
            {"verification": "failed", "serial_port_opened": False},
        )

    return ServiceHealth(
        "local_dmx_usb_candidate", "FTDI_UART_CANDIDATE_PRESENT", True,
        {"verification": "passive_usb_descriptor_only",
         "vid": "0403", "pid": "6001",
         "serial_port_opened": False,
         "dmx_bridge_proven": False,
         "blackout_proven": False,
         "output_owner_proven": False},
    )
