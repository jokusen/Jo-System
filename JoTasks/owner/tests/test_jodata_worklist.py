"""JoData exact pure input guards and one explicit ordered cross-project grant."""
import unittest
import copy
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
from test_simple_native_admission import codex_reply

SOURCE_PATH=integration.DATA_SOURCE_PATH
SOURCE='''def duplicate_next_page(phase, cursor, rows, processed, *, limit=240):
    """Advance only across groups whose bounded review has finished."""
    if not 0 <= processed <= len(rows):
        raise ValueError("DUPLICATE_PAGE_PROGRESS")
    if phase == "priority":
        return {"next_phase":"sweep", "next_group_cursor":None,
                "sweep_reached_end":False}
    if processed == len(rows) and len(rows) < limit:
        return {"next_phase":"priority", "next_group_cursor":None,
                "sweep_reached_end":True}
    return {"next_phase":"sweep",
            "next_group_cursor":list(rows[processed-1][:2]) if processed else cursor,
            "sweep_reached_end":False}
'''
PROGRESS=SOURCE.replace('if not 0 <= processed','if type(processed) is not int or not 0 <= processed')
PHASE=PROGRESS.replace('    if type(processed)', '    if phase not in ("priority", "sweep"):\n        raise ValueError("DUPLICATE_PAGE_PHASE")\n    if type(processed)')
LIMIT=PHASE.replace('    if phase not in', '    if type(limit) is not int or not 1 <= limit <= 240:\n        raise ValueError("DUPLICATE_PAGE_LIMIT")\n    if phase not in')
TEST1='tests/test_progress_guard.py'
TEST2='tests/test_phase_guard.py'
TEST_TEXT='''import unittest
from jodata.duplicate_pages import duplicate_next_page

class ProgressGuard(unittest.TestCase):
    def test_invalid_progress(self):
        rows = [("a" * 64, 10, 2)]
        for phase in ("priority", "sweep"):
            for processed in (False, True, 0.0, 0.5, 1.0):
                with self.subTest(phase=phase, processed=processed):
                    with self.assertRaises(ValueError):
                        duplicate_next_page(phase, None, rows, processed)

    def test_valid_progress(self):
        rows = [("a" * 64, 10, 2)]
        result = duplicate_next_page("sweep", None, rows, 0)
        self.assertEqual(result["next_group_cursor"], None)
'''
PHASE_TEST='''import unittest
from jodata.duplicate_pages import duplicate_next_page

class PhaseGuard(unittest.TestCase):
    def test_invalid_phase(self):
        with self.assertRaises(ValueError):
            duplicate_next_page("unknown", None, [], 0)

    def test_valid_phase(self):
        result = duplicate_next_page("sweep", None, [], 0)
        self.assertTrue(result["sweep_reached_end"])
'''
FIRST='JoData: Korrigiere in duplicate_next_page ungültige boolesche und Fließkomma-Fortschrittswerte mit ValueError und Regressionstests.'
SECOND='JoDiag: Korrigiere in telemetry.layout Zeitachsen ohne darstellbare Breite. Ergänze Regressionstests.'
THIRD='JoData: Verhindere in duplicate_next_page ungültige Phasenwerte mit ValueError und Regressionstests.'
LIST='Arbeitsliste:\n'+FIRST+'\n'+SECOND+'\n'+THIRD


class DataGuardScopeTests(unittest.TestCase):
    def test_only_additive_exact_guard_changes(self):
        for before,after in ((SOURCE,PROGRESS),(PROGRESS,PHASE),(PHASE,LIMIT),(SOURCE,LIMIT)):
            self.assertTrue(integration.data_guard_source_change(before,after))
        for before,after in ((PROGRESS,SOURCE),(PHASE,PROGRESS),(SOURCE,SOURCE),
                            (SOURCE,PROGRESS.replace('type(processed) is not int','isinstance(processed, int)')),
                            (SOURCE,PROGRESS.replace('return {"next_phase":"sweep"','return {"next_phase":"priority"',1)),
                            (SOURCE,PROGRESS.replace('raise ValueError("DUPLICATE_PAGE_PROGRESS")','raise ValueError("unexpected")')),
                            (SOURCE,'import os\n'+PROGRESS),
                            (SOURCE,PROGRESS.replace('if phase == "priority":','if phase == "priority":\n        open("file")')),
                            (SOURCE,PROGRESS+'\ndef remove():\n    pass\n'),
                            (SOURCE,PHASE.replace('"priority", "sweep"','"priority", "other"'))):
            with self.subTest(after=after),self.assertRaisesRegex(ValueError,'PROJECT_CODE_SCOPE'):
                integration.data_guard_source_change(before,after)

    def test_source_and_new_test_only(self):
        state={'grant':{'action':integration.DATA_GUARD_ACTION}}
        context={SOURCE_PATH:SOURCE,TEST1:None,'tests/test_existing.py':'import unittest\n'}
        good={SOURCE_PATH:PROGRESS,TEST1:TEST_TEXT}
        integration.candidate_scope(state,good,context)
        for bad in ({TEST1:TEST_TEXT},{SOURCE_PATH:PROGRESS},good|{'tests/test_existing.py':'import os'},
                    good|{'runtime/autopilot.py':'x=0'},good|{TEST1:TEST_TEXT+'\nimport os\n'}):
            with self.subTest(paths=list(bad)),self.assertRaises(ValueError):integration.candidate_scope(state,bad,context)
        with self.assertRaises(ValueError):integration.candidate_scope({'grant':{'action':integration.DATA_ACTION}},good,context)

    def test_repair_keeps_prior_tests_and_original_scope(self):
        state={'grant':{'action':integration.DATA_GUARD_ACTION},'changed_paths':[SOURCE_PATH,TEST1]}
        base={SOURCE_PATH:SOURCE,TEST1:None,'tests/test_existing.py':'import unittest\n'}
        current=base|{SOURCE_PATH:PROGRESS,TEST1:TEST_TEXT}
        integration.source_repair_scope(state,{SOURCE_PATH:PHASE},base,current)
        for files in ({TEST1:PHASE_TEST},{SOURCE_PATH:SOURCE},{'tests/test_existing.py':'x=0'}):
            with self.assertRaises(ValueError):integration.source_repair_scope(state,files,base,current)

    def test_narrow_selection_and_list_rejects_unsupported_steps(self):
        self.assertTrue(p.simple_admission(FIRST)[1]['integrate_guards'])
        for goal in ('JoData: Lösche Dubletten automatisch.', 'JoData: Verbessere die komplette Speicherverwaltung.',
                     'JoData: Prüfe duplicate_next_page auf ungültige Fortschrittswerte.',
                     FIRST+' Keine automatische Übernahme.', 'JoData: Ergänze nur Regressionstests für duplicate_next_page.'):
            self.assertFalse(p.simple_admission(goal)[1]['integrate_guards'],goal)
        self.assertEqual([x['action'] for x in p.worklist_items(LIST)], [integration.DATA_GUARD_ACTION,integration.GUARD_ACTION,integration.DATA_GUARD_ACTION])
        for goal in (LIST+'\nJoData: Lösche echte Dateien.', 'Arbeitsliste:\n'+FIRST+'\n'+FIRST,
                     LIST+'\nJo-System: Ändere das Dashboard.',LIST+'\nCodex: '+FIRST,
                     LIST+'\nJoData: Korrigiere duplicate_next_page, aber keine Übernahme.'):
            with self.subTest(goal=goal),self.assertRaises(ValueError):p.worklist_items(goal)


class WorklistFlowTests(unittest.TestCase):
    setUp=f.IntegrationTests.setUp
    tick=f.IntegrationTests.tick
    merge_count=f.IntegrationTests.merge_count
    def row(self):return self.fixture.rows()[-1]
    def state(self):return p.load(self.row(),f.fixtures.KEY)

    def setup_data(self,base=SOURCE,extra=None,**kw):
        self.gh=f.FakeGitHub('jodata',extra={SOURCE_PATH:base,**(extra or {})},**kw)
        self.remote=p.GitHub('jodata',self.gh)

    def setup_diag(self,**kw):
        self.gh=f.FakeGitHub('jodiag',extra={guards.L_PATH:guards.LAYOUT,guards.C_PATH:guards.COMPARE,
                'jodiag/measure_import.py':'def validate(data): return 1\n'},**kw)
        self.remote=p.GitHub('jodiag',self.gh)

    def admit_browser(self,goal=LIST):
        self.setup_data();self.fixture.browser_context();self.token=self.fixture.browser_login()
        self.fields={'goal':goal,'request_id':f.NONCE,'csrf':jocontrol_forms.csrf_token(self.token),'automatic':'on'}
        route='/development/native/plan'
        self.assertEqual(self.fixture.browser_request(route,self.fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=self.token,origin='https://foreign')[0],403)
        self.assertEqual(self.fixture.browser_request(route,self.fields|{'goal':LIST+'\nJoData: Lösche Daten.'},token=self.token)[0],409)
        self.assertEqual(self.fixture.rows(),[])
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=self.token)[0],303)
        self.assertEqual(self.fixture.browser_request(route,self.fields,token=self.token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)

    def propose(self,plan,edit,base):
        def model(binding):
            request,expected=p.turn_request(self.row(),self.state());self.assertEqual(binding,expected)
            self.assertEqual(request['base'],base);self.calls.append(request)
            reply=codex_reply if request.get('provider')=='codex' else f.plans.reply
            return reply(binding,plan if request['index']==0 else edit)
        self.model=model

    def to_main_wait(self):
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'edit_ready',self.row()['last_outcome'])
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci',self.row()['last_outcome'])
        self.gh.pre_ci=True;self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_ready')
        self.assertTrue(self.tick());self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_main_ci')

    def finish_step(self):
        self.gh.main_ci=True;self.assertTrue(self.tick())

    def test_three_steps_across_repositories_with_same_repo_pin_and_correct_links(self):
        self.admit_browser();self.assertEqual(self.state()['grant']['action'],integration.DATA_GUARD_ACTION)
        self.propose(*numeric.proposal(SOURCE_PATH,SOURCE,PROGRESS,TEST1,TEST_TEXT),f.BASE)
        self.to_main_wait();self.assertTrue(self.tick());self.assertEqual(len(self.fixture.rows()),1)
        self.finish_step();one,two=self.fixture.rows();self.assertEqual((one['status'],two['status']),('done','queued'))
        prior=p.load(one,f.fixtures.KEY);nextg=p.load(two,f.fixtures.KEY)['grant'];self.assertEqual(nextg['project'],'jodiag')
        self.assertEqual(nextg['order']['previous'],[p.order_receipt(prior)])
        self.assertEqual(nextg['action'],integration.GUARD_ACTION)
        data_merged=prior['merged_sha']
        with patch.multiple(f,BASE='1'*40,HEAD='2'*40,MERGE='3'*40,NONCE=nextg['nonce']):
            self.setup_diag(pr_number=17,pre_run=33,main_run=44)
            self.propose(*numeric.proposal(guards.L_PATH,guards.LAYOUT,guards.L_NEW,numeric.TEST2,numeric.regression_text('layout','[]','((0, 1), [])')),f.BASE)
            self.to_main_wait();self.finish_step()
        self.assertEqual([r['status'] for r in self.fixture.rows()],['done','done','queued'])
        last=self.state()['grant'];self.assertEqual(last['project'],'jodata');self.assertEqual(last['action'],integration.DATA_GUARD_ACTION)
        with patch.multiple(f,BASE=data_merged,HEAD='4'*40,MERGE='5'*40,NONCE=last['nonce']):
            self.setup_data(PROGRESS,{TEST1:TEST_TEXT},pr_number=27,pre_run=55,main_run=66)
            self.propose(*numeric.proposal(SOURCE_PATH,PROGRESS,PHASE,TEST2,PHASE_TEST),data_merged)
            self.to_main_wait();self.finish_step()
        self.assertEqual([r['status'] for r in self.fixture.rows()],['done','done','done'])
        summary=p.summary(self.row()['result']);self.assertEqual([x['project'] for x in summary['order']['completed']],['jodata','jodiag','jodata'])
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),f.pages.PLANNER,f.pages.PROVIDERS,csrf='synthetic').decode()
        self.assertIn('github.com/jo-reference-owner/JoData/pull/7',html);self.assertIn('github.com/jo-reference-owner/JoDiag/pull/17',html)
        self.assertIn('github.com/jo-reference-owner/JoData/pull/27',html);self.assertIn('Gesamtauftrag abgeschlossen',html)
        self.assertEqual(self.fixture.browser_request('/development/native/plan',self.fields,token=self.token)[0],303)
        self.assertEqual(len(self.fixture.rows()),3);self.assertEqual(len(self.calls),6)

    def test_failed_main_no_successor(self):
        self.admit_browser();self.propose(*numeric.proposal(SOURCE_PATH,SOURCE,PROGRESS,TEST1,TEST_TEXT),f.BASE)
        self.to_main_wait();self.gh.main_failed=True;self.gh.main_ci=True;self.assertTrue(self.tick())
        self.assertEqual(self.state()['phase'],'rollback_ready');self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(len(self.fixture.rows()),1);self.assertEqual(self.merge_count(),1)

    def test_new_data_scope_does_not_upgrade_old_draft(self):
        self.setup_data();self.fixture.browser_context();token=self.fixture.browser_login()
        fields={'goal':FIRST,'request_id':f.NONCE,'csrf':jocontrol_forms.csrf_token(token)}
        route='/development/native/plan'
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(self.state()['grant']['action'],integration.DRAFT)
        self.assertEqual(self.fixture.browser_request(route,fields|{'automatic':'on'},token=token)[0],409)
        self.assertEqual(self.state()['grant']['action'],integration.DRAFT)

    def test_prepared_list_is_readonly_private_and_idempotent(self):
        import json
        self.setup_data();self.fixture.browser_context();token=self.fixture.browser_login()
        path=self.fixture.cfg/'project-worklist.json'
        data={'schema':'jotasks-worklist-snapshot-v1','as_of':'2026-12-31','goal':LIST}
        path.write_text(json.dumps(data));path.chmod(0o600)
        snapshot=p.prepared_worklist(self.fixture.cfg,jotasks.DB)
        self.assertEqual(snapshot['items'],LIST.splitlines()[1:]);self.assertEqual(self.fixture.rows(),[])
        self.assertFalse(snapshot['admitted']);self.assertEqual(snapshot,p.prepared_worklist(self.fixture.cfg,jotasks.DB))
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),f.pages.PLANNER,f.pages.PROVIDERS,csrf='synthetic',prepared_worklist=snapshot).decode()
        self.assertIn('Vorbereitete Arbeitsliste starten',html);self.assertIn(FIRST,html)
        fields={'goal':snapshot['goal'],'request_id':snapshot['request_id'],'csrf':jocontrol_forms.csrf_token(token),'automatic':'on'}
        route='/development/native/plan'
        self.assertEqual(self.fixture.browser_request(route,fields|{'goal':snapshot['goal'].replace('\n','\r\n')},token=token)[0],303)
        self.assertTrue(p.prepared_worklist(self.fixture.cfg,jotasks.DB)['admitted'])
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(len(self.fixture.rows()),1)
        path.chmod(0o644);self.assertIsNone(p.prepared_worklist(self.fixture.cfg,jotasks.DB))
        path.chmod(0o600);data['goal']+='\nJoData: Lösche Dateien.';path.write_text(json.dumps(data));self.assertIsNone(p.prepared_worklist(self.fixture.cfg,jotasks.DB))

    def test_repeated_project_requires_last_confirmed_main_not_foreign_repository(self):
        self.admit_browser();self.propose(*numeric.proposal(SOURCE_PATH,SOURCE,PROGRESS,TEST1,TEST_TEXT),f.BASE)
        self.to_main_wait();self.finish_step();one,two=self.fixture.rows();prior=p.load(one,f.fixtures.KEY);nextg=p.load(two,f.fixtures.KEY)['grant']
        with patch.multiple(f,BASE='1'*40,HEAD='2'*40,MERGE='3'*40,NONCE=nextg['nonce']):
            self.setup_diag(pr_number=17,pre_run=33,main_run=44)
            self.propose(*numeric.proposal(guards.L_PATH,guards.LAYOUT,guards.L_NEW,numeric.TEST2,numeric.regression_text('layout','[]','((0, 1), [])')),f.BASE)
            self.to_main_wait();self.finish_step()
        last=self.state()['grant'];self.assertEqual(last['project'],'jodata')
        with patch.multiple(f,BASE='8'*40,HEAD='4'*40,MERGE='5'*40,NONCE=last['nonce']):
            self.setup_data(PROGRESS,{TEST1:TEST_TEXT},pr_number=27,pre_run=55,main_run=66)
            self.assertTrue(self.tick());self.assertEqual(self.row()['last_outcome'],'PROJECT_BASE_CHANGED');self.assertEqual(self.gh.writes,[])
        self.assertEqual(len(self.calls),4)
