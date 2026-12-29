# SPDX-License-Identifier: EUPL-1.2
"""Restrictive gate and actual owner/queue tests with disposable databases."""
import unittest
from unittest.mock import patch
from JoTasks import project_resource_gate as gate
from JoTasks import host_resource_reader as obs


class GateTests(unittest.TestCase):
    def observation(self, **kw):
        fields=dict(ram=8192, free=40000, memory=0.1, io=0.2, swap=100,
                    archive="archive_work_pending")
        fields.update(kw)
        return obs.observation(**fields)

    def test_quiet_is_no_additional_denial_not_authority(self):
        with patch.object(gate,"read_linux_snapshot"),patch.object(obs,"read_observation",return_value=self.observation()):
            self.assertEqual(gate.reasons(),())

    def test_resource_reasons(self):
        for fields, reason in (({"free":0},"LOW_DISK"),({"ram":0},"LOW_RAM"),
            ({"memory":2},"MEMORY_PRESSURE"),({"io":6},"IO_PRESSURE"),
            ({"archive":"archive_running"},"ARCHIVE_RUNNING"),
            ({"archive":"unknown"},"JODATA_UNKNOWN"),({"free":None},"MEASUREMENTS_UNKNOWN")):
            with self.subTest(reason=reason),patch.object(gate,"read_linux_snapshot"),patch.object(obs,"read_observation",return_value=self.observation(**fields)):
                self.assertIn(reason,gate.reasons())

    def test_failed_or_invalid_observation_fails_closed(self):
        with patch.object(gate,"read_linux_snapshot",side_effect=OSError):
            self.assertEqual(gate.reasons(),(gate.UNKNOWN,))
        with patch.object(gate,"read_linux_snapshot"),patch.object(obs,"read_observation",return_value={"advice":"local"}):
            self.assertEqual(gate.reasons(),(gate.UNKNOWN,))


