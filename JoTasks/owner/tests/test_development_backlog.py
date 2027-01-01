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
        one=self.enqueue();two=self.enqueue(THIRD,'2'*32);three=self.enqueue("JoData: Prüfe die Offline-Inventur.",'3'*32)
        self.control(two,'high');self.control(three,'cancel');self.assertEqual(self.row(three)['status'],'cancelled')
        self.assertTrue(self.promote());self.assertEqual(self.row(two)['status'],'queued');self.assertEqual(self.row(one)['status'],'paused')
        with self.assertRaises(ValueError):self.control(two,'cancel')
        with self.assertRaises(ValueError):self.control(three,'high')

    def test_jolight_idle_even_if_admitted_first_or_high_priority(self):
        light=self.enqueue("JoLight: Prüfe Offline-Musikdaten.")
        normal=self.enqueue(SECOND,"2"*32)
        data=self.enqueue(FIRST,"3"*32)
        self.control(light,"high");self.control(data,"low")
        snap=jocontrol_tasks.tasks_snapshot(jotasks.DB)
        self.assertEqual([x["id"] for x in snap["development_backlog"]],[data,normal,light])
        self.assertEqual([x["lane"] for x in snap["development_backlog"]],[0,1,2])
        with patch.object(p,"provider_ready",return_value=False):
            self.assertFalse(self.promote())
        for i in (data,normal,light):
            self.assertTrue(self.promote());self.assertEqual(self.row(i)["status"],"queued")
            self.assertFalse(self.promote());self.end(i)
        self.assertFalse(self.promote())

    def test_idle_class_is_not_new_project_or_merge_authority(self):
        self.assertEqual(p.backlog_lane("jo-system","Codex: JoStage: Prüfe Offline-Daten."),2)
        self.assertEqual(p.backlog_lane("jo-system","Jo-System: Prüfe JoLight."),2)
        self.assertEqual(p.backlog_lane("jo-system","JoHome: Prüfe Kompatibilität mit JoLight."),1)
        self.assertEqual(p.backlog_lane("jo-system","JoControl: Prüfe Jo-System offline."),0)
        self.assertEqual(p.backlog_lane("jodata","JoData: Prüfe Offline-Tests."),0)
        with self.assertRaises(ValueError):self.enqueue("JoControl: Ändere Owner-Berechtigungen.")
        self.assertEqual(self.fixture.rows(),[])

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

    def batch(self,*lines,nonce="4"*32,**extra):
        return p.admit_waiting_batch(jotasks.db,self.fixture.cfg,"Arbeitsliste:\n"+"\n".join(lines),nonce,
            **({"session_check":lambda:True,"origin_verified":True,"key":f.fixtures.KEY,"at":f.fixtures.AT}|extra))

    def test_batch_automatic_scope_reuses_existing_rules_without_upgrading_old_grants(self):
        guard="JoData: Korrigiere in duplicate_next_page den Grenzwert für limit."
        test="JoDiag: Ergänze nur Tests für telemetry.layout."
        broad="JoLight: Prüfe die Offline-Musikanalyse."
        old=self.enqueue(guard)
        ids=self.batch(guard,test,broad,automatic=True)
        self.assertEqual(ids[0],old)
        self.assertEqual(self.state(old)["grant"]["action"],integration.DRAFT)
        self.assertEqual(self.state(ids[1])["grant"]["action"],integration.DIAG_ACTION)
        self.assertTrue(self.state(ids[1])["grant"]["backlog_integration"])
        self.assertEqual(self.state(ids[2])["grant"]["action"],integration.DRAFT)
        self.assertEqual(self.batch(guard,test,broad,automatic=False),ids)
        self.assertEqual(self.state(ids[1])["grant"]["action"],integration.DIAG_ACTION)
        self.control(old,"cancel")
        self.assertTrue(self.promote())
        self.assertEqual(self.row(ids[1])["status"],"queued")
        self.assertEqual(p.backlog_action(guard,True),integration.DATA_GUARD_ACTION)
        self.assertEqual(p.backlog_action(guard+" Nur als Entwurf.",True),integration.DRAFT)

    def test_automatic_batch_route_is_explicit_and_progress_uses_signed_proof(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        goal="JoData: Korrigiere in duplicate_next_page den Grenzwert für limit."
        route="/development/native/backlog"
        fields={"goal":"Arbeitsliste:\n"+goal+"\n"+SECOND,"request_id":"4"*32,
                "csrf":jocontrol_forms.csrf_token(token),"automatic":"on"}
        self.assertEqual(self.fixture.browser_request(route,fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.fixture.browser_request(route,fields|{"automatic":"yes"},token=token)[0],409)
        self.assertEqual(self.fixture.rows(),[])
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(self.state(1)["grant"]["action"],integration.DATA_GUARD_ACTION)
        self.assertEqual(self.state(2)["grant"]["action"],integration.DRAFT)
        path=self.fixture.cfg/"project-backlog-snapshot.json"
        path.write_text(json.dumps({"schema":"jotasks-backlog-snapshot-v1","as_of":"2027-01-01","goal":fields["goal"]}))
        path.chmod(0o600)
        snap=p.prepared_backlog(self.fixture.cfg,jotasks.DB)
        self.assertEqual([x["status"] for x in snap["progress"]],["waiting","waiting"])
        with jotasks.db() as c:
            row=c.execute("SELECT * FROM jobs WHERE id=2").fetchone()
            p.change(c,row,p.load(row,f.fixtures.KEY)|{"phase":"done","proof":{"passed":True},
                "delivery":{"pr":17}},"done",f.fixtures.AT,"done",f.fixtures.KEY)
        snap=p.prepared_backlog(self.fixture.cfg,jotasks.DB)
        self.assertEqual(snap["progress"][1]["status"],"draft_verified")
        self.assertEqual(snap["progress"][1]["pr"],17)
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),f.pages.PLANNER,f.pages.PROVIDERS,
                                    csrf="synthetic",prepared_worklist=snap).decode()
        self.assertIn("To-do-Fortschritt",html)
        self.assertIn("Entwurf geprüft",html)
        self.assertNotIn("<b>Hauptversion geprüft</b>",html)

    def test_batch_is_atomic_ordered_and_draft_only(self):
        active=p.admit(jotasks.db,self.fixture.cfg,"JoData: Prüfe Inventur.",f.NONCE,session_check=lambda:True,
            origin_verified=True,key=f.fixtures.KEY,at=f.fixtures.AT)
        ids=self.batch(FIRST,SECOND,THIRD)
        self.assertEqual(len(ids),3)
        self.assertFalse(self.promote())
        self.assertEqual(self.batch(FIRST,SECOND,THIRD),ids)
        self.end(active)
        # Admission retains list identity; project priorities govern execution.
        for i in (ids[0],ids[2],ids[1]):
            self.assertEqual(self.state(i)["grant"]["action"],integration.DRAFT)
            self.assertTrue(self.promote())
            self.assertEqual(self.row(i)["status"],"queued")
            self.end(i)
        self.assertFalse(self.promote())

    def test_batch_skips_failed_completed_cancelled_and_waiting_goals(self):
        one=self.enqueue();self.assertTrue(self.promote());self.end(one)
        two=self.enqueue(SECOND,"2"*32);self.control(two,"cancel")
        self.assertEqual(self.batch(FIRST,SECOND,THIRD)[:2],[one,two])
        self.assertEqual(self.batch(FIRST,SECOND,THIRD,nonce="5"*32),[one,two,3])
        self.assertEqual(len(self.fixture.rows()),3)
        self.assertEqual(self.row(one)["status"],"failed")
        self.assertEqual(self.row(two)["status"],"cancelled")
        self.assertEqual(self.row(3)["status"],"paused")

    def test_batch_invalid_goal_and_provider_failure_leave_no_rows(self):
        for line in ("JoDiag: PR #25 übernehmen","JoData und JoDiag: Beide ändern",FIRST.upper()):
            with self.subTest(line=line),self.assertRaises(ValueError):self.batch(FIRST,line)
        self.assertEqual(self.fixture.rows(),[])
        choose=p.choose_provider
        def second_unavailable(cfg,goal,*args,**kwargs):
            if goal==SECOND:raise ValueError("PROJECT_PROVIDERS_UNAVAILABLE")
            return choose(cfg,goal,*args,**kwargs)
        with patch.object(p,"choose_provider",side_effect=second_unavailable),self.assertRaisesRegex(ValueError,"PROJECT_PROVIDERS_UNAVAILABLE"):
            self.batch(FIRST,SECOND)
        self.assertEqual(self.fixture.rows(),[])

    def test_batch_requires_auth_and_rechecks_before_commit(self):
        with self.assertRaises(ValueError):self.batch(FIRST,SECOND,origin_verified=False)
        with self.assertRaises(ValueError):self.batch(FIRST,SECOND,session_check=lambda:False)
        checks=iter((True,True,False))
        with self.assertRaises(ValueError):self.batch(FIRST,SECOND,session_check=lambda:next(checks))
        self.assertEqual(self.fixture.rows(),[])

    def test_prepared_backlog_preview_and_authenticated_bulk_submission(self):
        self.fixture.browser_context();token=self.fixture.browser_login()
        path=self.fixture.cfg/"project-backlog-snapshot.json"
        data={"schema":"jotasks-backlog-snapshot-v1","as_of":"2027-01-01","goal":"Arbeitsliste:\n"+FIRST+"\n"+SECOND}
        path.write_text(json.dumps(data));path.chmod(0o600)
        snap=p.prepared_backlog(self.fixture.cfg,jotasks.DB)
        self.assertEqual(snap["items"],[FIRST,SECOND]);self.assertEqual(self.fixture.rows(),[])
        self.assertFalse(snap["admitted"])
        self.assertEqual(snap,p.prepared_backlog(self.fixture.cfg,jotasks.DB))
        first=self.enqueue()
        snap=p.prepared_backlog(self.fixture.cfg,jotasks.DB)
        self.assertEqual(snap["known_count"],1);self.assertEqual(snap["items"],[SECOND])
        self.assertEqual(snap["goal"],"Arbeitsliste:\n"+SECOND)
        self.assertTrue(self.promote())
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),f.pages.PLANNER,f.pages.PROVIDERS,
                                  csrf="synthetic",prepared_worklist=snap).decode()
        self.assertIn("Offene To-do-Aufgaben zur Arbeitsliste hinzufügen",html)
        fields={"goal":snap["goal"].replace("\n","\r\n"),"request_id":snap["request_id"],"csrf":jocontrol_forms.csrf_token(token)}
        route="/development/native/backlog"
        self.assertEqual(self.fixture.browser_request(route,fields)[0],401)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token,origin="https://foreign")[0],403)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(len(self.fixture.rows()),2)
        self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
        self.assertEqual(len(self.fixture.rows()),2)
        self.assertTrue(p.prepared_backlog(self.fixture.cfg,jotasks.DB)["admitted"])
        path.chmod(0o644);self.assertIsNone(p.prepared_backlog(self.fixture.cfg,jotasks.DB))
        path.chmod(0o600);data["goal"]+="\nJoDiag: PR #25 übernehmen";path.write_text(json.dumps(data))
        self.assertIsNone(p.prepared_backlog(self.fixture.cfg,jotasks.DB))

    def test_restart_preserves_waiting_and_does_not_repeat_failed(self):
        one=self.enqueue();two=self.enqueue(SECOND,'2'*32)
        jotasks.init(recover_running=True);self.assertEqual(self.row(one)['status'],'paused');self.assertTrue(self.promote())
        self.end(one);jotasks.init(recover_running=True);self.assertTrue(self.promote());self.assertEqual(self.row(two)['status'],'queued');self.assertEqual(self.row(one)['status'],'failed')

if __name__=='__main__':unittest.main()
