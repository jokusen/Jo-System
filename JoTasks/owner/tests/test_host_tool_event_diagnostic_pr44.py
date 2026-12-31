"""Offline tests: the second PR44 tool-event diagnosis is a separate one-shot."""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import host_tool_event_diagnostic_pr44 as diag
import host_acceptance_pr44 as host


class ToolEventDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home=Path(self.tmp.name)
        self.state=self.home/'.local/state/jotasks-host-acceptance'
        self.state.mkdir(parents=True,mode=0o700)
        self.prior=self.state/('pr44-'+diag.PRIOR_HEAD+'.started')
        self.prior.write_text('already claimed')
        self.prior.chmod(0o600)
        p=patch.object(Path,'home',return_value=self.home)
        p.start()
        self.addCleanup(p.stop)

    def test_one_authorized_diagnostic_claim_does_not_reset_prior(self):
        diag.claim_diagnostic()
        marker=self.state/diag.DIAGNOSTIC_MARKER
        self.assertTrue(marker.is_file())
        self.assertEqual(stat.S_IMODE(marker.stat().st_mode),0o600)
        self.assertTrue(self.prior.is_file())
        with self.assertRaisesRegex(host.Stop,'DIAGNOSTIC_ALREADY_ATTEMPTED'):
            diag.claim_diagnostic()

    def test_authorized_third_classification_preserves_first_two_markers(self):
        second=self.state/diag.DIAGNOSTIC_MARKER
        second.write_text('second test already claimed')
        second.chmod(0o600)
        diag.claim_diagnostic(classification=True)
        third=self.state/diag.CLASSIFICATION_MARKER
        self.assertTrue(self.prior.is_file())
        self.assertTrue(second.is_file())
        self.assertEqual(stat.S_IMODE(third.stat().st_mode),0o600)
        with self.assertRaisesRegex(host.Stop,'DIAGNOSTIC_ALREADY_ATTEMPTED'):
            diag.claim_diagnostic(classification=True)

    def test_third_classification_without_second_marker_stops(self):
        with self.assertRaisesRegex(host.Stop,'DIAGNOSTIC_MARKER_NOT_VERIFIED'):
            diag.claim_diagnostic(classification=True)
        self.assertFalse((self.state/diag.CLASSIFICATION_MARKER).exists())

    def test_untrusted_second_marker_refuses_third_classification(self):
        real=self.state/'other'
        real.write_text('sensitive contents never shown')
        second=self.state/diag.DIAGNOSTIC_MARKER
        second.symlink_to(real)
        with self.assertRaisesRegex(host.Stop,'SECOND_ATTEMPT_MARKER_NOT_VERIFIED'):
            diag.claim_diagnostic(classification=True)
        self.assertFalse((self.state/diag.CLASSIFICATION_MARKER).exists())

    def test_third_flag_calls_provider_only_once(self):
        second=self.state/diag.DIAGNOSTIC_MARKER
        second.write_text('second test already claimed')
        second.chmod(0o600)
        receipt=SimpleNamespace(
            status='BLOCKED',reason='TOOL_EVENT_FORBIDDEN',
            launch_kind='NPM_NATIVE',child_exit_class='GUARD_STOP',
            forbidden_item_class='ERROR_ITEM',stdout_bytes=401,
            stderr_bytes=0,jsonl_events=2,input_tokens=0,
            cached_input_tokens=0,output_tokens=0,source='DO_NOT_SHOW')
        with patch.object(diag.host,'verify_checkout'),patch.object(
                diag.shutil,'which',return_value='/tmp/dummy-codex'),patch.object(
                diag.Path,'resolve',return_value=Path('/tmp/dummy-codex')),patch.object(
                diag.codex_native,'select',return_value=(Path('/tmp/native'),'NPM_NATIVE')),patch.object(
                diag.host,'check_native_version'),patch.object(
                diag.codex_provider,'run_readonly_probe',return_value=receipt) as run,patch('builtins.print') as printed:
            diag.diagnose(['script','a'*40,diag.CLASSIFICATION_FLAG])
        run.assert_called_once()
        output=' '.join(' '.join(map(str,c.args)) for c in printed.call_args_list)
        self.assertIn('ERROR_ITEM',output)
        self.assertNotIn('DO_NOT_SHOW',output)
        with self.assertRaisesRegex(host.Stop,'DIAGNOSTIC_ALREADY_ATTEMPTED'):
            diag.claim_diagnostic(classification=True)

    def test_no_prior_attempt_marker_fails_closed(self):
        self.prior.unlink()
        with self.assertRaisesRegex(host.Stop,'DIAGNOSTIC_MARKER_NOT_VERIFIED'):
            diag.claim_diagnostic()
        self.assertFalse((self.state/diag.DIAGNOSTIC_MARKER).exists())

    def test_untrusted_prior_symlink_fails_without_attempt(self):
        other=self.state/'arbitrary'
        other.write_text('no')
        self.prior.unlink()
        self.prior.symlink_to(other)
        with self.assertRaisesRegex(host.Stop,'PRIOR_ATTEMPT_MARKER_NOT_VERIFIED'):
            diag.claim_diagnostic()
        self.assertFalse((self.state/diag.DIAGNOSTIC_MARKER).exists())

    def test_no_flag_prevents_model_probe(self):
        with patch.object(diag.codex_provider,'run_readonly_probe') as run:
            with self.assertRaisesRegex(host.Stop,'EXPLICIT_DIAGNOSTIC_FLAG_REQUIRED'):
                diag.diagnose(['command','hash','--run-once'])
        run.assert_not_called()

    def test_diagnostic_sanitized_block_keeps_original_marker(self):
        receipt=SimpleNamespace(
            status='BLOCKED',reason='TOOL_EVENT_FORBIDDEN',
            launch_kind='NPM_NATIVE',child_exit_class='GUARD_STOP',
            forbidden_item_class='COMMAND_EXECUTION',stdout_bytes=103,
            stderr_bytes=7,jsonl_events=3,input_tokens=0,
            cached_input_tokens=0,output_tokens=0,source='SECRET_DO_NOT_COPY')
        with patch.object(diag.host,'verify_checkout'),patch.object(
                diag.shutil,'which',return_value='/tmp/dummy-codex'),patch.object(
                diag.Path,'resolve',return_value=Path('/tmp/dummy-codex')),patch.object(
                diag.codex_native,'select',return_value=(Path('/tmp/native'),'NPM_NATIVE')),patch.object(
                diag.host,'check_native_version'),patch.object(
                diag.codex_provider,'run_readonly_probe',return_value=receipt) as run,patch('builtins.print') as printed:
            diag.diagnose(['script','a'*40,diag.AUTH_FLAG])
        run.assert_called_once()
        self.assertTrue(self.prior.is_file())
        self.assertTrue((self.state/diag.DIAGNOSTIC_MARKER).is_file())
        output=' '.join(' '.join(map(str,c.args)) for c in printed.call_args_list)
        self.assertIn('COMMAND_EXECUTION',output)
        self.assertNotIn('SECRET_DO_NOT_COPY',output)

    def test_failure_before_claim_does_not_call_model(self):
        with patch.object(diag.host,'verify_checkout',side_effect=host.Stop('INVALID_CHECKOUT')),patch.object(
                diag.codex_provider,'run_readonly_probe') as run:
            with self.assertRaises(host.Stop):
                diag.diagnose(['script','a'*40,diag.AUTH_FLAG])
        run.assert_not_called()


if __name__=='__main__':
    unittest.main()
