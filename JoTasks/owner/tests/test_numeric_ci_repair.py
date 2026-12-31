"""One exact failed-PR source repair; no changing acceptance tests or scope."""
import copy
import unittest
from unittest.mock import patch

import antigravity_project as p
import project_integration as integration
import jotasks
import test_project_integration as f
import test_project_numeric_guards as guards
import test_project_numeric_integration as numeric

REVISED='7'*40
DIAGNOSTICS=['FAIL:test_numeric_layout.NumericRegression.test_numeric_result']
L_FIXED=guards.L_NEW.replace('lo+1<=lo','lo+1==lo')


class RevisionGitHub(f.FakeGitHub):
    def _api(self,repo,path,payload=None,absent=False,method=None):
        if payload is not None and path=='git/commits' and payload['parents']==[f.HEAD]:
            self.writes.append((path,copy.deepcopy(payload),method))
            self.commits[REVISED]={'sha':REVISED,'tree':{'sha':payload['tree']},'parents':[{'sha':f.HEAD}]}
            return copy.deepcopy(self.commits[REVISED])
        if payload is not None and path=='git/refs/heads/'+self.branch:
            assert method=='PATCH' and payload=={'sha':REVISED,'force':False}
            assert self.refs[self.branch]==f.HEAD
            self.writes.append((path,copy.deepcopy(payload),method))
            self.refs[self.branch]=REVISED;self.pulls[self.pr_number]['head']['sha']=REVISED
            self.pre_ci=False
            return {'object':{'sha':REVISED}}
        return super()._api(repo,path,payload,absent,method)


class NumericCIRepairTests(unittest.TestCase):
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
        self.gh=RevisionGitHub(extra=files,**kwargs)
        self.remote=p.GitHub('jodiag',self.gh)
        self.diagnostic=self.enterContext(patch.object(self.remote,'diagnostics',return_value=DIAGNOSTICS))

    def fail_ci(self):
        self.admit_order();self.gh.pre_ci=True;self.gh.pre_failed=True
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'repair_ready')
        self.assertEqual(self.state()['repair_history'][0]['diagnostics'],DIAGNOSTICS)
        self.original=self.state()['grant'];self.original_head=self.state()['delivery']['head']

    def propose(self,edits):
        def model(binding):
            self.calls.append(binding)
            request,expected=p.turn_request(self.row(),self.state());self.assertEqual(binding,expected)
            self.assertEqual(request['base'],self.original_head)
            self.assertIn('Keep ALL tests',request['goal'])
            return f.plans.reply(binding,{'status':'ready','reason':'','edits':edits})
        self.model=model

    def test_exact_revision_preserves_test_blob_and_completes_order_step(self):
        self.fail_ci()
        _,old=self.remote.tree(self.original_head)
        old_test=next(x for x in old if x['path']==numeric.TEST1)
        self.propose([{'path':guards.L_PATH,'old':'lo+1<=lo','new':'lo+1==lo'}])
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci',self.row()['last_outcome'])
        self.assertEqual(self.state()['delivery']['head'],REVISED)
        _,after=self.remote.tree(REVISED)
        self.assertEqual(next(x for x in after if x['path']==numeric.TEST1),old_test)
        self.assertEqual(self.state()['grant'],self.original)
        self.assertEqual(len([w for w in self.gh.writes if w[2]=='PATCH']),1)
        self.assertEqual(len(self.gh.pulls),1);self.assertEqual(self.merge_count(),0)
        with patch.object(f,'HEAD',REVISED):
            self.gh.pre_ci=True;self.gh.pre_failed=False;self.gh.pre_run+=100
            self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_ready')
            self.assertTrue(self.tick());self.assertTrue(self.tick());self.gh.main_ci=True;self.assertTrue(self.tick())
        self.assertEqual([r['status'] for r in self.fixture.rows()],['done','queued'])
        self.assertEqual(self.merge_count(),1);self.assertEqual(len(self.calls),3)

    def test_new_regression_file_cannot_be_modified_to_make_ci_pass(self):
        self.fail_ci();before=list(self.gh.writes)
        self.propose([{'path':numeric.TEST1,'old':'((0, 1), [])','new':'result'}])
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(self.gh.writes,before);self.assertEqual(self.merge_count(),0)

    def test_unrelated_source_and_reverting_source_change_are_rejected(self):
        self.fail_ci();before=list(self.gh.writes)
        self.propose([{'path':guards.L_PATH,'old':guards.L_GUARD,'new':''}])
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(self.gh.writes,before)

    def test_second_failed_revision_stops_without_another_model(self):
        self.fail_ci();self.propose([{'path':guards.L_PATH,'old':'lo+1<=lo','new':'lo+1==lo'}])
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci')
        with patch.object(f,'HEAD',REVISED):
            self.gh.pre_ci=True;self.gh.pre_run+=100
            self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(len(self.calls),3);self.assertEqual(self.merge_count(),0)
        self.assertFalse(self.tick())

    def test_ci_repair_prompt_keeps_long_goal_and_original_scope(self):
        for action in integration.SOURCE_ACTIONS:
            prefix='JoDiag: '
            n=p.profile.PLAN_LIMIT-len(integration.SCOPES[action]['instruction'].encode())-len(prefix)
            goal=prefix+'x'*n
            result=integration.source_ci_repair_goal({'action':action,'goal':goal},DIAGNOSTICS)
            self.assertTrue(result.startswith(goal));self.assertIn('Keep ALL tests',result)
            self.assertLessEqual(len(result.encode()),p.profile.PLAN_LIMIT)

    def test_complete_order_survives_ci_repair_then_rejected_test_proposal(self):
        self.fail_ci();self.propose([{'path':guards.L_PATH,'old':'lo+1<=lo','new':'lo+1==lo'}])
        self.assertTrue(self.tick());self.assertEqual(self.state()['delivery']['head'],REVISED)
        with patch.object(f,'HEAD',REVISED):
            self.gh.pre_ci=True;self.gh.pre_failed=False;self.gh.pre_run+=100
            self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.gh.main_ci=True;self.assertTrue(self.tick())
        first,second=self.fixture.rows();one=p.load(first,f.fixtures.KEY);two=p.load(second,f.fixtures.KEY)
        self.assertEqual((first['status'],second['status']),('done','queued'))
        self.assertEqual(two['grant']['order']['previous'],[p.order_receipt(one)])
        original=two['grant'];self.row=lambda:self.fixture.rows()[-1]
        with patch.multiple(f,BASE=f.MERGE,HEAD='4'*40,MERGE='5'*40,NONCE=original['nonce']):
            self.remote_fixture({guards.L_PATH:L_FIXED,numeric.TEST1:self.first_test},pr_number=17,pre_run=33,main_run=44)
            raw=numeric.regression_text('prepare','[]','([], {})')
            plan,good=numeric.proposal(guards.C_PATH,guards.COMPARE,guards.C_NEW,numeric.TEST2,raw)
            _,bad=numeric.proposal(guards.C_PATH,guards.COMPARE,guards.C_NEW,numeric.TEST2,raw+'    def helper(self):\n        return 0\n')
            requests=[]
            def model(binding):
                request,expected=p.turn_request(self.row(),self.state());self.assertEqual(binding,expected)
                requests.append(request);self.calls.append(binding)
                return f.plans.reply(binding,plan if request['index']==0 else bad if len(requests)==2 else good)
            self.model=model
            self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertEqual(self.state()['scope_correction']['detail'],'method')
            self.assertEqual(self.gh.writes,[]);self.assertEqual(self.state()['grant'],original)
            self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci')
            self.assertEqual(requests[1]['context'],requests[2]['context']);self.assertNotEqual(requests[1]['request_id'],requests[2]['request_id'])
            self.gh.pre_ci=True;self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.gh.main_ci=True;self.assertTrue(self.tick());self.assertEqual(self.merge_count(),1)
        self.assertEqual([r['status'] for r in self.fixture.rows()],['done','done'])
        self.assertEqual(len(p.summary(self.row()['result'])['order']['completed']),2)
        self.assertEqual(len(self.calls),6)

    def test_unrelated_source_is_not_added_to_revision(self):
        self.fail_ci();before=list(self.gh.writes)
        self.propose([{'path':guards.C_PATH,'old':guards.COMPARE,'new':guards.C_NEW}])
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(self.gh.writes,before)
