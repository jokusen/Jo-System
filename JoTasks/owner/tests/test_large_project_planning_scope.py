"""Large public JoSystem catalogs retain exact, named component boundaries."""
import unittest
import antigravity_project as p


class LargeProjectPlanningScopeTests(unittest.TestCase):
    def state(self, goal='Work: Jo-System: JoTasks – Korrigiere den Anbieterstatus.'):
        catalog = sorted(['README.md', 'JoTasks/owner/status.py',
                          'JoTasks/owner/tests/test_status.py', 'tests/test_shared.py']
                         + [f'JoLight/module_{i}.py' for i in range(1100)])
        return {'grant': {'project': 'jo-system', 'goal': goal,
                          'provider': 'work', 'action': p.integration.DRAFT,
                          'nonce': 'd' * 32},
                'base': 'a' * 40, 'phase': 'planning', 'catalog': catalog}

    def test_explicit_module_uses_only_it_and_shared_files(self):
        state = self.state()
        selected = p.planning_catalog(state)
        self.assertEqual(selected, ['JoTasks/owner/status.py',
                                   'JoTasks/owner/tests/test_status.py',
                                   'README.md', 'tests/test_shared.py'])
        self.assertEqual(len(state['catalog']), 1104)
        request = p.prepare_turn(state, 0, selected)
        self.assertEqual(p.checked_request(state | {'request': request}), request)

    def test_other_module_cannot_be_substituted_in_bound_request(self):
        state = self.state()
        unrelated = ['JoLight/module_0.py']
        request = p.prepare_turn(state, 0, unrelated)
        with self.assertRaisesRegex(ValueError, 'PROJECT_CATALOG_SCOPE'):
            p.checked_request(state | {'request': request})

    def test_provider_choice_cannot_escape_named_scope(self):
        state = self.state()
        answer = {'status': 'ready', 'paths': ['JoLight/module_0.py'], 'reason': ''}
        with self.assertRaisesRegex(ValueError, 'PROJECT_PATH_SCOPE'):
            p.select_paths(answer, p.planning_catalog(state), state["grant"]["project"])
        answer['paths'] = ['JoTasks/owner/tests/test_new.py']
        self.assertEqual(p.select_paths(answer, p.planning_catalog(state), state["grant"]["project"]), answer['paths'])

    def test_edit_request_preserves_the_named_scope(self):
        state = self.state()
        for path, accepted in (('JoTasks/owner/status.py', True), ('JoLight/module_0.py', False)):
            with self.subTest(path=path):
                edit_state = state | {'phase':'editing', 'paths':[path]}
                context = {'CONTRIBUTING.md':'Rules.', path:'def status(): pass\n'}
                request = p.prepare_turn(edit_state, 1, context)
                if accepted:
                    self.assertEqual(p.checked_request(edit_state | {'request':request}), request)
                else:
                    with self.assertRaisesRegex(ValueError, 'PROJECT_PATH_SCOPE'):
                        p.checked_request(edit_state | {'request':request})

    def test_ambiguous_or_still_oversized_scope_is_not_truncated(self):
        for goal in ('Work: Jo-System: Verbessere das System.',
                     'Work: Jo-System: JoLight und JoTasks gemeinsam verbessern.'):
            with self.subTest(goal=goal), self.assertRaisesRegex(ValueError, 'PROJECT_CATALOG_SCOPE_REQUIRED'):
                p.planning_catalog(self.state(goal))

    def test_small_catalog_stays_byte_exact(self):
        state = self.state()
        state['catalog'] = ['JoLight/a.py', 'JoTasks/owner/status.py']
        self.assertEqual(p.planning_catalog(state), state['catalog'])


class WorkLargeCatalogRoundtripTests(unittest.TestCase):
    """Use the real owner journal and tick; only the remote transports are fixtures."""
    def setUp(self):
        import test_antigravity_project as fixtures
        fixtures.ProjectTests.setUp(self)
        self.catalog=LargeProjectPlanningScopeTests().state()['catalog']
        from types import SimpleNamespace
        from unittest.mock import Mock
        self.entries=[{'path':path} for path in self.catalog]
        self.remote=SimpleNamespace(verify=Mock(return_value=fixtures.BASE),
                                    tree=Mock(return_value=('b'*40,self.entries)))
        self.fixtures=fixtures

    def run_roundtrip(self, alter_catalog=False):
        from unittest.mock import patch
        import jotasks
        f=self.fixtures
        class FakeWork:
            requests=[]
            def dispatch(self,cfg,request,job_id,nonce,now,checkpoint):
                self.requests.append(request)
                meta={'pr':100,'step':'waiting','expires_at':now+1800};checkpoint(meta);return meta
            def poll(self,meta,request,now):
                return {'proposal':{'status':'ready','paths':['JoTasks/owner/status.py'], 'reason':''},
                        'comment':200,'reported_run':'12345678-0000-0000-0000-000000000001'}
        work=FakeWork()
        with patch.object(p.work,'ready',return_value=True):
            p.admit(jotasks.db,self.fixture.cfg,'Work: Jo-System: JoTasks – Korrigiere den Anbieterstatus.',f.NONCE,
                    session_check=lambda:True,origin_verified=True,key=f.fixtures.KEY,at=f.fixtures.AT)
            self.assertTrue(p.tick(jotasks.db,self.fixture.cfg,lambda:f.fixtures.AT,
                                   clock=lambda:1000,github=self.remote,work_transport=work))
            self.assertEqual(self.fixture.rows()[0]['last_outcome'],'project_work_wait')
            self.assertEqual(len(work.requests),1)
            self.assertEqual(work.requests[0]['context'],['JoTasks/owner/status.py','JoTasks/owner/tests/test_status.py','README.md','tests/test_shared.py'])
            if alter_catalog:
                self.remote.tree.return_value=('b'*40,self.entries[:-1])
            self.assertTrue(p.tick(jotasks.db,self.fixture.cfg,lambda:f.fixtures.AT,
                                   clock=lambda:1031,github=self.remote,work_transport=work))
        row=self.fixture.rows()[0]
        self.assertEqual(len(work.requests),1)
        self.assertEqual(self.remote.verify.call_count,2)
        self.remote.verify.assert_called_with(f.BASE)
        return row,p.load(row,f.fixtures.KEY)

    def test_scoped_plan_receipt_advances_to_edit_ready(self):
        row,state=self.run_roundtrip()
        self.assertEqual(row['last_outcome'],'project_edit_ready')
        self.assertEqual(state['phase'],'edit_ready')
        self.assertEqual(state['paths'],['JoTasks/owner/status.py'])
        self.assertEqual(state['catalog'],self.catalog)
        self.assertEqual(len(state['work_receipts']),1)

    def test_changed_full_catalog_is_not_accepted(self):
        row,state=self.run_roundtrip(alter_catalog=True)
        self.assertEqual(row['status'],'failed')
        self.assertEqual(row['last_outcome'],'PROJECT_TREE_CHANGED')
        self.assertFalse(state.get('work_receipts'))
