"""Synthetic regressions for the misrouted review_page implementation task."""
import copy
import json
from html.parser import HTMLParser
import unittest
from unittest.mock import patch

import antigravity_project as p
import jocontrol_forms
import jocontrol_tasks
import jocontrol_view
import jotasks
import test_antigravity_project as f
import test_development_readonly_page as pages

GOAL=('JoData: Korrigiere in retention_catalog.review_page die Erkennung von '
      'Identitätskonflikten zwischen gültigen und teilweise ungültigen Kataloggruppen. '
      'Ergänze synthetische Regressionstests. Bestehende Schutzregeln und Löschfreigaben unverändert lassen.')


class GoalForm(HTMLParser):
    def __init__(self):
        super().__init__();self.form=None;self.goals=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='form':self.form={'action':a.get('action'),'fields':[],'buttons':[]}
        if self.form is not None:
            if tag=='textarea' and a.get('name')=='goal':self.goals.append(self.form)
            if tag=='input':self.form['fields'].append(a.get('name'))
            if tag=='button':self.form['buttons'].append((a.get('formaction',self.form['action']),a.get('name'),a.get('value')))
    def handle_endtag(self,tag):
        if tag=='form':self.form=None


class RoutingUIRegressionTests(unittest.TestCase):
    setUp=f.ProjectTests.setUp
    admit=f.ProjectTests.admit
    row=f.ProjectTests.row
    tick=f.ProjectTests.tick
    model=f.ProjectTests.model

    def render(self,**kwargs):
        return jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),pages.PLANNER,pages.PROVIDERS,csrf='synthetic',**kwargs).decode()

    def test_exact_operator_goal_enters_backlog_with_native_implementation_route(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        fields={'goal':GOAL,'request_id':f.NONCE,'csrf':jocontrol_forms.csrf_token(token)}
        self.assertEqual(self.fixture.browser_request('/development/native/backlog',fields,token=token)[0],303)
        g=p.load(self.row(),f.fixtures.KEY)['grant']
        self.assertEqual(g['provider'],'codex')
        self.assertEqual(g['routing'],{'version':4,'preferred':'codex','reason':'implementation'})
        self.assertEqual(g['action'],p.integration.DRAFT)
        self.assertIs(g['backlog'],True)
        self.assertEqual(self.row()['status'],'paused')
        self.assertEqual(self.calls,[]);self.assertEqual(self.transport.writes,[])

    def test_work_is_not_implicit_fallback_and_explicit_choice_remains(self):
        self.readiness.side_effect=lambda cfg,provider:provider=='gemini'
        self.assertEqual(p.choose_provider(self.fixture.cfg,GOAL),('gemini',{'version':4,'preferred':'codex','reason':'local-unavailable'}))
        self.readiness.reset_mock();self.readiness.side_effect=lambda cfg,provider:provider=='work'
        with self.assertRaisesRegex(ValueError,'PROJECT_PROVIDERS_UNAVAILABLE'):self.admit(GOAL)
        self.assertEqual([x.args[1] for x in self.readiness.call_args_list],['codex','gemini'])
        self.assertEqual(self.fixture.rows(),[])
        self.admit('Work: '+GOAL)
        self.assertEqual(p.load(self.row(),f.fixtures.KEY)['grant']['routing'],{'version':4,'preferred':'work','reason':'manual'})

    def test_historical_v3_route_with_review_identifier_remains_valid(self):
        self.admit(GOAL)
        row=dict(self.row());state=p.load(row,f.fixtures.KEY)
        old=copy.deepcopy(state)
        old['grant'].update(provider='work',routing={'version':3,'preferred':'work','reason':'review'})
        saved=p.signed(old,f.fixtures.KEY)
        self.assertEqual(p.load(row|{'result':json.dumps(saved)},f.fixtures.KEY)['grant'],old['grant'])
        old['grant']['routing']['version']=4
        with self.assertRaisesRegex(ValueError,'PROJECT_GRANT'):
            p.load(row|{'result':json.dumps(p.signed(old,f.fixtures.KEY))},f.fixtures.KEY)

    def test_one_goal_field_with_explicit_distinct_post_actions(self):
        html=self.render();parser=GoalForm();parser.feed(html)
        self.assertEqual(len(parser.goals),1)
        form=parser.goals[0]
        self.assertEqual(form['action'],'/development/native/backlog')
        self.assertEqual(set(form['fields']),{'csrf','request_id'})
        self.assertIn(('/development/native/backlog',None,None),form['buttons'])
        for name in ('automatic','integrate_tests','integrate_guards','decompose_tests'):
            self.assertIn(('/development/native/plan',name,'on'),form['buttons'])
        self.assertLess(html.index('Aktueller Entwicklungsauftrag'),html.index('Was soll erledigt werden?'))
        self.admit(GOAL);parser=GoalForm();parser.feed(self.render())
        self.assertEqual(len(parser.goals),1)
        self.assertEqual(parser.goals[0]['buttons'],[('/development/native/backlog',None,None)])

    def test_submitted_priority_list_visible_only_in_collapsed_history(self):
        ready={'admitted':False,'as_of':'2026-12-31','items':[GOAL], 'request_id':f.NONCE,'goal':GOAL}
        html=self.render(prepared_worklist=ready)
        self.assertIn('Vorbereitete Arbeitsliste starten',html)
        html=self.render(prepared_worklist=ready|{'admitted':True})
        primary,history=html.split('Auftragshistorie und technische Details',1)
        self.assertNotIn(GOAL,primary);self.assertNotIn('Vorbereitete Arbeitsliste starten',html)
        self.assertIn('<details><summary>Bereits eingereichte priorisierte Arbeitsliste',history)
        self.assertIn(GOAL,history)

    def test_work_reply_timeout_is_not_replayed_and_shows_specific_next_action(self):
        class WorkTimeout:
            calls=0
            def dispatch(self,cfg,request,job_id,nonce,now,checkpoint):
                self.calls+=1
                meta={'pr':262,'step':'waiting','expires_at':now+1800};checkpoint(meta);return meta
            def poll(self,meta,request,now):
                if now>meta['expires_at']:raise ValueError('PROJECT_WORK_REPLY_NOT_OBSERVED')
                return None
        work=WorkTimeout()
        with patch.object(p.work,'ready',return_value=True),patch.object(p.work,'Transport',return_value=work):
            self.admit('Work: '+GOAL)
            self.assertTrue(self.tick());self.clock+=1801
            self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
            self.assertEqual(self.row()['last_outcome'],'PROJECT_WORK_REPLY_NOT_OBSERVED')
            self.assertFalse(self.tick());self.assertEqual(work.calls,1)
        self.assertEqual(len(self.fixture.rows()),1);self.assertEqual(self.calls,[]);self.assertEqual(self.transport.writes,[])
        primary=self.render().split('Auftragshistorie und technische Details',1)[0]
        self.assertIn('Work-Rückmeldung fehlt',primary)
        self.assertIn('Prüfe die vorhandene Work-Übergabe und den Laufbericht',primary)
        self.assertIn('https://github.com/jo-reference-owner/JoTasks/pull/262',primary)
        self.assertNotIn('Keine bestätigte Fehler- oder Pausenursache',primary)
        self.assertNotIn('Nächster Schritt (nur Empfehlung)',primary)


if __name__=='__main__':unittest.main()
