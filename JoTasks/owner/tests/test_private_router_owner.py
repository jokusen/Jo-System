"""Private ingress through the actual owner, using only temporary SQLite."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import control
import jotasks


class PrivateRouterOwnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        paths = patch.multiple(jotasks, DATA=base, DB=base/'jobs.sqlite3',
                               CFG=base/'cfg', CONF=base/'cfg/config.json',
                               BOOT=base/'cfg/pairing-code.txt')
        paths.start()
        self.addCleanup(paths.stop)
        jotasks.init()
        self.msg = dict(action='queue', kind='system', title='Status',
                        priority=50, repeat_seconds=0, request_id='b'*32)

    def send(self, **changes):
        return control.enqueue({**self.msg, **changes}, jotasks.route_control_job)

    def test_ingress_all_existing_kinds_and_daily_compatibility(self):
        for number, kind in enumerate(sorted(control.KINDS)):
            job = self.send(kind=kind, request_id=f'{number:032x}')
            self.assertEqual(jotasks.list_jobs()[0]['id'], job)
        self.send(repeat_seconds=86400, request_id='c'*32)
        self.assertEqual(len(jotasks.list_jobs()), len(control.KINDS)+1)

    def test_changed_payload_cannot_reuse_persisted_request_id(self):
        job = self.send()
        for change in ({'title':'Other'}, {'kind':'services'}, {'priority':70},
                       {'repeat_seconds':86400}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.send(**change)
        self.assertEqual(self.send(), job)
        self.assertEqual(len(jotasks.list_jobs()), 1)

    def test_blank_and_default_titles_match_existing_owner_semantics(self):
        for number, title in enumerate(('', '   ', '  Status  '), 100):
            job = self.send(title=title, request_id=f'{number:032x}')
            self.assertEqual(self.send(title=title, request_id=f'{number:032x}'), job)
            self.assertEqual(jotasks.list_jobs()[0]['title'],
                             (title or jotasks.KINDS['system']).strip())

    def test_restart_replay_returns_original_completed_job(self):
        job = self.send(title='  Status  ')
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='done',result='verified' WHERE id=?", (job,))
        jotasks.init(recover_running=True)
        self.assertEqual(self.send(title='  Status  '), job)
        self.assertEqual(jotasks.list_jobs()[0]['result'], 'verified')

    def test_concurrent_replays_and_conflicts_create_one_job(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(lambda _: self.send(), range(16)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(jotasks.list_jobs()), 1)
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(self.send, title='Conflict') for _ in range(4)]
            for f in futures:
                with self.assertRaises(ValueError):
                    f.result()

    def test_direct_callback_rejects_untrusted_origin_and_scope(self):
        for change in ({'origin':'github'}, {'source_ref':'other:'+'b'*32},
                       {'kind':'software_change'}, {'kind':'recovery'}):
            args = dict(kind='system', title='Status', priority=50, repeat_seconds=0,
                        origin='jocontrol', source_ref='jocontrol:'+'b'*32)
            with self.subTest(change=change), self.assertRaises(ValueError):
                jotasks.route_control_job(**{**args, **change})
        self.assertEqual(jotasks.list_jobs(), [])
