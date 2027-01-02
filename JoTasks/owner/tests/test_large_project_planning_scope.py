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
