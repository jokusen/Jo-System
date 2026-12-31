"""One visible entry point and a confirmed, single planning-provider switch."""
import unittest
import json
import hashlib
import base64
from unittest.mock import patch

import antigravity_project as p
import project_integration as integration
import jocontrol_forms
import jocontrol_tasks
import jocontrol_view
import jotasks
import test_project_integration as f
import test_project_numeric_guards as guards
import test_project_numeric_integration as numeric

GOAL='JoDiag: Korrigiere in telemetry.layout Zeitachsen ohne darstellbare Breite. Ergänze Regressionstests. Danach verhindere nichtendliche Zeitwerte im Messdatenvergleich measure_compare.prepare mit Regressionstests.'


def codex_reply(binding,value):
    raw=json.dumps(value).encode()
    return {'binding':binding,'stdout':base64.b64encode(raw).decode(),'returncode':0,
            'output_sha256':hashlib.sha256(raw).hexdigest(),'provider':'codex'}


class SimpleAdmissionTests(unittest.TestCase):
    def test_selects_existing_scope_not_general_merge(self):
        goal,opts=p.simple_admission(GOAL)
        self.assertIn('; Danach',goal)
        self.assertTrue(opts['integrate_guards']);self.assertTrue(opts['automatic_fallback'])
        self.assertFalse(opts['decompose']);self.assertEqual(len(p.order_goals(goal,'jodiag',action=integration.GUARD_ACTION)),2)
        for text in ('JoDiag: Verbessere das GUI.','JoData: Lösche Daten.','JoDiag: Bearbeite alle offenen Aufgaben.',
                     'JoDiag: Korrigiere die Zeitachse. Danach ändere die Hardwareanbindung.',
                     'Work: JoDiag: Korrigiere numerische Zeitwerte.'):
            with self.subTest(text=text):
                _,opts=p.simple_admission(text)
                self.assertFalse(opts['integrate_guards']);self.assertFalse(opts['integrate_tests'])
        _,opts=p.simple_admission('JoDiag: Verbessere nur Tests für Diagramme.')
        self.assertTrue(opts['integrate_tests']);self.assertTrue(opts['decompose']);self.assertFalse(opts['automatic_fallback'])
        _,opts=p.simple_admission('JoData: Verbessere die Testabdeckung für Dubletten-Seitenfortschritt.')
        self.assertTrue(opts['integrate_tests']);self.assertTrue(opts['decompose'])


class SimpleFlowTests(unittest.TestCase):
    setUp=f.IntegrationTests.setUp
    row=f.IntegrationTests.row
    state=f.IntegrationTests.state
    tick=f.IntegrationTests.tick
    merge_count=f.IntegrationTests.merge_count
    remote_fixture=guards.GuardFlowTests.remote_fixture

    def admit_simple(self,goal=GOAL,automatic=True):
        self.remote_fixture();self.fixture.browser_context();self.token=self.fixture.browser_login()
        self.fields={'goal':goal,'request_id':f.NONCE,'csrf':jocontrol_forms.csrf_token(self.token)}
        if automatic:self.fields['automatic']='on'
        self.route='/development/native/plan'
        self.assertEqual(self.fixture.browser_request(self.route,self.fields)[0],401)
        self.assertEqual(self.fixture.browser_request(self.route,self.fields,token=self.token,origin='https://foreign')[0],403)
        self.assertEqual(self.fixture.browser_request(self.route,self.fields,token=self.token)[0],303)
        self.assertEqual(self.fixture.browser_request(self.route,self.fields,token=self.token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)

    def test_one_button_switches_failed_planning_and_completes_first_step(self):
        self.admit_simple()
        initial=self.state()['grant'];self.assertEqual(initial['action'],integration.GUARD_ACTION)
        self.assertEqual(initial['provider'],'codex');self.assertTrue(initial['automatic_fallback'])
        first_test=numeric.regression_text('layout','[0]','((0, 1), [])')
        plan,edit=numeric.proposal(guards.L_PATH,guards.LAYOUT,guards.L_NEW,numeric.TEST1,first_test)
        def model(binding):
            request,expected=p.turn_request(self.row(),self.state());self.assertEqual(binding,expected)
            self.calls.append(request)
            if len(self.calls)==1:
                self.assertEqual(request['provider'],'codex');raise ValueError('NATIVE_CODEX_TURN_FAILED')
            self.assertEqual(request.get('provider','gemini'),'gemini')
            return f.plans.reply(binding,plan if request['index']==0 else edit)
        self.model=model
        self.assertTrue(self.tick());self.assertEqual(self.row()['last_outcome'],'project_provider_switched')
        self.assertEqual(self.state()['grant'],initial);self.assertEqual(self.gh.writes,[])
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'edit_ready')
        self.assertNotEqual(self.calls[0]['request_id'],self.calls[1]['request_id'])
        self.assertEqual(self.calls[0]['context'],self.calls[1]['context']);self.assertEqual(self.calls[0]['goal'],self.calls[1]['goal'])
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci',self.row()['last_outcome'])
        self.gh.pre_ci=True;self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertTrue(self.tick())
        self.assertEqual(self.state()['phase'],'await_main_ci');self.assertEqual(self.merge_count(),1)
        self.assertTrue(self.tick());self.assertEqual(len(self.fixture.rows()),1)
        self.gh.main_ci=True;self.assertTrue(self.tick())
        first,second=self.fixture.rows();self.assertEqual((first['status'],second['status']),('done','queued'))
        one=p.load(first,f.fixtures.KEY);two=p.load(second,f.fixtures.KEY)
        self.assertEqual(two['grant']['order']['previous'],[p.order_receipt(one)])
        self.assertTrue(two['grant']['automatic_fallback']);self.assertEqual(two['grant']['action'],integration.GUARD_ACTION)
        self.assertEqual(p.summary(first['result'])['native_switch']['to'],'gemini')
        self.assertEqual(self.fixture.browser_request(self.route,self.fields,token=self.token)[0],303)
        self.assertEqual(len(self.fixture.rows()),2)

    def test_second_terminal_failure_stops_and_does_not_repeat(self):
        self.admit_simple()
        def model(binding):
            self.calls.append(binding);raise ValueError('NATIVE_MODEL_EXIT_NONZERO')
        self.model=model
        self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertFalse(self.tick());self.assertEqual(len(self.calls),2);self.assertEqual(self.gh.writes,[])

    def test_ambiguous_exit_never_switches(self):
        self.admit_simple()
        def model(binding):
            self.calls.append(binding);raise ValueError('NATIVE_ROOT_TURN_UNCONFIRMED')
        self.model=model
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertFalse(self.tick());self.assertEqual(len(self.calls),1);self.assertEqual(self.gh.writes,[])

    def test_manual_provider_is_not_switched(self):
        self.admit_simple('Gemini: '+GOAL)
        self.assertNotIn('automatic_fallback',self.state()['grant'])
        def model(binding):
            self.calls.append(binding);raise ValueError('NATIVE_MODEL_EXIT_NONZERO')
        self.model=model
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertFalse(self.tick());self.assertEqual(len(self.calls),1)

    def test_changed_base_stops_before_replacement_call(self):
        self.admit_simple()
        def model(binding):
            self.calls.append(binding);raise ValueError('NATIVE_MODEL_EXIT_NONZERO')
        self.model=model
        self.assertTrue(self.tick());self.gh.main='9'*40
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed');self.assertEqual(len(self.calls),1)

    def test_old_request_cannot_gain_automatic_scope(self):
        self.admit_simple('JoDiag: Korrigiere numerische Zeitwerte in telemetry.layout.',automatic=False)
        self.assertEqual(self.state()['grant']['action'],integration.DRAFT)
        self.assertEqual(self.fixture.browser_request(self.route,self.fields|{'automatic':'on'},token=self.token)[0],409)
        self.assertEqual(self.state()['grant']['action'],integration.DRAFT)

class SimpleIntentRestrictions(unittest.TestCase):
    def test_explicit_no_merge_and_read_only_goals_stay_drafts(self):
        for text in ('JoDiag: Prüfe die Zeitachse auf numerische Fehler.',
                     'JoDiag: Korrigiere die Zeitachse, aber keine automatische Übernahme.',
                     'JoDiag: Korrigiere numerische Zeitwerte nur als Entwurf.',
                     'JoDiag: Korrigiere numerische Zeitwerte, nicht übernehmen.'):
            with self.subTest(text=text):
                _,opts=p.simple_admission(text)
                self.assertFalse(opts['integrate_guards']);self.assertFalse(opts['integrate_tests'])

    def test_test_only_intent_never_selects_source_merge(self):
        for text in ('JoDiag: Verbessere nur Regressionstests für numerische Zeitwerte.',
                     'JoDiag: Korrigiere die Tests der Zeitachse, keine Codeänderungen.',
                     'JoDiag: Ergänze ausschließlich neue Regressionstests für den Messdatenvergleich.'):
            with self.subTest(text=text):
                _,opts=p.simple_admission(text)
                self.assertFalse(opts['integrate_guards']);self.assertTrue(opts['integrate_tests'])
