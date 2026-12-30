# SPDX-License-Identifier: EUPL-1.2
# Previous published MIT revision remains available under its original terms.
# Copyright (c) 2026 jokusen; prior revision: LICENSES/MIT.txt.
"""USB descriptor-only DMX cable candidate inventory.

Never opens a USB or serial device, sends DMX/Art-Net, or approves a live test.
On Linux, sysfs identifies FTDI devices even when QLC+ has claimed them via
libusb and no /dev/ttyUSB* device node exists.
"""
from __future__ import annotations

from pathlib import Path
import os
import stat
import sys
from typing import Callable, Iterable

from .test_services import ServiceHealth


def _descriptor(entry: Path, name: str) -> str:
    # sysfs attributes are regular descriptor files. Never open a serial
    # device or read an unbounded special file, even in an injected fixture.
    if entry.joinpath(name).is_symlink():
        raise ValueError("USB_DESCRIPTOR_LINK")
    fd = os.open(entry / name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("USB_DESCRIPTOR_TYPE")
        raw = stream.read(257)
        if len(raw) > 256:
            raise ValueError("USB_DESCRIPTOR_SIZE")
    return raw.decode("ascii").strip()


def _sysfs_matches(expected_serial: str, root: Path) -> int | None:
    """Count exact USB identities; None means the descriptor root is absent."""
    root = Path(root)
    if root.is_symlink():
        raise ValueError("USB_SYSFS_LINK")
    try:
        entries = root.iterdir()
        first = next(entries, None)
    except FileNotFoundError:
        return None
    if first is None:
        return 0
    from itertools import chain
    count = 0
    for i, entry in enumerate(chain((first,), entries)):
        if i >= 4096:
            raise ValueError("USB_DESCRIPTOR_LIMIT")
        # Linux's /sys/bus/usb/devices entries are kernel-created links into
        # /sys/devices. A private injected root must not escape its copies.
        if entry.is_symlink():
            if root != Path("/sys/bus/usb/devices") or Path("/sys/devices") not in entry.resolve(strict=True).parents:
                raise ValueError("USB_DESCRIPTOR_LINK")
        try:
            vendor = _descriptor(entry, "idVendor").lower()
        except FileNotFoundError:
            continue  # USB interface entries have no device descriptor
        if vendor != "0403":
            continue
        product = _descriptor(entry, "idProduct").lower()
        if product != "6001":
            continue
        serial = _descriptor(entry, "serial")
        if not serial or len(serial) > 128:
            raise ValueError("USB_SERIAL_UNAVAILABLE")
        if serial == expected_serial:
            count += 1
    return count


def _unverified() -> ServiceHealth:
    return ServiceHealth(
        "local_dmx_usb_candidate", "DMX_USB_CANDIDATE_UNVERIFIED", False,
        {"verification": "failed", "serial_port_opened": False},
    )


def _present(verification: str) -> ServiceHealth:
    return ServiceHealth(
        "local_dmx_usb_candidate", "FTDI_UART_CANDIDATE_PRESENT", True,
        {"verification": verification,
         "vid": "0403", "pid": "6001",
         "serial_port_opened": False,
         "dmx_bridge_proven": False,
         "blackout_proven": False,
         "output_owner_proven": False},
    )


def inspect_passive_dmx_usb(
    expected_serial: str | None,
    *,
    ports_provider: Callable[[], Iterable[object]] | None = None,
    sysfs_root: Path | None = None,
) -> ServiceHealth:
    """Identify exactly one FTDI adapter by VID/PID/serial without opening it.

    Production Linux prefers sysfs so QLC+ libusb ownership does not hide the
    FT232R. The PySerial descriptor fallback serves systems without sysfs.
    Injected test providers remain isolated from the host by default.
    """
    if (type(expected_serial) is not str or not expected_serial
            or expected_serial != expected_serial.strip()
            or len(expected_serial) > 128):
        return ServiceHealth(
            "local_dmx_usb_candidate", "DMX_USB_EXPECTED_SERIAL_REQUIRED", False,
            {"verification": "not_performed"},
        )

    if sysfs_root is not None or (ports_provider is None and sys.platform.startswith("linux")):
        root = sysfs_root if sysfs_root is not None else Path("/sys/bus/usb/devices")
        try:
            matched = _sysfs_matches(expected_serial, root)
        except (ValueError, TypeError, OSError, UnicodeError):
            return _unverified()
        if matched is not None:
            # A present descriptor view is authoritative for this inspection.
            # A zero or duplicate match is not rescued by stale port metadata.
            return _present("passive_usb_sysfs_only") if matched == 1 else _unverified()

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
        return _unverified()

    return _present("passive_usb_descriptor_only")
