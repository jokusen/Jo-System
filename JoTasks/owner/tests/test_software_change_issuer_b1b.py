"""B1b offline-only issuer tests; no server, network, real host credentials."""
import copy
from dataclasses import FrozenInstanceError, replace
import hmac
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import software_change_contract as b0
import software_change_approval_b1 as b1a
import software_change_issuer_b1b as b1b

BASE = '2c42f831e9140578562ac3c04e97078c0a3a1340'
KEY = b'B1B-TEST-ONLY-DO-NOT-INSTALL-KEY!!'
NOW = 1792411000
PASSWORD = 'dummy-password-not-for-host'
SESSION = object()  # Trusted host-owned identity, never a browser session ID.


def proposal(**kwargs):
    p = dict(version=b0.SCHEMA, issue_id=41, repository=b0.REPOSITORY,
             base_sha=BASE, intent='documentation_only', paths=['docs/readme.md'],
             test_profile=b0.TEST_PROFILE)
    p.update(kwargs)
    return p


def context(p):
    preview = b1b.prepare_approval_preview(
        p, expected_base_sha=BASE, trusted_session=SESSION)
    return dict(expected_base_sha=BASE, trusted_now=NOW,
                trusted_operator_id=b1b.OPERATOR_ID, trusted_key=KEY,
                session_authenticated=True, csrf_origin_verified=True,
                password=PASSWORD, password_verifier=lambda v: v == PASSWORD,
                trusted_session=SESSION,
                trusted_preview_state=preview['trusted_preview_state'],
                confirmation=preview['confirmation'])


class IssuerB1bTests(unittest.TestCase):
    def issue(self, p=None, **changes):
        p = proposal() if p is None else p
        kw = context(p)
        kw.update(changes)
        return b1b.issue_local_receipt(p, **kw)

    def reject(self, code, p=None, **changes):
        with self.assertRaises(b1b.IssuerRejected) as cm:
            self.issue(p, **changes)
        self.assertEqual(cm.exception.code, code)

    def test_preview_is_non_authorizing(self):
        p = proposal()
        x = b1b.prepare_approval_preview(p, expected_base_sha=BASE, trusted_session=SESSION)
        self.assertEqual(x['decision'], 'PREVIEW_ONLY_NO_APPROVAL')
        self.assertEqual(x['issue_id'], 41)
        self.assertEqual(x['paths'], ['docs/readme.md'])
        self.assertEqual(x['confirmation'], 'FREIGABE #41 ' + x['proposal_sha256'][:12])
        self.assertEqual(x['hardware_action'], 'NONE')
        self.assertNotIn('approval_id', x)
        self.assertNotIn('mac_sha256', x)

    def test_valid_receipt_is_still_not_an_execution_grant(self):
        p = proposal()
        out = self.issue(p)
        self.assertEqual(out['audit']['decision'], 'ISSUED_BUT_NOT_CONSUMED')
        self.assertEqual(out['audit']['code_execution'], 'NONE')
        self.assertEqual(out['audit']['hardware_action'], 'NONE')
        self.assertEqual(out['audit']['production_deployment'], 'NONE')
        private = out['private_receipt']
        self.assertEqual(private['expires_at'] - private['issued_at'], 300)
        self.assertEqual(len(private['approval_id']), 32)
        self.assertEqual(b1a.verify_approval_receipt(p, private, expected_base_sha=BASE,
                         trusted_operator_id=b1b.OPERATOR_ID, trusted_now=NOW,
                         trusted_key=KEY)['decision'], 'BLOCKED_PENDING_TRUSTED_ATOMIC_CONSUMPTION')
        self.assertNotIn(private['approval_id'], str(out['audit']))
        self.assertNotIn(private['mac_sha256'], str(out['audit']))

    def test_requires_active_session(self):
        for x in (False, 1, 'true', None, 0):
            with self.subTest(x=x):
                self.reject('SESSION_REQUIRED', session_authenticated=x)

    def test_requires_checked_origin_and_csrf(self):
        for x in (False, 'true', 1, None):
            with self.subTest(x=x):
                self.reject('CSRF_ORIGIN_REQUIRED', csrf_origin_verified=x)

    def test_requires_expected_operator(self):
        for x in (None, 'github-jo-reference-owner', 'jo-operator-local-operator ', False):
            with self.subTest(x=x):
                self.reject('TRUST_CONTEXT_INVALID', trusted_operator_id=x)

    def test_requires_valid_server_time(self):
        for x in (None, '1', 0, True, -1):
            with self.subTest(x=x):
                self.reject('TRUST_CONTEXT_INVALID', trusted_now=x)

    def test_requires_trusted_secret(self):
        for x in (None, True, '', 'password', b'short', b'', 5):
            with self.subTest(x=repr(x)):
                self.reject('TRUST_CONTEXT_INVALID', trusted_key=x)

    def test_requires_password_verifier_callable(self):
        for x in (True, None, 1, 'yes'):
            with self.subTest(x=x):
                self.reject('TRUST_CONTEXT_INVALID', password_verifier=x)

    def test_reauthentication_must_return_literal_true(self):
        for x in (False, 1, 'true', None, 0):
            with self.subTest(x=x):
                self.reject('REAUTH_FAILED', password_verifier=lambda password: x)

    def test_wrong_password_blocks(self):
        self.reject('REAUTH_FAILED', password='wrong-password')

    def test_password_verifier_exception_never_leaks(self):
        def crash(x):
            raise RuntimeError('private secret in verifier exception')
        self.reject('REAUTH_FAILED', password_verifier=crash)

    def test_bad_password_type_and_size(self):
        for x in ('', 'too-short', None, True, 34, 'x' * 257):
            with self.subTest(x=repr(x)[:20]):
                self.reject('REAUTH_FAILED', password=x)

    def test_requires_explicit_exact_confirmation(self):
        for x in (None, True, '', 'approved', 'FREIGABE #41 deadbeef', 'Freigabe', 'FREIGABE #41'):
            with self.subTest(x=repr(x)):
                self.reject('CONFIRMATION_REQUIRED', confirmation=x)

    def test_wrong_proposal_digest_cannot_use_old_confirmation(self):
        p = proposal(paths=['docs/second.md'])
        old = context(proposal())['confirmation']
        self.reject('CONFIRMATION_REQUIRED', p, confirmation=old)

    def test_changed_issue_needs_separate_confirmation(self):
        p = proposal(issue_id=42)
        self.reject('CONFIRMATION_REQUIRED', p, confirmation=context(proposal())['confirmation'])

    def test_same_prefix_other_full_digest_cannot_use_preview(self):
        reviewed = proposal()
        kw = context(reviewed)
        changed = proposal(paths=['docs/second.md'])
        plan = b0.validate_proposal(changed, expected_base_sha=BASE)
        digest = b0.validate_proposal(reviewed, expected_base_sha=BASE)['proposal_sha256']
        # Model a digest-prefix collision at the validator boundary, not a
        # weakening of B0 hashing or a costly brute-force collision search.
        plan['proposal_sha256'] = digest[:12] + ('0' if digest[12] != '0' else '1') + digest[13:]
        self.assertNotEqual(plan['proposal_sha256'], digest)
        self.assertEqual(plan['proposal_sha256'][:12], digest[:12])
        with patch.object(b1b, 'validate_proposal', return_value=plan), \
             patch.object(b1a, 'validate_proposal', return_value=plan):
            with self.assertRaises(b1b.IssuerRejected) as cm:
                b1b.issue_local_receipt(changed, **kw)
        self.assertEqual(cm.exception.code, 'PREVIEW_PROPOSAL_MISMATCH')

    def test_missing_or_forged_preview_state_is_rejected(self):
        state = context(proposal())['trusted_preview_state']
        for invalid in (None, True, {}, {'session': SESSION,
                'proposal_sha256': state.proposal_sha256}, state.proposal_sha256):
            with self.subTest(invalid=type(invalid).__name__):
                self.reject('PREVIEW_STATE_REQUIRED', trusted_preview_state=invalid)
        for digest in (None, '', 'f' * 12, 'z' * 64):
            with self.subTest(digest=digest):
                self.reject('PREVIEW_STATE_INVALID',
                    trusted_preview_state=replace(state, proposal_sha256=digest))
        with self.assertRaises(FrozenInstanceError):
            state.proposal_sha256 = 'f' * 64

    def test_preview_state_is_bound_to_server_session_identity(self):
        for invalid in (None, True, 'browser-session', {}, object()):
            with self.subTest(invalid=type(invalid).__name__):
                self.reject('PREVIEW_SESSION_MISMATCH', trusted_session=invalid)
        for invalid in (None, True, 'browser-session', {}):
            with self.subTest(preview_session=type(invalid).__name__):
                with self.assertRaises(b1b.IssuerRejected) as cm:
                    b1b.prepare_approval_preview(proposal(),
                        expected_base_sha=BASE, trusted_session=invalid)
                self.assertEqual(cm.exception.code, 'PREVIEW_SESSION_REQUIRED')

    def test_changed_proposal_cannot_reuse_server_preview(self):
        state = context(proposal())['trusted_preview_state']
        for changed in (proposal(paths=['docs/second.md']), proposal(issue_id=42),
                proposal(intent='test_only', paths=['tests/test_new.py'])):
            with self.subTest(changed=changed):
                # Even a newly typed confirmation cannot replace reviewed state.
                self.reject('PREVIEW_PROPOSAL_MISMATCH', changed,
                    trusted_preview_state=state)

    def test_stale_base_rejected(self):
        self.reject('PROPOSAL_INVALID', expected_base_sha='f'*40)

    def test_path_outside_b0_scope_rejected(self):
        p = proposal(paths=['.github/workflows/main.yml'])
        with self.assertRaises(b1b.IssuerRejected) as cm:
            b1b.prepare_approval_preview(p, expected_base_sha=BASE, trusted_session=SESSION)
        self.assertEqual(cm.exception.code, 'PROPOSAL_INVALID')

    def test_cannot_change_repository(self):
        p = proposal(repository='jo-reference-owner/JoLightAI')
        with self.assertRaises(b1b.IssuerRejected):
            b1b.prepare_approval_preview(p, expected_base_sha=BASE, trusted_session=SESSION)

    def test_no_extra_fields_for_authority_in_proposal(self):
        p = proposal(approved=True)
        with self.assertRaises(b1b.IssuerRejected):
            b1b.prepare_approval_preview(p, expected_base_sha=BASE, trusted_session=SESSION)

    def test_ttl_max_ten_minutes(self):
        for ttl in (True, 0, -1, 601, None, '300'):
            with self.subTest(ttl=ttl):
                self.reject('TTL_INVALID', ttl_seconds=ttl)
        receipt = self.issue(ttl_seconds=600)['private_receipt']
        self.assertEqual(receipt['expires_at'], NOW+600)

    def test_receipt_expires_in_verifier(self):
        p = proposal()
        r = self.issue(p, ttl_seconds=1)['private_receipt']
        with self.assertRaises(b1a.ApprovalRejected) as cm:
            b1a.verify_approval_receipt(p, r, expected_base_sha=BASE,
                trusted_operator_id=b1b.OPERATOR_ID, trusted_now=NOW+1, trusted_key=KEY)
        self.assertEqual(cm.exception.code, 'RECEIPT_EXPIRED_OR_FUTURE')

    def test_receipt_unique_random_id_each_time(self):
        a = self.issue()['private_receipt']['approval_id']
        b = self.issue()['private_receipt']['approval_id']
        self.assertNotEqual(a, b)

    def test_prevent_reuse_of_mac_with_changed_scope(self):
        r = self.issue()['private_receipt']
        r['action'] = 'deploy'
        with self.assertRaises(b1a.ApprovalRejected):
            b1a.verify_approval_receipt(proposal(), r, expected_base_sha=BASE,
                trusted_operator_id=b1b.OPERATOR_ID, trusted_now=NOW, trusted_key=KEY)

    def test_password_is_never_in_signed_receipt_or_audit(self):
        out = self.issue()
        self.assertNotIn(PASSWORD, json.dumps(out))
        self.assertNotIn(KEY.hex(), json.dumps(out))
        self.assertNotIn('password', out['private_receipt'])

    def test_no_caller_object_mutation(self):
        p = proposal(paths=['docs/a.md', 'docs/b.md'])
        original = copy.deepcopy(p)
        self.issue(p)
        self.assertEqual(p, original)

    def test_test_only_scope_works(self):
        p = proposal(intent='test_only', paths=['tests/test_a.py'])
        self.assertEqual(self.issue(p)['audit']['decision'], 'ISSUED_BUT_NOT_CONSUMED')

    def test_no_worker_gh_or_host_integration(self):
        src = (Path(__file__).resolve().parents[1] / 'software_change_issuer_b1b.py').read_text()
        for phrase in ('import subprocess', 'import sqlite3', 'import socket',
                       'git push', 'jotasks.py', 'shutil.rmtree', 'def execute(', 'def deploy('):
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, src)


if __name__ == '__main__':
    unittest.main()
