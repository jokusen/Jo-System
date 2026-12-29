"""Offline tests for GitHub read-only evidence; no network or host operations."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from JoLight.delivery.github_preflight import collect_readonly, EvidenceError

REPO = 'example-org/example-project'
BRANCH = 'feature/example-review'
SHA = 'a' * 40
BASE = 'b' * 40
STALE = 'c' * 40
RUN_ID = 203
WORKFLOW = '.github/workflows/regression.yml'
JOBS = ('regression (3.11)', 'regression (3.13)')


def fixtures():
    return {
        f'/repos/{REPO}': {'full_name': REPO, 'private': True},
        f'/repos/{REPO}/git/ref/heads/{BRANCH}': {'ref': f'refs/heads/{BRANCH}', 'object': {'type': 'commit', 'sha': SHA}},
        f'/repos/{REPO}/pulls/33': {
            'number':33, 'state':'open', 'draft':False, 'merged_at': None,
            'head':{'sha':SHA, 'ref':BRANCH, 'repo':{'full_name':REPO}},
            'base':{'sha':BASE, 'ref':'main', 'repo':{'full_name':REPO}},
        },
        f'/repos/{REPO}/actions/runs?head_sha={SHA}&per_page=100&page=1': {
            'total_count':1, 'workflow_runs':[{'id':RUN_ID, 'run_attempt':1, 'head_sha':SHA, 'name':'Example regression', 'status':'completed', 'conclusion':'success', 'path':'.github/workflows/regression.yml', 'head_branch':BRANCH, 'head_repository':{'full_name':REPO}, 'event':'push'}],
        },
        f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=1': {
            'total_count':2,'jobs':[
                {'id': 1,'name':'regression (3.11)', 'status':'completed', 'conclusion':'success', 'head_sha':SHA, 'run_id':RUN_ID,'run_attempt':1, 'head_branch':BRANCH},
                {'id': 2,'name':'regression (3.13)', 'status':'completed', 'conclusion':'success', 'head_sha':SHA, 'run_id':RUN_ID,'run_attempt':1, 'head_branch':BRANCH}
            ]
        },
    }

class ReadOnlyPreflightTests(unittest.TestCase):
    def run_collect(self, changes=None, **kwargs):
        records=fixtures()
        for k,v in (changes or {}).items():
            records[k]=v
        calls=[]
        def get_json(path):
            calls.append(path)
            if path not in records:
                raise EvidenceError('no matching read-only API response')
            return copy.deepcopy(records[path])
        out=collect_readonly(get_json, REPO, BRANCH, pr_number=33, expected_base=kwargs.pop('expected_base', 'main'), expected_workflow=kwargs.pop('expected_workflow', WORKFLOW), required_jobs=kwargs.pop('required_jobs', JOBS), **kwargs)
        return out,calls

    def test_valid_ci_never_provides_any_execution_authorization(self):
        out,calls=self.run_collect()
        self.assertEqual(out['remote_head_sha'],SHA)
        self.assertEqual(out['ci_status'],'SUCCESS_ON_EXACT_HEAD')
        self.assertEqual(out['review_status'],'UNVERIFIED')
        self.assertEqual(out['github_handoff_status'],'REMOTE_SHA_VISIBLE_UNREVIEWED')
        self.assertEqual(out['permissions'],{'merge':False,'deploy':False,'dispatch':False,'hardware':False})
        self.assertEqual(len(calls),8)

    def test_retarged_pr_rejected_even_with_green_ci(self):
        pr=fixtures()[f'/repos/{REPO}/pulls/33']
        pr['base']['ref']='release'
        with self.assertRaisesRegex(EvidenceError, 'GITHUB_PR_HEAD_OR_IDENTITY_MISMATCH'):
            self.run_collect({f'/repos/{REPO}/pulls/33':pr})

    def test_missing_expected_base_rejected(self):
        with self.assertRaisesRegex(EvidenceError, 'INVALID_OR_MISSING_EXPECTED_BASE_BRANCH'):
            self.run_collect(expected_base=None)

    def test_invalid_expected_base_rejected(self):
        with self.assertRaisesRegex(EvidenceError, 'INVALID_OR_MISSING_EXPECTED_BASE_BRANCH'):
            self.run_collect(expected_base='../malicious')

    def test_base_branch_can_be_non_main_when_explicitly_expected(self):
        pr=fixtures()[f'/repos/{REPO}/pulls/33']
        pr['base']['ref']='feature/approved-parent'
        result,_=self.run_collect({f'/repos/{REPO}/pulls/33':pr},expected_base='feature/approved-parent')
        self.assertEqual(result['ci_status'],'SUCCESS_ON_EXACT_HEAD')
        self.assertFalse(any(result['permissions'].values()))

    def test_remote_moves_between_first_and_last_read(self):
        records=fixtures()
        key=f'/repos/{REPO}/git/ref/heads/{BRANCH}'
        count=0
        def get_json(path):
            nonlocal count
            data=copy.deepcopy(records[path])
            if path==key:
                count+=1
                if count==2:
                    data['object']['sha']=STALE
            return data
        with self.assertRaises(EvidenceError):
            collect_readonly(get_json,REPO,BRANCH,pr_number=33,expected_base='main',expected_workflow=WORKFLOW,required_jobs=JOBS)

    def test_repo_mismatch_fails_closed(self):
        with self.assertRaises(EvidenceError):
            self.run_collect({f'/repos/{REPO}':{'full_name':'example-org/other-project', 'private':True}})

    def test_pr_head_not_remote_head_fails_closed(self):
        p=fixtures()[f'/repos/{REPO}/pulls/33'];p['head']['sha']=STALE
        with self.assertRaises(EvidenceError):
            self.run_collect({f'/repos/{REPO}/pulls/33':p})

    def test_wrong_pr_repo_fails_closed(self):
        p=fixtures()[f'/repos/{REPO}/pulls/33'];p['head']['repo']['full_name']='example-org/other-project'
        with self.assertRaises(EvidenceError):
            self.run_collect({f'/repos/{REPO}/pulls/33':p})

    def test_closed_pr_fails_closed(self):
        p=fixtures()[f'/repos/{REPO}/pulls/33'];p['state']='closed'
        with self.assertRaises(EvidenceError):
            self.run_collect({f'/repos/{REPO}/pulls/33':p})

    def test_old_green_ci_ignored(self):
        w={'total_count':1,'workflow_runs':[{'id':RUN_ID,'run_attempt':1,'head_sha':STALE,'name':'Example regression','status':'completed','conclusion':'success'}]}
        out,_=self.run_collect({f'/repos/{REPO}/actions/runs?head_sha={SHA}&per_page=100&page=1':w})
        self.assertEqual(out['ci_status'],'WAITING_FOR_EXACT_HEAD_CI')
        self.assertEqual(out['github_handoff_status'],'REMOTE_SHA_VISIBLE_UNREVIEWED')

    def test_one_matrix_job_missing_is_not_green(self):
        path=f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=1'
        jobs=fixtures()[path]; jobs['jobs']=jobs['jobs'][:1];jobs['total_count']=1
        out,_=self.run_collect({path:jobs})
        self.assertEqual(out['ci_status'],'WAITING_FOR_EXACT_HEAD_CI')

    def test_failed_matrix_job_is_not_green(self):
        path=f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=1'
        jobs=fixtures()[path];jobs['jobs'][1]['conclusion']='failure'
        out,_=self.run_collect({path:jobs})
        self.assertEqual(out['ci_status'],'CI_FAILED')

    def test_wrong_expected_parent_is_not_delivery(self):
        out,_=self.run_collect(expected_parent=STALE)
        self.assertEqual(out['github_handoff_status'],'PARENT_UNVERIFIED')
        self.assertFalse(out['permissions']['merge'])

    def test_runner_pagination_does_not_skip_second_page(self):
        path=f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=1'
        page2=f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=2'
        first=fixtures()[path]
        first['total_count']=101
        first['jobs']=first['jobs'][:1] + [dict(id=1000+i,name=f'extra-{i}', status='completed', conclusion='success', head_sha=SHA, run_id=RUN_ID, run_attempt=1, head_branch=BRANCH) for i in range(99)]
        second={'total_count':101,'jobs':[{'id':2,'name':'regression (3.13)','status':'completed','conclusion':'success', 'head_sha':SHA, 'run_id':RUN_ID,'run_attempt':1, 'head_branch':BRANCH}]}
        out,calls=self.run_collect({path:first,page2:second})
        self.assertIn(page2,calls)
        self.assertEqual(out['ci_status'],'SUCCESS_ON_EXACT_HEAD')

    def test_partial_page_fail_closed(self):
        path=f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=1'
        first=fixtures()[path];first['total_count']=102
        with self.assertRaises(EvidenceError):
            self.run_collect({path:first})

    def test_arbitrary_public_workflow_and_exact_jobs(self):
        data=fixtures()
        runs=data[f'/repos/{REPO}/actions/runs?head_sha={SHA}&per_page=100&page=1']
        runs['workflow_runs'][0]['path']='.github/workflows/offline.yml'
        path=f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=1'
        jobs=data[path]
        jobs['jobs']=jobs['jobs'][:1]
        jobs['jobs'][0]['name']='offline-checks'
        jobs['total_count']=1
        result,_=self.run_collect(data,expected_workflow='.github/workflows/offline.yml',required_jobs=('offline-checks',))
        self.assertEqual(result['ci_status'],'SUCCESS_ON_EXACT_HEAD')
        self.assertEqual(result['run_attempt'],1)
        self.assertFalse(any(result['permissions'].values()))

    def test_duplicate_required_job_even_when_first_is_skipped(self):
        path=f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=1'
        data=fixtures()[path]
        record=copy.deepcopy(data['jobs'][0])
        record.update(id=7, conclusion='skipped')
        data['jobs'].insert(0,record)
        data['total_count']=3
        with self.assertRaises(EvidenceError):
            self.run_collect({path:data})

    def test_old_attempt_cannot_satisfy_current_run(self):
        path=f'/repos/{REPO}/actions/runs/{RUN_ID}/jobs?per_page=100&page=1'
        data=fixtures()[path]
        data['jobs'][0]['run_attempt']=2
        with self.assertRaises(EvidenceError):
            self.run_collect({path:data})

    def test_invalid_workflow_or_empty_jobs_fails_before_network(self):
        for workflow,jobs in (('../bad.yml',JOBS),(WORKFLOW,()),(WORKFLOW,(JOBS[0],JOBS[0]))):
            with self.subTest(workflow=workflow,jobs=jobs):
                with self.assertRaises(EvidenceError):
                    collect_readonly(lambda _:self.fail('unexpected API access'),REPO,BRANCH,
                                     expected_workflow=workflow,required_jobs=jobs)

    def test_pr_retarget_during_collection_is_rejected(self):
        records=fixtures()
        key=f'/repos/{REPO}/pulls/33'
        count=0
        def read(path):
            nonlocal count
            item=copy.deepcopy(records[path])
            if path==key:
                count+=1
                if count==2:
                    item['base']['ref']='different-base'
            return item
        with self.assertRaises(EvidenceError):
            collect_readonly(read,REPO,BRANCH,pr_number=33,expected_base='main',
                             expected_workflow=WORKFLOW,required_jobs=JOBS)

    def test_rerun_started_during_read_revokes_observation(self):
        records=fixtures()
        key=f'/repos/{REPO}/actions/runs?head_sha={SHA}&per_page=100&page=1'
        count=0
        def read(path):
            nonlocal count
            item=copy.deepcopy(records[path])
            if path==key:
                count+=1
                if count==2:
                    item['workflow_runs'][0].update(run_attempt=2,status='in_progress',conclusion=None)
            return item
        with self.assertRaises(EvidenceError):
            collect_readonly(read,REPO,BRANCH,pr_number=33,expected_base='main',
                             expected_workflow=WORKFLOW,required_jobs=JOBS)

    def test_api_never_posts_or_puts(self):
        _,calls=self.run_collect()
        self.assertTrue(all(path.startswith('/repos/') and '?' not in path.split('/repos/',1)[0] for path in calls))
        self.assertTrue(all('issues/' not in path and 'comments' not in path for path in calls))

class ReadOnlyPreflightCliTests(unittest.TestCase):
    def test_cli_always_returns_nonzero_and_never_authorizes(self):
        import contextlib
        import io
        from JoLight.delivery.github_preflight import main
        data=fixtures()
        stdout=io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code=main(['--repository',REPO,'--branch',BRANCH,'--pr','33','--expected-base','main','--workflow',WORKFLOW,'--job',JOBS[0],'--job',JOBS[1]],get_json=lambda key:copy.deepcopy(data[key]))
        self.assertEqual(code,2)
        output=__import__('json').loads(stdout.getvalue())
        self.assertFalse(output['permissions']['merge'])
        self.assertEqual(output['ci_status'],'SUCCESS_ON_EXACT_HEAD')

    def test_cli_error_never_exposes_private_error_detail(self):
        import contextlib
        import io
        from JoLight.delivery.github_preflight import main
        stdout=io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code=main(['--repository',REPO,'--branch',BRANCH,'--pr','33','--expected-base','main','--workflow',WORKFLOW,'--job',JOBS[0],'--job',JOBS[1]],get_json=lambda _:(_ for _ in ()).throw(RuntimeError('MY_TOKEN_IS_SECRET')))
        self.assertEqual(code,2)
        self.assertNotIn('MY_TOKEN_IS_SECRET',stdout.getvalue())
        self.assertIn('GITHUB_READ_FAILED',stdout.getvalue())


class TransportValidationTests(unittest.TestCase):
    def test_duplicate_json_and_nonfinite_constants_are_rejected(self):
        from unittest.mock import patch, MagicMock
        from JoLight.delivery.github_preflight import GitHubGetOnlyTransport
        for data in (b'{"id":1,"id":2}', b'{"value":NaN}'):
            with self.subTest(data=data):
                response=MagicMock()
                response.__enter__.return_value.read.return_value=data
                with patch("JoLight.delivery.github_preflight.build_opener") as opener:
                    opener.return_value.open.return_value=response
                    with self.assertRaises(EvidenceError):
                        GitHubGetOnlyTransport()("/repos/example-org/example-project")

    def test_invalid_token_and_route_do_not_reach_transport(self):
        from unittest.mock import patch
        from JoLight.delivery.github_preflight import GitHubGetOnlyTransport
        with patch("JoLight.delivery.github_preflight.build_opener") as opener:
            for token in ("bad\nheader", "bad token", 42):
                with self.assertRaises(EvidenceError):
                    GitHubGetOnlyTransport(token)
            for route in ("https://example.net", "/repos/example-org/../secret",
                          "/repos/example-org/project/issues/1/comments"):
                with self.assertRaises(EvidenceError):
                    GitHubGetOnlyTransport()(route)
            opener.assert_not_called()


if __name__ == '__main__':
    unittest.main()
