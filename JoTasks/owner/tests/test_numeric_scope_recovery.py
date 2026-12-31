"""One corrected, freshly bound source-and-regression proposal, no wider scope."""
import unittest
from unittest.mock import patch

import antigravity_project as p
import project_integration as integration
import jotasks
import test_project_integration as f
import test_project_numeric_guards as guards
import test_project_numeric_integration as numeric


class SourceRecoveryTests(unittest.TestCase):
    setUp=f.IntegrationTests.setUp
    row=f.IntegrationTests.row
    state=f.IntegrationTests.state
    tick=f.IntegrationTests.tick
    merge_count=f.IntegrationTests.merge_count
    remote_fixture=guards.GuardFlowTests.remote_fixture

    def prepare(self):
        self.remote_fixture()
        p.admit(jotasks.db,self.fixture.cfg,guards.FIRST,f.NONCE,session_check=lambda:True,
                origin_verified=True,key=f.fixtures.KEY,at=f.fixtures.AT,integrate_guards=True)
        raw=numeric.regression_text('layout','[0]','((0, 1), [])')
        bad=raw+'    def helper(self):\n        return 0\n'
        self.plan,self.good=numeric.proposal(guards.L_PATH,guards.LAYOUT,guards.L_NEW,numeric.TEST1,raw)
        _,self.bad=numeric.proposal(guards.L_PATH,guards.LAYOUT,guards.L_NEW,numeric.TEST1,bad)
        self.requests=[]
        self.original=self.state()['grant']
        def model(binding):
            request,expected=p.turn_request(self.row(),self.state());self.assertEqual(binding,expected)
            self.requests.append(request)
            return f.plans.reply(binding,self.plan if request['index']==0 else self.bad if len(self.requests)==2 else self.good)
        self.model=model
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'edit_ready')

    def test_corrected_source_and_test_reaches_main(self):
        self.prepare();self.assertTrue(self.tick())
        self.assertEqual(self.state()['phase'],'edit_ready');self.assertEqual(self.gh.writes,[])
        self.assertEqual(self.state()['scope_correction']['detail'],'method')
        self.assertEqual(self.state()['grant'],self.original)
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci',self.row()['last_outcome'])
        self.assertEqual(self.requests[1]['context'],self.requests[2]['context'])
        self.assertNotEqual(self.requests[1]['request_id'],self.requests[2]['request_id'])
        self.assertIn('complete permitted source correction AND',self.requests[2]['goal'])
        self.assertIn('Each class contains only test_* methods',self.requests[2]['goal'])
        self.gh.pre_ci=True;self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.gh.main_ci=True;self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'done')
        self.assertEqual(self.state()['grant'],self.original);self.assertEqual(self.merge_count(),1)

    def test_second_rejection_stops(self):
        self.prepare();self.assertTrue(self.tick());self.model=lambda b:f.plans.reply(b,self.bad)
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(self.gh.writes,[]);self.assertFalse(self.tick())

    def test_correction_does_not_allow_invalid_source(self):
        self.prepare();self.assertTrue(self.tick())
        _,bad=numeric.proposal(guards.L_PATH,guards.LAYOUT,guards.L_NEW.replace('lo+1<=lo','open("file")'),
                              numeric.TEST1,numeric.regression_text('layout','[0]','((0, 1), [])'))
        self.model=lambda b:f.plans.reply(b,bad)
        self.assertTrue(self.tick());self.assertEqual(self.row()['last_outcome'],'PROJECT_CODE_SCOPE')
        self.assertEqual(self.gh.writes,[])

    def test_base_change_prevents_retry(self):
        self.prepare();self.assertTrue(self.tick());self.gh.main='f'*40
        self.assertTrue(self.tick());self.assertEqual(self.row()['last_outcome'],'PROJECT_BASE_CHANGED')
        self.assertEqual(len(self.requests),2);self.assertEqual(self.gh.writes,[])

    def test_attended_historical_rejection_keeps_exact_grant_and_context(self):
        self.prepare()
        # Reproduce the exact old owner state: the proposal was rejected and no
        # candidate digest was stored. Its fixed diagnostic is authenticated.
        original=self.state()|{'phase':'editing'}
        _,entries=self.remote.tree(f.BASE)
        original['request']=p.prepare_turn(original,1,self.remote.source(entries,original['paths']))
        with jotasks.db() as c:
            row=p.change(c,self.row(),original,'running',f.fixtures.AT,'project_editing',f.fixtures.KEY)
            p.change(c,row,original|{'phase':'failed','reason':'PROJECT_INTEGRATION_SCOPE','scope_diagnostic':'method'},
                     'failed',f.fixtures.AT,'PROJECT_INTEGRATION_SCOPE',f.fixtures.KEY)
        self.gh.refs[self.gh.branch]=f.HEAD
        with self.assertRaisesRegex(ValueError,'PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE'):
            p.resume_rejected_source_test(jotasks.db,self.fixture.cfg,self.row()['id'],key=f.fixtures.KEY,at=f.fixtures.AT,github=self.remote)
        self.gh.refs.clear()
        fresh=p.resume_rejected_source_test(jotasks.db,self.fixture.cfg,self.row()['id'],key=f.fixtures.KEY,at=f.fixtures.AT,github=self.remote)
        self.assertNotEqual(fresh,original['request']['request_id']);self.assertEqual(self.state()['grant'],self.original)
        self.assertIsNone(self.state()['scope_correction']['candidate_sha256'])
        self.assertEqual(self.state()['scope_correction']['detail'],'method')
        self.model=lambda b:f.plans.reply(b,self.good)
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci',self.row()['last_outcome'])
        with self.assertRaisesRegex(ValueError,'PROJECT_SCOPE_CORRECTION_NOT_ELIGIBLE'):
            p.resume_rejected_source_test(jotasks.db,self.fixture.cfg,self.row()['id'],key=f.fixtures.KEY,at=f.fixtures.AT,github=self.remote)

    def test_returned_edit_context_error_is_corrected_once(self):
        self.prepare()
        bad={'status':'ready','reason':'','edits':[{'path':guards.L_PATH,'old':'missing snippet','new':'changed'}]}
        self.model=lambda b:f.plans.reply(b,bad)
        self.assertTrue(self.tick());self.assertEqual(self.state()['scope_correction']['detail'],'edit_context')
        self.assertEqual(self.gh.writes,[])
        self.model=lambda b:f.plans.reply(b,self.good)
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci')

    def test_source_scope_rejection_can_be_corrected_but_not_merged_unchecked(self):
        self.prepare()
        _,bad=numeric.proposal(guards.L_PATH,guards.LAYOUT,guards.L_NEW.replace('lo+1<=lo','open("file")'),
                              numeric.TEST1,numeric.regression_text('layout','[0]','((0, 1), [])'))
        self.model=lambda b:f.plans.reply(b,bad)
        self.assertTrue(self.tick());self.assertEqual(self.state()['scope_correction']['detail'],'source_scope')
        self.assertEqual(self.gh.writes,[])
        self.model=lambda b:f.plans.reply(b,bad)
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed');self.assertEqual(self.gh.writes,[])

    def test_unsupported_and_uncertain_responses_do_not_trigger_correction(self):
        self.prepare()
        self.model=lambda b:f.plans.reply(b,{'status':'unsupported','reason':'outside scope','edits':[]})
        self.assertTrue(self.tick());self.assertEqual(self.row()['last_outcome'],'PROJECT_GOAL_UNSUPPORTED')
        self.assertNotIn('scope_correction',self.state());self.assertEqual(self.gh.writes,[])

    def test_long_accepted_goals_have_space_for_every_retry_hint(self):
        for action in integration.SOURCE_ACTIONS:
            prefix='JoDiag: '
            n=p.profile.PLAN_LIMIT-len(integration.SCOPES[action]['instruction'].encode())-len(prefix)
            goal=prefix+'x'*n
            for detail in integration.SOURCE_CORRECTION_DETAILS:
                with self.subTest(action=action,detail=detail):
                    fixed=integration.source_retry_goal({'action':action,'goal':goal},detail)
                    self.assertTrue(fixed.startswith(goal))
                    self.assertLessEqual(len(fixed.encode()),p.profile.PLAN_LIMIT)
