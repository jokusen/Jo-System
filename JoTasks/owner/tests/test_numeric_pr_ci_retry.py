"""Exact Windows setup-only retry for the already published numeric proposal."""
import unittest
import copy
from unittest.mock import patch

import antigravity_project as p
import project_integration as integration
import jotasks
import test_project_integration as f
import test_project_numeric_guards as guards


class SetupFailureGitHub(f.FakeGitHub):
    def __init__(self,**kw):
        super().__init__(**kw)
        self.pre_attempt=1;self.pre_pending=False;self.pre_setup_only=True
        self.pre_rerun_unobserved=False;self.pre_lost_reply=False
        self.pre_extra_step=False;self.pre_foreign_attempt=False

    def _api(self,repo,path,payload=None,absent=False,method=None):
        if payload is None and path.startswith('actions/workflows/') and 'event=pull_request' in path:
            result=super()._api(repo,path,payload,absent,method)
            for run in result['workflow_runs']:
                run['run_attempt']=self.pre_attempt
                if self.pre_pending:run['status']='in_progress'
            return result
        if payload is None and path.startswith(f'actions/runs/{self.pre_run}/attempts/'):
            result=super()._api(repo,path,payload,absent,method)
            for job in result['jobs']:
                job['conclusion']='failure' if self.pre_failed and (job['name']=='windows' if self.pre_setup_only else job['name']==self.policy['ci_jobs'][0]) else 'success'
                if job['name']=='windows' and self.pre_setup_only:
                    job['steps']=[{'name':'Set up job','number':1,'status':'completed','conclusion':'failure'}]
                    if self.pre_extra_step:job['steps'].append({'name':'Run tests','number':2,'status':'completed','conclusion':'failure'})
                if self.pre_foreign_attempt:job['run_attempt']=99
            return result
        if path==f'actions/runs/{self.pre_run}/rerun' and payload is not None:
            assert method=='POST' and payload=={} and self.pre_attempt==1
            self.writes.append((path,copy.deepcopy(payload),method))
            if not self.pre_rerun_unobserved:self.pre_attempt=2;self.pre_pending=True
            if self.pre_lost_reply:raise RuntimeError('GITHUB_REQUEST_FAILED')
            return {}
        return super()._api(repo,path,payload,absent,method)


class NumericPRRetryTests(unittest.TestCase):
    setUp=f.IntegrationTests.setUp
    row=f.IntegrationTests.row
    state=f.IntegrationTests.state
    tick=f.IntegrationTests.tick
    merge_count=f.IntegrationTests.merge_count
    admit_order=guards.GuardFlowTests.admit_order

    def remote_fixture(self,extra=None,**kwargs):
        files={guards.L_PATH:guards.LAYOUT,guards.C_PATH:guards.COMPARE,
               'jodiag/measure_import.py':'def validate(data): return 1\n'}
        files.update(extra or {})
        self.gh=SetupFailureGitHub(extra=files,**kwargs)
        self.remote=p.GitHub('jodiag',self.gh)
        self.enterContext(patch.object(self.remote,'diagnostics',return_value=[]))

    def reruns(self):return [w for w in self.gh.writes if w[0].endswith('/rerun')]

    def fail_setup(self):
        self.admit_order();self.gh.pre_ci=True;self.gh.pre_failed=True

    def test_setup_only_retry_then_exact_successful_merge_and_successor(self):
        self.fail_setup();self.assertTrue(self.tick())
        self.assertEqual(self.state()['phase'],'await_ci');self.assertEqual(len(self.reruns()),1)
        self.assertEqual(self.merge_count(),0);self.assertEqual(len(self.calls),2)
        self.assertTrue(self.tick());self.assertEqual(self.merge_count(),0)
        self.gh.pre_pending=False;self.gh.pre_failed=False
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_ready')
        self.assertEqual(self.state()['proof']['attempt'],2)
        self.assertTrue(self.tick());self.assertTrue(self.tick());self.gh.main_ci=True;self.assertTrue(self.tick())
        first,second=self.fixture.rows();self.assertEqual((first['status'],second['status']),('done','queued'))
        self.assertEqual(len(self.reruns()),1);self.assertEqual(self.merge_count(),1)

    def test_lost_rerun_reply_and_restart_never_replay(self):
        self.fail_setup();self.gh.pre_rerun_unobserved=True;self.gh.pre_lost_reply=True
        self.assertTrue(self.tick());self.assertEqual(len(self.reruns()),1)
        with jotasks.db() as c:
            c.execute("UPDATE jobs SET status='running' WHERE id=?",(self.row()['id'],));p.recover(c,f.fixtures.AT)
        self.assertEqual(self.row()['status'],'queued');self.assertTrue(self.tick());self.assertEqual(len(self.reruns()),1)
        self.clock+=1801;self.assertTrue(self.tick());self.assertEqual(self.row()['last_outcome'],'PROJECT_PR_CI_RERUN_UNCONFIRMED')
        self.assertEqual(self.merge_count(),0);self.assertEqual(len(self.fixture.rows()),1)

    def test_real_test_failure_and_extra_failed_step_do_not_rerun(self):
        self.fail_setup();self.gh.pre_extra_step=True
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(self.reruns(),[]);self.assertEqual(self.merge_count(),0)

    def test_second_setup_failure_is_not_retried(self):
        self.fail_setup();self.assertTrue(self.tick());self.gh.pre_pending=False
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(len(self.reruns()),1);self.assertEqual(self.merge_count(),0)

    def test_foreign_attempt_never_reruns_or_merges(self):
        self.fail_setup();self.gh.pre_foreign_attempt=True
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed');self.assertEqual(self.reruns(),[])
