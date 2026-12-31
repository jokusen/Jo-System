"""Exact approved PR reuse in the existing owner, with no model or new queue."""
import copy
import unittest
from unittest.mock import patch
import antigravity_project as p
import project_integration as i
import jocontrol_forms
import jocontrol_view
import jocontrol_tasks
import jotasks
import test_project_integration as f
from ops.runner import native_runner as runner


class ReviewedGitHub(f.FakeGitHub):
    def __init__(self,project='jodiag',*,draft=True,files=None,remove=None,mode=None,multi=False,extra=None,**kw):
        super().__init__(project,extra=extra,**kw)
        self.branch='review/existing-offline-fix';self.lost_ready=False;self.unobserved_ready=False
        entries={x['path']:copy.deepcopy(x) for x in self.entries}
        if files is None:files={'jodiag/telemetry.py':'def layout(s): return []\n','tests/test_existing_review.py':f.SOURCE} if project=='jodiag' else {'jodata/duplicate_pages.py':'def duplicate_next_page(): pass\n','tests/test_existing_review.py':'import unittest\n'}
        for path,raw in files.items():
            blob=runner.git_hash('blob',raw.encode());self.blobs[blob]=raw.encode()
            entries[path]={'path':path,'mode':mode if mode else '100644','blob':blob}
        if remove:entries.pop(remove)
        tree=runner.source_tree(list(entries.values()));self.trees[tree]=list(entries.values())
        self.pin={'project':project,'pr':self.pr_number,'base':f.BASE,'head':f.HEAD,'tree':tree}
        parent=f.BASE
        if multi:
            parent='9'*40;self.commits[parent]={'sha':parent,'tree':{'sha':self.root},'parents':[{'sha':f.BASE}]}
        self.commits[f.HEAD]={'sha':f.HEAD,'tree':{'sha':tree},'parents':[{'sha':parent}]}
        self.refs[self.branch]=f.HEAD
        repo=self.policy['repository'];self.pulls[self.pr_number]={'number':self.pr_number,'state':'open','draft':draft,'merged':False,'mergeable':True,'mergeable_state':'clean',
            'head':{'sha':f.HEAD,'ref':self.branch,'repo':{'full_name':repo}},'base':{'sha':f.BASE,'ref':'main','repo':{'full_name':repo}}}
    def mark_reviewed_ready(self,repository,number):
        assert repository==self.policy['repository'] and number==self.pr_number
        self.writes.append(('ready',number,None))
        if not self.unobserved_ready:self.pulls[number]['draft']=False
        if self.lost_ready:raise RuntimeError('GITHUB_REQUEST_FAILED')


class ReviewedReuseTests(unittest.TestCase):
    setUp=f.IntegrationTests.setUp
    tick=f.IntegrationTests.tick
    row=f.IntegrationTests.row
    state=f.IntegrationTests.state
    merge_count=f.IntegrationTests.merge_count
    def model(self,binding):self.fail('A reviewed PR must not call a model')
    def existing(self,project='jodiag',**kw):
        self.gh=ReviewedGitHub(project,**kw);self.remote=p.GitHub(project,self.gh)
        return i.reviewed_goal(self.gh.pin)
    def admit(self,goal=None,nonce=f.NONCE):
        return p.admit_reviewed(jotasks.db,self.fixture.cfg,goal or i.reviewed_goal(self.gh.pin),nonce,session_check=lambda:True,origin_verified=True,key=f.fixtures.KEY,at=f.fixtures.AT)
    def pre(self):
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'review_ci',self.row()['last_outcome'])
        self.gh.pre_ci=True
    def ready(self):
        self.pre();self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'review_ready_observe',self.row()['last_outcome'])
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci',self.row()['last_outcome'])
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_ready',self.row()['last_outcome'])
    def merge_finish(self):
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_observe',self.row()['last_outcome'])
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_main_ci',self.row()['last_outcome'])
        self.gh.main_ci=True;self.assertTrue(self.tick())
    def test_browser_preview_no_admission_then_exact_draft_adoption_without_provider(self):
        goal=self.existing(multi=True)
        self.fixture.browser_context();token=self.fixture.browser_login();fields={'goal':'JoDiag: PR #7 übernehmen','request_id':f.NONCE,'csrf':jocontrol_forms.csrf_token(token),'automatic':'on'}
        route='/development/native/plan'
        with patch.object(p,'GitHub',return_value=self.remote),patch.object(p,'provider_ready',return_value=False):
            self.assertEqual(self.fixture.browser_request(route,fields)[0],401)
            self.assertEqual(self.fixture.browser_request(route,fields,token=token,origin='https://foreign')[0],403)
            status,_,html=self.fixture.browser_request(route,fields,token=token)
            self.assertEqual(status,200);self.assertEqual(self.fixture.rows(),[]);self.assertEqual(self.gh.writes,[])
            self.assertIn('Geprüften PR übernehmen',html);self.assertIn(f.BASE,html);self.assertIn(f.HEAD,html);self.assertIn(self.gh.pin['tree'],html)
            fields['goal']=goal
            self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
            self.assertEqual(self.fixture.browser_request(route,fields,token=token)[0],303)
            self.assertEqual(len(self.fixture.rows()),1)
            self.ready();self.merge_finish()
        self.assertEqual(self.row()['status'],'done');self.assertEqual(self.state()['grant']['provider'],'reviewed')
        self.assertEqual([x[0] for x in self.gh.writes],['ready','pulls/7/merge'])
        self.assertTrue(p.summary(self.row()['result'])['reviewed_pr_integration'])
        html=jocontrol_view.render(jocontrol_tasks.tasks_snapshot(jotasks.DB),f.pages.PLANNER,f.pages.PROVIDERS,csrf='synthetic').decode()
        self.assertIn('kein KI-Aufruf',html);self.assertIn('github.com/jo-reference-owner/JoDiag/pull/7',html)
    def test_existing_ready_pr_requires_no_ready_write(self):
        self.existing(draft=False);self.admit();self.pre();self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_ready')
        self.merge_finish();self.assertEqual(self.row()['status'],'done');self.assertEqual([x[0] for x in self.gh.writes],['pulls/7/merge'])
    def test_stale_pin_no_write(self):
        self.existing();bad=self.gh.pin|{'head':'1'*40};self.admit(i.reviewed_goal(bad));self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed');self.assertEqual(self.gh.writes,[])
    def test_bad_pre_ci_no_ready_or_model(self):
        self.existing();self.admit();self.pre();self.gh.pre_failed=True;self.assertTrue(self.tick());self.assertEqual(self.row()['last_outcome'],'PROJECT_CI_FAILED');self.assertEqual(self.gh.writes,[])
    def test_review_scope_rejects_workflow_rules_mode_and_deletion(self):
        for kw in ({'files':{'.github/workflows/tests.yml':'different'}},{'remove':'tests/test_existing.py'},{'mode':'100755'}):
            self.existing(**kw)
            with self.assertRaises(ValueError):i.review_snapshot(self.remote,7)
            self.assertEqual(self.gh.writes,[])
        self.existing('jodata',files={'AGENTS.md':'changed'})
        with self.assertRaises(ValueError):i.review_snapshot(self.remote,7)
    def test_behind_base_and_fork_are_not_adopted(self):
        self.existing();self.gh.commits[f.HEAD]['parents']=[{'sha':'1'*40}];self.gh.commits['1'*40]={'sha':'1'*40,'tree':{'sha':self.gh.root},'parents':[]}
        with self.assertRaisesRegex(ValueError,'PROJECT_REVIEW_BASE'):i.review_snapshot(self.remote,7)
        self.existing();self.gh.pulls[7]['head']['repo']['full_name']='foreign/JoDiag'
        with self.assertRaisesRegex(ValueError,'PROJECT_REVIEW_CHANGED'):i.review_snapshot(self.remote,7)
        self.assertEqual(self.gh.writes,[])
    def test_ready_lost_ack_and_restart_observe_only(self):
        self.existing();self.admit();self.pre();self.gh.lost_ready=True
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'review_ready_observe')
        with jotasks.db() as c:
            c.execute("update jobs set status='running' where id=?",(self.row()['id'],));p.recover(c,f.fixtures.AT)
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'await_ci');self.assertTrue(self.tick());self.merge_finish()
        self.assertEqual([x[0] for x in self.gh.writes],['ready','pulls/7/merge']);self.assertEqual(self.row()['status'],'done')
    def test_ready_unobserved_never_reissued(self):
        self.existing();self.admit();self.pre();self.gh.unobserved_ready=True;self.gh.lost_ready=True
        self.assertTrue(self.tick());self.assertTrue(self.tick());self.clock+=700;self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual([x[0] for x in self.gh.writes],['ready'])
    def test_head_drift_after_ready_stops_before_merge(self):
        self.existing();self.admit();self.ready();self.gh.pulls[7]['head']['sha']='1'*40
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed');self.assertEqual([x[0] for x in self.gh.writes],['ready'])
    def test_review_then_generated_successor_with_no_provider_for_first(self):
        from test_jodata_worklist import FIRST
        goal=self.existing(draft=False);order='Arbeitsliste:\n'+goal+'\n'+FIRST
        with patch.object(p,'provider_ready',return_value=False):
            p.admit_worklist(jotasks.db,self.fixture.cfg,order,f.NONCE,session_check=lambda:True,origin_verified=True,key=f.fixtures.KEY,at=f.fixtures.AT)
            self.pre();self.tick();self.tick();self.tick();self.gh.main_ci=True;self.tick()
            self.assertEqual(self.state()['phase'],'order_wait');self.assertEqual(len(self.fixture.rows()),1)
        self.clock+=60;self.tick();rows=self.fixture.rows();self.assertEqual([r['status'] for r in rows],['done','queued'])
        successor=p.load(rows[1],f.fixtures.KEY);self.assertEqual(successor['grant']['project'],'jodata')
        self.assertEqual(successor['grant']['order']['previous'][0]['project'],'jodiag')
        self.assertEqual(self.merge_count(),1)
    def test_old_draft_grant_cannot_be_upgraded_with_same_nonce(self):
        goal=self.existing();p.admit(jotasks.db,self.fixture.cfg,'JoDiag: Korrigiere Diagramme',f.NONCE,session_check=lambda:True,origin_verified=True,key=f.fixtures.KEY,at=f.fixtures.AT)
        with self.assertRaisesRegex(ValueError,'PROJECT_DUPLICATE'):self.admit(goal)
        self.assertEqual(self.state()['grant']['action'],i.DRAFT);self.assertEqual(self.gh.writes,[])

    def test_existing_test_method_cannot_be_weakened(self):
        original='import unittest\nclass Proof(unittest.TestCase):\n    def test_verified(self): self.assertTrue(False)\n'
        self.existing(extra={'tests/test_existing.py':original},files={'tests/test_existing.py':original.replace('assertTrue(False)','assertTrue(True)')})
        with self.assertRaisesRegex(ValueError,'PROJECT_EXISTING_TEST_CHANGED'):i.review_snapshot(self.remote,7)
        self.existing(extra={'tests/test_existing.py':original},files={'tests/test_existing.py':original+'    def test_another(self): self.assertEqual(1,1)\n'})
        self.assertEqual(i.review_snapshot(self.remote,7)['paths'],['tests/test_existing.py'])
    def test_invalid_existing_test_syntax_rejects_preview_and_finishes_queued_job(self):
        original='import unittest\nclass Proof(unittest.TestCase):\n    def test_verified(self): self.assertTrue(True)\n'
        self.existing(extra={'tests/test_existing.py':original},files={'tests/test_existing.py':'def test_broken(:\n'})
        with self.assertRaisesRegex(ValueError,'PROJECT_REVIEW_TEST_SYNTAX'):
            i.review_snapshot(self.remote,7)
        self.admit();self.assertTrue(self.tick())
        self.assertEqual(self.row()['status'],'failed')
        self.assertEqual(self.row()['last_outcome'],'PROJECT_REVIEW_TEST_SYNTAX')
        self.assertEqual(self.gh.writes,[])
    def test_ready_ci_failure_does_not_dispatch_or_merge(self):
        self.existing();self.admit();self.pre();self.tick();self.tick();self.gh.pre_failed=True
        self.assertTrue(self.tick());self.assertEqual(self.row()['status'],'failed')
        self.assertEqual([x[0] for x in self.gh.writes],['ready'])
    def test_foreign_ci_and_revoked_protection_stop_before_write(self):
        self.existing();self.admit();self.pre();self.gh.foreign_job=True;self.assertTrue(self.tick())
        self.assertEqual(self.row()['status'],'failed');self.assertEqual(self.gh.writes,[])
    def test_lost_merge_ack_no_second_merge(self):
        self.existing(draft=False);self.admit();self.pre();self.tick();self.gh.lost_merge=True
        self.assertTrue(self.tick());self.assertEqual(self.state()['phase'],'merge_observe')
        with jotasks.db() as c:
            c.execute("update jobs set status='running' where id=?",(self.row()['id'],));p.recover(c,f.fixtures.AT)
        self.assertTrue(self.tick());self.gh.main_ci=True;self.assertTrue(self.tick())
        self.assertEqual(self.row()['status'],'done');self.assertEqual(self.merge_count(),1)
    def test_main_failure_prepares_only_inverse_draft_and_no_successor(self):
        from test_jodata_worklist import FIRST
        goal=self.existing(draft=False);order='Arbeitsliste:\n'+goal+'\n'+FIRST
        p.admit_worklist(jotasks.db,self.fixture.cfg,order,f.NONCE,session_check=lambda:True,origin_verified=True,key=f.fixtures.KEY,at=f.fixtures.AT)
        self.pre();self.tick();self.tick();self.tick();self.gh.main_failed=True;self.gh.main_ci=True;self.tick()
        self.assertEqual(self.state()['phase'],'rollback_ready');self.assertTrue(self.tick())
        self.assertEqual(self.row()['status'],'failed');self.assertEqual(len(self.fixture.rows()),1);self.assertEqual(self.merge_count(),1)
        self.assertEqual(self.state()['rollback_delivery']['tree'],self.gh.root);self.assertTrue(self.gh.pulls[8]['draft'])
    def test_worklist_requires_pin_and_rejects_duplicate_pr_even_if_head_differs(self):
        goal=self.existing();other=i.reviewed_goal(self.gh.pin|{'head':'1'*40})
        for second in ('JoDiag: PR #8 übernehmen',other):
            with self.assertRaises(ValueError):p.worklist_items('Arbeitsliste:\n'+goal+'\n'+second)


class ReferenceReviewedTransportTests(unittest.TestCase):
    def test_reference_ready_transport_rejects_real_project_repositories(self):
        from github_delivery import GitHubCLI
        from types import SimpleNamespace
        transport=object.__new__(GitHubCLI)
        transport.executable='/synthetic/gh'
        transport.expected_sha256=None
        with patch('github_delivery.subprocess.run',return_value=SimpleNamespace(returncode=0)) as invoke:
            for repo,number in (('jokusen/JoData',7),('jokusen/JoDiag',7),('foreign/JoDiag',7),('jo-reference-owner/JoData',True)):
                with self.assertRaisesRegex(ValueError,'PROJECT_REVIEW_SCOPE'):
                    transport.mark_reviewed_ready(repo,number)
            invoke.assert_not_called()
            transport.mark_reviewed_ready('jo-reference-owner/JoDiag',7)
            invoke.assert_called_once_with(['/synthetic/gh','pr','ready','7','--repo','github.com/jo-reference-owner/JoDiag'],capture_output=True,text=True,timeout=15,shell=False)
