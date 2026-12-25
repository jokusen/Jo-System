"""Local/offline PR-B0 acceptance tests. No network or host access; CLI uses a local test process."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from JoControl import software_change_contract as contract

BASE = 'a' * 40
REPO = 'example-owner/example-project'


def sample(**changes):
    data = {
        'version': contract.SCHEMA,
        'issue_id': 31,
        'repository': REPO,
        'base_sha': BASE,
        'intent': 'documentation_only',
        'paths': ['docs/SECURITY.md'],
        'test_profile': contract.TEST_PROFILE,
    }
    data.update(changes)
    return data


class ContractB0Tests(unittest.TestCase):
    _NOT_PROVIDED = object()

    def validate(self, d=_NOT_PROVIDED, trusted=BASE):
        return contract.validate_proposal(sample() if d is self._NOT_PROVIDED else d, expected_base_sha=trusted, expected_repository=REPO)

    def rejects(self, expected_code, d=_NOT_PROVIDED, trusted=BASE):
        with self.assertRaises(contract.ContractRejected) as e:
            self.validate(d, trusted)
        self.assertEqual(e.exception.code, expected_code)
        self.assertEqual(str(e.exception), expected_code)

    def test_accepts_scoped_document_proposal_but_always_blocks(self):
        x = self.validate()
        self.assertEqual(x['decision'], 'BLOCKED_OPERATOR_APPROVAL_REQUIRED')
        self.assertEqual(x['allowed_next_state'], 'waiting_for_trusted_operator_approval')
        self.assertEqual(x['hardware_action'], 'NONE')
        self.assertEqual(x['production_deployment'], 'NONE')
        self.assertEqual(x['code_execution'], 'NONE')
        self.assertEqual(x['expected_base_sha'], BASE)
        self.assertTrue(x['suggested_branch'].startswith('proposal/issue-31-'))
        self.assertEqual(x['source_issue_id'], 31)

    def test_accepts_test_only_scoped_proposal_but_does_not_execute(self):
        x = self.validate(sample(intent='test_only', paths=['tests/test_example.py']))
        self.assertEqual(x['intent'], 'test_only')
        self.assertEqual(x['decision'], 'BLOCKED_OPERATOR_APPROVAL_REQUIRED')
        self.assertNotIn('command', x)
        self.assertNotIn('patch', x)
        self.assertNotIn('approve', x)

    def test_json_field_order_does_not_change_hash(self):
        a = sample()
        b = dict(reversed(list(a.items())))
        self.assertEqual(self.validate(a)['proposal_sha256'], self.validate(b)['proposal_sha256'])

    def test_canonical_hash_exact(self):
        d = sample()
        raw = json.dumps(d, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
        self.assertEqual(self.validate(d)['proposal_sha256'], hashlib.sha256(raw.encode()).hexdigest())

    def test_no_extra_fields_even_permission_claims(self):
        for name in ('approved', 'operator_approved', 'commands', 'script', 'patch', 'sudo', 'branch', 'token'):
            with self.subTest(name=name):
                self.rejects('SCHEMA_INVALID', sample(**{name: True}))

    def test_missing_every_field_fails(self):
        for key in sample():
            with self.subTest(key=key):
                d = sample(); del d[key]
                self.rejects('SCHEMA_INVALID', d)

    def test_non_plain_dictionary_fails(self):
        for data in (None, (), [], '', '{}', 23):
            with self.subTest(type=type(data).__name__):
                self.rejects('SCHEMA_INVALID', data)

    def test_version_is_pinned(self):
        for v in ('other', '', None, ['contract'], 1):
            with self.subTest(value=v):
                self.rejects('VERSION_UNSUPPORTED', sample(version=v))

    def test_issue_id_rejects_bool_float_zero_negative_and_huge(self):
        for v in (True, False, '31', 31.0, 0, -1, 10000000):
            with self.subTest(value=v):
                self.rejects('ISSUE_ID_INVALID', sample(issue_id=v))

    def test_cannot_target_other_repositories(self):
        for repo in ('example-owner/other-project', 'other/example-project', '', None):
            with self.subTest(repo=repo):
                self.rejects('REPOSITORY_NOT_ALLOWED', sample(repository=repo))

    def test_trusted_base_must_be_valid_exact_remote_commit(self):
        for v in ('', 'deadbeef', 'F'*40, 'g'*40, None):
            with self.subTest(value=v):
                self.rejects('TRUSTED_BASE_INVALID', trusted=v)

    def test_stale_or_invalid_claimed_base_fails(self):
        for v in ('f'*40, 'bad', '', None, True):
            with self.subTest(value=v):
                self.rejects('STALE_OR_INVALID_BASE', sample(base_sha=v))

    def test_no_unsupported_intents(self):
        for intent in ('full', 'deploy', 'software_change', 'shell', 'delete', True, None):
            with self.subTest(value=intent):
                self.rejects('INTENT_NOT_ALLOWED', sample(intent=intent))

    def test_static_test_profile(self):
        for profile in ('pytest', 'bash', '', False, None):
            with self.subTest(value=profile):
                self.rejects('TEST_PROFILE_NOT_ALLOWED', sample(test_profile=profile))

    def test_path_type_and_count(self):
        for paths in (None, '', 'docs/a.md', [], [3], [True], ['docs/a.md'] * 4):
            with self.subTest(value=str(paths)):
                self.rejects('PATHS_INVALID', sample(paths=paths))

    def test_duplicate_paths_rejected(self):
        self.rejects('DUPLICATE_PATHS', sample(paths=['docs/a.md', 'docs/a.md']))

    def test_no_path_traversal_hidden_files_unsafe_syntax(self):
        unsafe = ('docs/../a.md', 'docs/./a.md', 'docs//a.md', '/docs/a.md',
                  'docs/.hidden/a.md', 'docs/a\\b.md', 'docs/a;echo.md',
                  'docs/a$(x).md', 'docs/ä.md', 'docs/a\x00.md', 'docs/ a.md',
                  'docs/..md', 'docs/a.md\n')
        for path in unsafe:
            with self.subTest(path=repr(path)):
                with self.assertRaises(contract.ContractRejected):
                    self.validate(sample(paths=[path]))

    def test_no_cross_scope_or_sensitive_files(self):
        paths = ('jotasks.py', '.github/workflows/ci.yml', 'ops/apply.py',
                 'docs/a.txt', 'tests/test_thing.py', 'docs/../etc/passwd')
        for path in paths:
            with self.subTest(path=path):
                with self.assertRaises(contract.ContractRejected):
                    self.validate(sample(paths=[path]))

    def test_only_test_files_in_test_mode(self):
        for path in ('tests/helper.py', 'tests/README.md', 'docs/a.md',
                     'tests/.secret/test_x.py', 'tests/test_x.sh'):
            with self.subTest(path=path):
                with self.assertRaises(contract.ContractRejected):
                    self.validate(sample(intent='test_only', paths=[path]))

    def test_very_long_path_rejected(self):
        self.rejects('PATH_INVALID', sample(paths=['docs/' + 'a' * 131 + '.md']))

    def test_max_three_valid_paths(self):
        a = self.validate(sample(paths=['docs/a.md', 'docs/b.md', 'docs/c.md']))
        self.assertEqual(len(a['paths']), 3)

    def test_no_mutation_of_caller_data(self):
        d = sample(paths=['docs/z.md', 'docs/a.md'])
        old = copy.deepcopy(d)
        result = self.validate(d)
        self.assertEqual(d, old)
        self.assertEqual(result['paths'], ['docs/a.md', 'docs/z.md'])

    def test_bad_data_cannot_inject_approval_or_execution_in_error(self):
        malicious = sample(paths=['docs/approved=YES;cmd=x.md'])
        with self.assertRaises(contract.ContractRejected) as error:
            self.validate(malicious)
        self.assertEqual(str(error.exception), 'PATH_INVALID')

    def test_source_has_no_execution_dependencies_or_worker_registration(self):
        s = (Path(__file__).resolve().parents[1] / 'JoControl' / 'software_change_contract.py').read_text()
        for prohibited in ('import subprocess', 'import os', 'import socket',
                           'import requests', 'def execute(', 'def approve(',
                           'def apply_patch(', 'shutil.rmtree', 'git push'):
            self.assertNotIn(prohibited, s)
        self.assertNotIn('jokusen/', s)

    def test_explicit_repository_and_reference_are_required(self):
        for name in ("", "example/../repo", "a/.git", "a/..", "a/b/c", True):
            with self.subTest(name=name), self.assertRaises(contract.ContractRejected):
                contract.validate_proposal(sample(repository=name), expected_base_sha=BASE,
                                           expected_repository=name)
        second = "another-owner/another-project"
        result = contract.validate_proposal(sample(repository=second),
                                            expected_base_sha=BASE, expected_repository=second)
        self.assertEqual(result["repository"], second)
        self.assertEqual(result["code_execution"], "NONE")

    def test_portable_paths_do_not_alias(self):
        for paths in (["docs/Readme.md", "docs/README.md"],
                      ["docs/file.md", "docs/file.md/another.md"],
                      ["docs/NUL.md"], ["docs/dir./file.md"],
                      ["docs/Foo/a.md", "docs/foo/b.md"]):
            with self.subTest(paths=paths), self.assertRaises(contract.ContractRejected):
                self.validate(sample(paths=paths))

    def test_cli_explicit_base_and_bounded_json(self):
        command = [sys.executable, "-B", "-m", "JoControl.proposal_check",
                   "--repository", REPO, "--base-sha", BASE]
        run = subprocess.run(command, input=json.dumps(sample()), text=True, capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)["decision"], "BLOCKED_OPERATOR_APPROVAL_REQUIRED")
        for raw in ('{"issue_id":31,"issue_id":32}', ' ' * 2049,
                    json.dumps(sample(base_sha="b"*40)), json.dumps(sample(approved=True))):
            run = subprocess.run(command, input=raw, text=True, capture_output=True)
            self.assertEqual(run.returncode, 2)
            self.assertNotIn("suggested_branch", run.stdout)

    def test_equivalent_path_sets_can_have_different_hashes(self):
        # Documented limitation: proposal SHA binds order in the original input,
        # while emitted authorized scope sorts the paths. Not an execution bypass.
        a = sample(paths=['docs/a.md', 'docs/b.md'])
        b = sample(paths=['docs/b.md', 'docs/a.md'])
        self.assertEqual(self.validate(a)['paths'], self.validate(b)['paths'])
        self.assertNotEqual(self.validate(a)['proposal_sha256'], self.validate(b)['proposal_sha256'])


if __name__ == '__main__':
    unittest.main()
