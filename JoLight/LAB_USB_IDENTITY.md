<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Passive USB-DMX adapter identity

The existing opt-in laboratory preflight can now recognize an FTDI FT232 USB
UART from its Linux device descriptors even when QLC+ owns the device through
libusb and no `/dev/ttyUSB*` entry is present. It reads only USB metadata under
`/sys/bus/usb/devices`: exact VID/PID `0403:6001` and the explicitly selected
serial number. It does not open the USB or serial device, send DMX/Art-Net,
load a plugin or prove output ownership, electrical isolation or BLACKOUT.

The existing PySerial descriptor-list fallback is available outside Linux or
when the sysfs descriptor root is absent. If the root is present, a missing,
duplicate, malformed or unreadable identity is not overridden with stale port
metadata. Only kernel USB topology links are allowed in the system tree;
descriptor files are bounded, regular and not symlinks. The public status
contains no serial number or private device path. A serial is not a
cryptographic attestation.

Use the existing explicit local preflight UI/CLI and locally verified serial
selection. This module does not run on import. The existing preflight's
separate bridge, local authorization, channel safety and physical readiness
checks remain in force; passive presence is not permission to start a show.
The original `lab_qlc_process_inventory` remains a separate read-only
process/ownership observation.

The regression tests use generated descriptor copies exclusively, not real
hardware:

```sh
python -m unittest discover -s tests -p test_usb_sysfs_identity.py
```
