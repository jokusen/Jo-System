"""Bounded source integration: authenticated, pinned, offline synthetic tests only."""
import unittest
from unittest.mock import patch

import antigravity_project as p
import project_integration as integration
import jocontrol_forms
import jocontrol_tasks
import jocontrol_view
import jotasks
import test_project_integration as f


LAYOUT="def layout(s):\n    return (0, 1), []\n"
IMPORT="def validate(data):\n    return 1\n"
COMPARE="def prepare(data):\n    return 3\n"
FIRST="Gemini: JoDiag: korrigiere die numerische Grenze in layout."
SECOND="korrigiere den Zahlenwert in prepare."
TEST1="tests/test_numeric_layout.py"
TEST2="tests/test_numeric_prepare.py"


def regression_text(function,argument,expected):
    module="telemetry" if function=="layout" else "measure_compare"
    return (f"import unittest\nfrom jodiag.{module} import {function}\n"
            f"class NumericRegression(unittest.TestCase):\n    def test_numeric_result(self):\n"
            f"        result = {function}({argument})\n        self.assertEqual(result, {expected})\n")


def proposal(path,old,new,test,source):
    return ({"status":"ready","reason":"","paths":[path,test]},
            {"status":"ready","reason":"","edits":[{"path":path,"old":old,"new":new},
                    {"path":test,"old":"","new":source}]})


class NumericIntegrationTests(unittest.TestCase):
    setUp=f.IntegrationTests.setUp
    row=f.IntegrationTests.row
    state=f.IntegrationTests.state
    tick=f.IntegrationTests.tick
    merge_count=f.IntegrationTests.merge_count

    def remote_fixture(self,extra=None,**kwargs):
        files={"jodiag/telemetry.py":LAYOUT,"jodiag/measure_import.py":IMPORT,
               "jodiag/measure_compare.py":COMPARE}
        files.update(extra or {})
        self.gh=f.FakeGitHub(extra=files,**kwargs)
        self.remote=p.GitHub("jodiag",self.gh)

    def test_numeric_shape_only_allows_existing_number_and_operator_changes(self):
        path="jodiag/telemetry.py"
        base='import math\ndef layout(s):\n    if len(s)>4: raise ValueError("bad")\n    return 1+2\n'
        self.assertTrue(integration.numeric_source_change(path,base,base.replace('>4','>=5').replace('1+2','1*2')))
        for changed in (base.replace('import math','import os'),base.replace('return 1+2','return open("file")'),
                        base.replace('def layout(s):','def layout(s=2):'),base.replace('len(s)>4','True'),
                        base.replace('return 1+2','return 10**20'),base.replace('return 1+2','return 10000000000000+2'),
                        base.replace('return 1+2','return 1+2\n    x=1'),base+'\nprint(1)\n',
                        base.replace('"bad"','"ok"'),base.replace('layout','segments'),
                        "# coding: unicode_escape\n"+base.replace('return 1+2','return 1+3 # \\nprint(7)')):
            with self.subTest(changed=changed),self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
                integration.numeric_source_change(path,base,changed)
        for path,source in (("jodiag/measure_import.py","def load(path):\n    return 1\n"),
                            ("jodiag/telemetry.py","def layout(s):\n    return s=='test'\n")):
            changed=source.replace('return 1','return 2').replace('==','!=')
            with self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
                integration.numeric_source_change(path,source,changed)

    def test_code_candidate_scope_requires_new_test_and_real_source_delta(self):
        context={"jodiag/telemetry.py":LAYOUT,TEST1:None,"tests/test_existing.py":"import unittest\n"}
        state={"grant":{"action":integration.CODE_ACTION}}
        test=regression_text('layout','[]','((0, 2), [])')
        valid={"jodiag/telemetry.py":LAYOUT.replace('0, 1','0, 2'),TEST1:test}
        integration.candidate_scope(state,valid,context)
        for files in ({TEST1:test},{"jodiag/telemetry.py":valid["jodiag/telemetry.py"]},
                      valid|{"tests/test_existing.py":"import os\n"},
                      valid|{"jodiag/gui.py":"x=1"},
                      valid|{"jodiag/telemetry.py":LAYOUT+"\n# only comments\n"}):
            with self.subTest(files=list(files)),self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
                integration.candidate_scope(state,files,context)

    def admit_order(self):
        self.remote_fixture()
        self.fixture.browser_context();token=self.fixture.browser_login()
        self.token=token
        self.fields={"goal":FIRST+"; danach "+SECOND,"request_id":f.NONCE,"integrate_code":"on",
                     "csrf":jocontrol_forms.csrf_token(token)}
        route="/development/native/plan"
        self.assertEqual(self.fixture.browser_request(route,self.fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.fixture.browser_request(route,self.fields|{"integrate_tests":"on"},token=token)[0],409)
        self.assertEqual(self.fixture.browser_request(route,self.fields|{"decompose_tests":"on"},token=token)[0],409)
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=token)[0],303)
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)
        self.assertEqual(self.state()["grant"]["action"],integration.CODE_ACTION)
        self.assertEqual(p.summary(self.row()["result"])["numeric_code_integration"],True)
        a,b=proposal("jodiag/telemetry.py","0, 1","0, 2",TEST1,regression_text('layout','[]','((0, 2), [])'))
        def model(binding):
            self.calls.append(binding)
            request,expected=p.turn_request(self.row(),self.state())
            self.assertEqual(binding,expected)
            self.assertIn('Protected numeric-fix scope',request['goal'])
            return f.plans.reply(binding,a if request['index']==0 else b)
        self.model=model
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'edit_ready')
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci',self.row()['last_outcome'])
        self.assertFalse(self.gh.pulls[7]['draft'])

    def to_main_wait(self):
        self.admit_order();self.gh.pre_ci=True
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_ready')
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_observe')
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_main_ci')
        self.assertEqual(self.merge_count(),1)

    def test_two_source_changes_one_admission_and_exact_main_proofs(self):
        self.to_main_wait();self.assertTrue(self.tick());self.assertEqual(len(self.fixture.rows()),1)
        self.gh.main_ci=True;self.assertTrue(self.tick())
        first,second=self.fixture.rows();self.assertEqual((first['status'],second['status']),('done','queued'))
        one=p.load(first,f.fixtures.KEY);two=p.load(second,f.fixtures.KEY)
        self.assertEqual(two['grant']['order']['previous'],[p.order_receipt(one)])
        self.assertEqual(two['grant']['action'],integration.CODE_ACTION)
        self.assertEqual(two['grant']['goal'],'Gemini: JoDiag: '+SECOND)
        self.assertEqual(self.fixture.browser_request('/development/native/plan',self.fields,token=self.token)[0],303)
        self.assertEqual(len(self.fixture.rows()),2)
        with patch.multiple(f,BASE=f.MERGE,HEAD='4'*40,MERGE='5'*40,NONCE=two['grant']['nonce']):
            self.remote_fixture({"jodiag/telemetry.py":LAYOUT.replace('0, 1','0, 2'),
                                 TEST1:regression_text('layout','[]','((0, 2), [])')},pr_number=17,pre_run=33,main_run=44)
            a,b=proposal('jodiag/measure_compare.py','return 3','return 4',TEST2,regression_text('prepare','{}','4'))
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
        last=p.load(rows[-1],f.fixtures.KEY);self.assertEqual(last['main_proof'],{'run':44,'attempt':1,'passed':True})
        summary=jocontrol_tasks.tasks_snapshot(jotasks.DB)['current_development']['native_project']
        self.assertEqual(len(summary['order']['completed']),2)
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),f.pages.PLANNER,f.pages.PROVIDERS,csrf='synthetic').decode()
        self.assertIn('begrenzte JoDiag-Offline-Zahlenkorrektur',html)
        self.assertIn('Gesamtauftrag abgeschlossen',html);self.assertEqual(len(self.calls),4)

    def test_failed_pr_ci_does_not_merge_or_start_successor(self):
        self.admit_order();self.gh.pre_ci=True;self.gh.pre_failed=True
        # No confirmed test identifiers: still stop without a model retry.
        with patch.object(self.remote,'diagnostics',return_value=[]):
            self.assertTrue(self.tick())
        self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(len(self.fixture.rows()),1);self.assertEqual(self.merge_count(),0)
        self.assertFalse(self.tick())

    def test_main_failure_prepares_rollback_without_successor(self):
        self.to_main_wait();self.gh.main_ci=True;self.gh.main_failed=True
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'rollback_ready')
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(len(self.fixture.rows()),1);self.assertEqual(self.merge_count(),1)
        self.assertTrue(self.gh.pulls[8]['draft'])

    def test_protection_drift_blocks_merge_and_successor(self):
        self.admit_order();self.gh.pre_ci=True;self.assertTrue(self.tick());self.gh.strict=False
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(self.merge_count(),0);self.assertEqual(len(self.fixture.rows()),1)

    def test_existing_draft_grant_cannot_be_upgraded(self):
        self.remote_fixture();self.fixture.browser_context();token=self.fixture.browser_login()
        fields={'goal':FIRST,'request_id':f.NONCE,'csrf':jocontrol_forms.csrf_token(token)}
        route='/development/native/plan'
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(self.state()['grant']['action'],integration.DRAFT)
        self.assertEqual(self.fixture.browser_request(route,fields|{'integrate_code':'on'},token=token)[0],409)
        self.assertEqual(self.state()['grant']['action'],integration.DRAFT)


if __name__=='__main__':unittest.main()
