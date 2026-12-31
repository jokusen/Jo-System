"""New guard permission is versioned, bounded and tested with the existing owner."""
import unittest
from unittest.mock import patch

import antigravity_project as p
import project_integration as integration
import jocontrol_forms
import jocontrol_tasks
import jotasks
import test_project_integration as f
import test_project_numeric_integration as numeric

LAYOUT = 'import math\ndef layout(xs):\n    lo,hi=min(xs),max(xs)\n    return (lo, hi if hi>lo else lo+1), []\n'
COMPARE = 'import math\ndef prepare(data):\n    lo,hi,shift,scale=0,1,0,1\n    combined=data\n    metadata={}\n    return combined,metadata\n'
L_PATH='jodiag/telemetry.py'
C_PATH='jodiag/measure_compare.py'
L_GUARD='    if hi==lo and lo+1<=lo:\n        raise ValueError("Time axis has no representable width")\n'
C_GUARD='    if any(not math.isfinite(x) for s in combined for x,y in s.points):\n        raise ValueError("Nonfinite transformed time")\n'
L_NEW=LAYOUT.replace('    return ',L_GUARD+'    return ')
C_NEW=COMPARE.replace('    metadata=',C_GUARD+'    metadata=')
FIRST='Gemini: JoDiag: Weise nicht darstellbare Diagramm-Zeitachsen kontrolliert ab.'
SECOND='Weise nichtendliche transformierte Zeitwerte im Messdatenvergleich kontrolliert ab.'


class GuardGrammarTests(unittest.TestCase):
    def test_allowed_guards_preserve_all_existing_statements(self):
        self.assertTrue(integration.guard_source_change(L_PATH,LAYOUT,L_NEW))
        self.assertTrue(integration.guard_source_change(C_PATH,COMPARE,C_NEW))
        for path,base,new in ((L_PATH,LAYOUT,L_NEW),(C_PATH,COMPARE,C_NEW)):
            with self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
                integration.numeric_source_change(path,base,new)

    def test_guard_does_not_allow_new_calls_writes_or_changed_original_logic(self):
        for bad in (L_NEW.replace('lo+1<=lo','open("file")'),
                    L_NEW.replace('lo+1<=lo','lo**2<=lo'),
                    L_NEW.replace('lo+1<=lo','lo/hi<=lo'),
                    L_NEW.replace('lo+1<=lo','lo.__class__==hi'),
                    L_NEW.replace('lo+1<=lo','(hi:=0)<=lo'),
                    L_NEW.replace('raise ValueError("Time axis has no representable width")','hi=1'),
                    L_NEW.replace('return (lo, hi','return (0, hi'),
                    L_NEW.replace('import math','import os\nimport math'),
                    L_NEW+'\nprint(1)\n',
                    LAYOUT.replace('    lo,hi=',L_GUARD+'    lo,hi='),
                    L_NEW.replace('raise ValueError','raise RuntimeError')):
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
                integration.guard_source_change(L_PATH,LAYOUT,bad)
        for bad in (C_NEW.replace('for s in combined','for s in data'),
                    C_NEW.replace('in s.points','in s.__dict__'),
                    C_NEW.replace('math.isfinite(x)','open(x)'),
                    C_NEW.replace('math.isfinite(x)','math.isfinite(y)'),
                    C_NEW.replace('metadata={}','metadata={"bad":1}')):
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
                integration.guard_source_change(C_PATH,COMPARE,bad)

    def test_versioned_candidate_preserves_numeric_scope_and_new_test_requirement(self):
        ctx={L_PATH:LAYOUT,numeric.TEST1:None}
        test=numeric.regression_text('layout','[0]','((0, 1), [])')
        changes={L_PATH:L_NEW,numeric.TEST1:test}
        integration.candidate_scope({'grant':{'action':integration.GUARD_ACTION}},changes,ctx)
        with self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
            integration.candidate_scope({'grant':{'action':integration.CODE_ACTION}},changes,ctx)
        with self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
            integration.candidate_scope({'grant':{'action':integration.GUARD_ACTION}},{L_PATH:L_NEW},ctx)
        integration.candidate_scope({'grant':{'action':integration.GUARD_ACTION}},
            {L_PATH:LAYOUT.replace('lo+1','lo+2'),numeric.TEST1:test},ctx)


class GuardFlowTests(unittest.TestCase):
    setUp=f.IntegrationTests.setUp
    row=f.IntegrationTests.row
    state=f.IntegrationTests.state
    tick=f.IntegrationTests.tick
    merge_count=f.IntegrationTests.merge_count

    def remote_fixture(self,extra=None,**kwargs):
        files={L_PATH:LAYOUT,C_PATH:COMPARE,'jodiag/measure_import.py':numeric.IMPORT}
        files.update(extra or {})
        self.gh=f.FakeGitHub(extra=files,**kwargs)
        self.remote=p.GitHub('jodiag',self.gh)

    def admit_order(self):
        self.remote_fixture();self.fixture.browser_context();self.token=self.fixture.browser_login()
        self.fields={'goal':FIRST+'; danach '+SECOND,'request_id':f.NONCE,'integrate_guards':'on',
                     'csrf':jocontrol_forms.csrf_token(self.token)}
        route='/development/native/plan'
        self.assertEqual(self.fixture.browser_request(route,self.fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=self.token,origin='https://foreign')[0],403)
        self.assertEqual(self.fixture.browser_request(route,self.fields|{'integrate_code':'on'},token=self.token)[0],409)
        self.assertEqual(self.fixture.browser_request(route,self.fields|{'integrate_tests':'on'},token=self.token)[0],409)
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=self.token)[0],303)
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=self.token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertEqual(self.state()['grant']['action'],integration.GUARD_ACTION)
        self.assertTrue(p.summary(self.row()['result'])['numeric_guard_integration'])
        test=numeric.regression_text('layout','[0]','((0, 1), [])')
        self.first_test=test
        a,b=numeric.proposal(L_PATH,LAYOUT,L_NEW,numeric.TEST1,test)
        def model(binding):
            self.calls.append(binding)
            request,expected=p.turn_request(self.row(),self.state())
            self.assertEqual(binding,expected)
            self.assertIn('Protected numeric correction v2',request['goal'])
            return f.plans.reply(binding,a if request['index']==0 else b)
        self.model=model
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'edit_ready')
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci',self.row()['last_outcome'])

    def to_main_wait(self):
        self.admit_order();self.gh.pre_ci=True
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_ready')
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_observe')
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_main_ci')

    def test_two_guard_changes_one_admission_and_two_exact_main_proofs(self):
        self.to_main_wait();self.assertTrue(self.tick());self.assertEqual(len(self.fixture.rows()),1)
        self.gh.main_ci=True;self.assertTrue(self.tick())
        first,second=self.fixture.rows();self.assertEqual((first['status'],second['status']),('done','queued'))
        one=p.load(first,f.fixtures.KEY);two=p.load(second,f.fixtures.KEY)
        self.assertEqual(two['grant']['order']['previous'],[p.order_receipt(one)])
        self.assertEqual(two['grant']['action'],integration.GUARD_ACTION)
        with patch.multiple(f,BASE=f.MERGE,HEAD='4'*40,MERGE='5'*40,NONCE=two['grant']['nonce']):
            self.remote_fixture({L_PATH:L_NEW,numeric.TEST1:self.first_test},pr_number=17,pre_run=33,main_run=44)
            a,b=numeric.proposal(C_PATH,COMPARE,C_NEW,numeric.TEST2,numeric.regression_text('prepare','[]','([], {})'))
            def model(binding):
                self.calls.append(binding)
                row=self.fixture.rows()[-1];state=p.load(row,f.fixtures.KEY)
                request,expected=p.turn_request(row,state)
                self.assertEqual(binding,expected);self.assertEqual(state['base'],f.BASE)
                return f.plans.reply(binding,a if request['index']==0 else b)
            self.model=model
            self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.gh.pre_ci=True;self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
            self.gh.main_ci=True;self.assertTrue(self.tick());self.assertEqual(self.merge_count(),1)
        rows=self.fixture.rows();self.assertEqual([r['status'] for r in rows],['done','done'])
        self.assertEqual(p.load(rows[-1],f.fixtures.KEY)['main_proof'],{'run':44,'attempt':1,'passed':True})
        self.assertEqual(len(jocontrol_tasks.tasks_snapshot(jotasks.DB)['current_development']['native_project']['order']['completed']),2)
        self.assertEqual(len(self.calls),4)

    def test_main_failure_prepares_rollback_without_successor(self):
        self.to_main_wait();self.gh.main_ci=True;self.gh.main_failed=True
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'rollback_ready')
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(len(self.fixture.rows()),1);self.assertEqual(self.merge_count(),1)
        self.assertTrue(self.gh.pulls[8]['draft'])

    def test_old_code_grant_cannot_be_upgraded(self):
        self.remote_fixture();self.fixture.browser_context();token=self.fixture.browser_login()
        fields={'goal':FIRST,'request_id':f.NONCE,'integrate_code':'on','csrf':jocontrol_forms.csrf_token(token)}
        route='/development/native/plan'
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(self.state()['grant']['action'],integration.CODE_ACTION)
        changed={k:v for k,v in fields.items() if k!='integrate_code'}|{'integrate_guards':'on'}
        self.assertEqual(self.fixture.browser_request(route,changed,token=token)[0],409)
        self.assertEqual(self.state()['grant']['action'],integration.CODE_ACTION)
