# SPDX-License-Identifier: EUPL-1.2
"""Synthetic descriptor copies only; never inspect a real USB device."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from JoLight.lab_passive_dmx_usb import inspect_passive_dmx_usb

def port(*,serial="FTDI-EXPECTED",vid=0x0403,pid=0x6001,device="/dev/ttyUSB0"):
    return SimpleNamespace(serial_number=serial,vid=vid,pid=pid,device=device)

class UsbSysfsTests(unittest.TestCase):
    def test_sysfs_only_identity_found_while_qlc_has_usb_open(self):
        # The FT232R can disappear from /dev/ttyUSB* while libusb owns it.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / '7-2'
            device.mkdir()
            for key, value in (('idVendor', '0403'), ('idProduct', '6001'), ('serial', 'FTDI-EXPECTED')):
                (device / key).write_text(value + '\n')
            def no_serial_ports():
                raise AssertionError('sysfs identity must not depend on /dev/ttyUSB*')
            result = inspect_passive_dmx_usb('FTDI-EXPECTED',
                ports_provider=no_serial_ports, sysfs_root=root)
        self.assertTrue(result.ready)
        self.assertEqual(result.state, 'FTDI_UART_CANDIDATE_PRESENT')
        self.assertEqual(result.details['verification'], 'passive_usb_sysfs_only')
        self.assertFalse(result.details['serial_port_opened'])
        self.assertFalse(result.details['dmx_bridge_proven'])
        self.assertNotIn('FTDI-EXPECTED', str(result))

    def test_sysfs_duplicate_serial_blocks_even_when_port_list_has_one(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for location in ('1-3', '2-9'):
                device = root / location
                device.mkdir()
                for key, value in (('idVendor', '0403'), ('idProduct', '6001'), ('serial', 'FTDI-EXPECTED')):
                    (device / key).write_text(value)
            result = inspect_passive_dmx_usb('FTDI-EXPECTED',
                ports_provider=lambda: [port()], sysfs_root=root)
        self.assertFalse(result.ready)
        self.assertNotIn('FTDI-EXPECTED', str(result))

    def test_sysfs_unknown_serial_does_not_match(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / '9-7'
            device.mkdir()
            for key, value in (('idVendor', '0403'), ('idProduct', '6001'), ('serial', 'OTHER')):
                (device / key).write_text(value)
            result = inspect_passive_dmx_usb('FTDI-EXPECTED',
                ports_provider=lambda: [], sysfs_root=root)
        self.assertFalse(result.ready)

    def test_sysfs_incomplete_ftdi_descriptor_fails_closed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / '9-7'
            device.mkdir()
            (device / 'idVendor').write_text('0403')
            (device / 'idProduct').write_text('6001')
            result = inspect_passive_dmx_usb('FTDI-EXPECTED',
                ports_provider=lambda: [port()], sysfs_root=root)
        self.assertFalse(result.ready)
        self.assertNotIn(str(root), str(result))

    def test_readable_sysfs_no_exact_match_cannot_be_overridden_by_stale_port(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);device=root/'7-2';device.mkdir()
            for k,v in (('idVendor','0403'),('idProduct','6001'),('serial','OTHER')):
                (device/k).write_text(v)
            result=inspect_passive_dmx_usb('FTDI-EXPECTED',ports_provider=lambda:[port()],sysfs_root=root)
            self.assertFalse(result.ready)
    def test_missing_sysfs_falls_back_to_explicit_port_metadata(self):
        with TemporaryDirectory() as directory:
            result=inspect_passive_dmx_usb('FTDI-EXPECTED',ports_provider=lambda:[port()],sysfs_root=Path(directory)/'not-present')
            self.assertTrue(result.ready);self.assertEqual(result.details['verification'],'passive_usb_descriptor_only')
    def test_oversize_and_symlink_descriptor_do_not_confirm(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);device=root/'7-2';device.mkdir()
            (device/'idVendor').write_text('0403');(device/'idProduct').write_text('6001');serial=device/'serial'
            serial.write_text('FTDI-EXPECTED'+' '*1000)
            self.assertFalse(inspect_passive_dmx_usb('FTDI-EXPECTED',ports_provider=lambda:[port()],sysfs_root=root).ready)
            serial.unlink();target=root/'target';target.write_text('FTDI-EXPECTED');serial.symlink_to(target)
            self.assertFalse(inspect_passive_dmx_usb('FTDI-EXPECTED',ports_provider=lambda:[port()],sysfs_root=root).ready)
            self.assertEqual(target.read_text(),'FTDI-EXPECTED')
    @unittest.skipUnless(os.name=='posix','FIFO fixture')
    def test_fifo_descriptor_is_not_read_or_opened_as_serial(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);device=root/'7-2';device.mkdir()
            (device/'idVendor').write_text('0403');(device/'idProduct').write_text('6001')
            os.mkfifo(device/'serial')
            self.assertFalse(inspect_passive_dmx_usb('FTDI-EXPECTED',ports_provider=lambda:[port()],sysfs_root=root).ready)
