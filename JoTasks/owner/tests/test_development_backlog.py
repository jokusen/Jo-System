"""One owner, deferred draft-only project grants in the existing jobs table."""
import unittest
import json
from unittest.mock import patch
import antigravity_project as p
import project_integration as integration
import jocontrol_forms
import jocontrol_view
import jocontrol_tasks
import jotasks
import test_project_integration as f

FIRST='JoData: Ergänze synthetische Tests für retention_policy.'
SECOND='JoDiag: Prüfe die Messdatenvalidierung mit synthetischen Beispielen.'
THIRD='JoData: Dokumentiere die Grenzen der Inventur.'

class DevelopmentBacklogTests(unittest.TestCase):
    setUp=f.IntegrationTests.setUp
    def enqueue(self,goal=FIRST,nonce='1'*32,**extra):
        return p.admit_waiting(jotasks.db,self.fixture.cfg,goal,nonce,**({'session_check':lambda:True,'origin_verified':True,'key':f.fixtures.KEY,'at':f.fixtures.AT}|extra))
    def promote(self):
        return p.promote_waiting(jotasks.db,self.fixture.cfg,f.fixtures.AT)
    def row(self,id):
        return next(r for r in self.fixture.rows() if r['id']==id)
    def state(self,id):
        return p.load(self.row(id),f.fixtures.KEY)
    def end(self,id):
        with jotasks.db() as c:
            row=c.execute('SELECT * FROM jobs WHERE id=?',(id,)).fetchone()
            p.change(c,row,p.load(row,f.fixtures.KEY)|{'phase':'failed'},'failed',f.fixtures.AT,'synthetic_test_terminal',f.fixtures.KEY)
    def control(self,id,op,**extra):
        return p.change_waiting(jotasks.db,id,op,**({'session_check':lambda:True,'origin_verified':True,'key':f.fixtures.KEY,'at':f.fixtures.AT}|extra))

    def test_waiting_while_active_then_promote_in_order(self):
        active=p.admit(jotasks.db,self.fixture.cfg,'JoDiag: Prüfe OBD-Zeitbasis.',f.NONCE,session_check=lambda:True,origin_verified=True,key=f.fixtures.KEY,at=f.fixtures.AT)
        one=self.enqueue();two=self.enqueue(SECOND,'2'*32)
        self.assertEqual(self.row(one)['status'],'paused');self.assertEqual(self.row(two)['status'],'paused')
        self.assertFalse(self.promote());self.end(active)
        self.assertTrue(self.promote());self.assertEqual(self.row(one)['status'],'queued');self.assertEqual(self.row(two)['status'],'paused');self.assertFalse(self.promote())
        self.assertEqual(self.state(one)['grant']['action'],integration.DRAFT)
        self.end(one);self.assertTrue(self.promote());self.assertEqual(self.row(two)['status'],'queued')
        self.assertEqual(len(self.fixture.rows()),3)

    def test_priority_and_cancel_only_waiting(self):
        one=self.enqueue();two=self.enqueue(SECOND,'2'*32);three=self.enqueue(THIRD,'3'*32)
        self.control(two,'high');self.control(three,'cancel');self.assertEqual(self.row(three)['status'],'cancelled')
        self.assertTrue(self.promote());self.assertEqual(self.row(two)['status'],'queued');self.assertEqual(self.row(one)['status'],'paused')
        with self.assertRaises(ValueError):self.control(two,'cancel')
        with self.assertRaises(ValueError):self.control(three,'high')

    def test_idempotent_and_duplicate_exact_goal(self):
        one=self.enqueue();self.assertEqual(self.enqueue(),one)
        with self.assertRaisesRegex(ValueError,'PROJECT_BACKLOG_DUPLICATE'):self.enqueue(FIRST,'2'*32)
        with self.assertRaises(ValueError):self.enqueue(SECOND,'1'*32)
        self.assertEqual(len(self.fixture.rows()),1)

    def test_not_a_merge_or_worklist_permission(self):
        for goal in ('JoDiag: PR #25 übernehmen','Arbeitsliste:\n'+FIRST+'\n'+SECOND,'JoData: Prüfe A; danach prüfe B','JoData und JoDiag: Prüfe beide'):
            with self.subTest(goal=goal),self.assertRaises(ValueError):self.enqueue(goal)
        self.assertEqual(self.fixture.rows(),[])

    def test_provider_unavailable_holds_without_restart(self):
        one=self.enqueue()
        with patch.object(p,'provider_ready',return_value=False):self.assertFalse(self.promote())
        self.assertEqual(self.row(one)['status'],'paused');self.assertEqual(self.row(one)['attempts'],0)
        self.assertTrue(self.promote());self.assertFalse(self.promote())

    def test_no_auth_no_changes(self):
        with self.assertRaises(ValueError):self.enqueue(session_check=lambda:False)
        with self.assertRaises(ValueError):self.enqueue(origin_verified=False)
        one=self.enqueue()
        with self.assertRaises(ValueError):self.control(one,'cancel',origin_verified=False)
        self.assertEqual(self.row(one)['status'],'paused')

    def test_browser_route_visible_while_active(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        fields={'goal':FIRST,'request_id':'1'*32,'csrf':jocontrol_forms.csrf_token(token)}
        route='/development/native/backlog'
        self.assertEqual(self.fixture.browser_request(route,fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token,origin='https://foreign')[0],403)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertTrue(self.promote())
        fields={'goal':SECOND,'request_id':'2'*32,'csrf':jocontrol_forms.csrf_token(token)}
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB);self.assertEqual([x['goal'] for x in snap['development_backlog']],[SECOND]);self.assertEqual(snap['current_development']['id'],1)
        html=jocontrol_view.render(snap,f.pages.PLANNER,f.pages.PROVIDERS,csrf='synthetic').decode()
        self.assertIn('Zur Arbeitsliste hinzufügen',html);self.assertIn(SECOND,html);self.assertNotIn('<meta http-equiv="refresh"',html)
        self.assertNotIn(json.loads(self.row(2)['result'])['mac'],html)

    def test_restart_preserves_waiting_and_does_not_repeat_failed(self):
        one=self.enqueue();two=self.enqueue(SECOND,'2'*32)
        jotasks.init(recover_running=True);self.assertEqual(self.row(one)['status'],'paused');self.assertTrue(self.promote())
        self.end(one);jotasks.init(recover_running=True);self.assertTrue(self.promote());self.assertEqual(self.row(two)['status'],'queued');self.assertEqual(self.row(one)['status'],'failed')

if __name__=='__main__':unittest.main()
