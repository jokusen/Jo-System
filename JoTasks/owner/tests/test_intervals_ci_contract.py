"""Read-only CI-template regression checks; no GitHub/runner/source execution."""
import unittest
from unittest.mock import patch
import intervals_ci_contract as contract


class IntervalsCIContractTests(unittest.TestCase):
    def setUp(self):
        self.inventory = dict(
            repository=contract.REPOSITORY, repository_id=contract.REPOSITORY_ID,
            visibility='private', archived=False, base=contract.BASE_BRANCH,
            base_sha=contract.BASELINE_SHA, readme_present=True,
            smoke_workflow_present=True,
            intervals_workflow_present=True, intervals_source_present=False,
            smoke_workflow_blob=contract.SMOKE_WORKFLOW_BLOB,
            intervals_workflow_blob=contract.INTERVALS_WORKFLOW_BLOB)
        self.task_id='a'*32
        self.head='b'*40
        self.source_sha='c'*64
        self.evidence=dict(
            repository=contract.REPOSITORY, repository_id=contract.REPOSITORY_ID,
            base=contract.BASE_BRANCH, base_sha=contract.BASELINE_SHA,
            branch='feature/jotasks-intervals-'+self.task_id,
            draft=True, head=self.head, path='intervals.py',
            source_sha256=self.source_sha,
            workflow_path=contract.WORKFLOW_PATH,
            workflow_sha256=contract.WORKFLOW_SHA256,
            ci_head=self.head, ci_run_attempt=1, ci_status='success',
            pr_number=7, changed_files=['A:intervals.py'],
            test_kind='static_only')

    def test_verified_inventory_is_not_delivery_readiness(self):
        self.assertTrue(contract.check_baseline(self.inventory))
        self.assertIsNone(getattr(contract,'APPROVED_DELIVERY_PARENT',None))

    def test_wrong_repo_baseline_or_visibility_is_rejected(self):
        alternatives=dict(repository='jo-reference-owner/JoTasks',repository_id=True,
            visibility='public',archived=True,base='other',
            base_sha='f'*40, intervals_workflow_present=False,
            intervals_source_present=True,smoke_workflow_present=False,
            smoke_workflow_blob='f'*40, intervals_workflow_blob='f'*40)
        for key,value in alternatives.items():
            with self.subTest(key=key):
                changed={**self.inventory,key:value}
                with self.assertRaises(ValueError):
                    contract.check_baseline(changed)

    def test_each_modified_or_missing_workflow_blob_is_rejected(self):
        for field in ('smoke_workflow_blob', 'intervals_workflow_blob'):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    contract.check_baseline({**self.inventory,field:'0'*40})
                with self.assertRaises(ValueError):
                    contract.check_baseline({k:v for k,v in self.inventory.items() if k!=field})

    def test_workflow_only_uses_hosted_readonly_static_analysis(self):
        content=contract.SAFE_WORKFLOW
        self.assertIn('runs-on: ubuntu-latest',content)
        self.assertIn('contents: read',content)
        self.assertIn('persist-credentials: false',content)
        self.assertIn('github.event.pull_request.head.sha',content)
        self.assertIn('git',content)
        self.assertIn('ast.parse(source',content)
        self.assertIn("['A\\tintervals.py']",content)
        self.assertNotIn('self-hosted',content)
        self.assertNotIn('pip install',content)
        self.assertNotIn('import intervals',content)
        self.assertNotIn('exec(',content)
        self.assertNotIn('secrets.',content)
        self.assertNotIn('write-all',content)

    def test_complete_read_only_head_proof_is_accepted(self):
        self.assertTrue(contract.check_head(
            self.evidence, task_id=self.task_id,
            expected_head=self.head, source_sha256=self.source_sha))

    def test_wrong_source_ci_pr_and_scope_fail_closed(self):
        cases=dict(repository_id=1, base_sha='f'*40, branch='feature/other',
            draft=False, head='d'*40, path='smoke.py',
            source_sha256='f'*64, workflow_sha256='f'*64,
            workflow_path='.github/workflows/smoke.yml',
            ci_head='d'*40, ci_run_attempt=2, ci_status='failure',
            pr_number=0, changed_files=['M:intervals.py'],
            test_kind='functional_pass')
        for key,value in cases.items():
            with self.subTest(key=key):
                evidence={**self.evidence,key:value}
                with self.assertRaises(ValueError):
                    contract.check_head(evidence,task_id=self.task_id,
                        expected_head=self.head,source_sha256=self.source_sha)

    def test_forged_or_incomplete_metadata_fails(self):
        for value in ({},{**self.evidence,'unexpected':'x'},None):
            with self.subTest(value=str(value)[:50]):
                with self.assertRaises(ValueError):
                    contract.check_head(value,task_id=self.task_id,
                        expected_head=self.head,source_sha256=self.source_sha)

    def test_source_and_workflow_scope_never_become_write_permission(self):
        self.assertFalse(hasattr(contract,'write'))
        self.assertFalse(hasattr(contract,'approve'))
        self.assertFalse(hasattr(contract,'tick'))
        self.assertFalse(hasattr(contract,'grant'))


if __name__ == '__main__':
    unittest.main()
