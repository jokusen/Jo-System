"""Integration into the real JoTasks owner API; scratch SQLite only."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import jotasks
from agent_router import Task, RoutingBlocked

ID = 'f' * 32


class AgentRouterOwnerIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        paths = patch.multiple(jotasks, DATA=root / 'data', DB=root / 'data/jobs.sqlite3',
                               CFG=root / 'cfg', CONF=root / 'cfg/config.json',
                               BOOT=root / 'cfg/pairing-code.txt')
        paths.start()
        self.addCleanup(paths.stop)
        jotasks.init()

    def test_real_owner_queue_then_exact_idempotent_receipt(self):
        task = Task(ID, 'local.system.read', title='Diagnose', priority=70)
        result = jotasks.route_local_task(task)
        self.assertEqual(result.provider, 'local_jotasks')
        rows = jotasks.list_jobs()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['kind'],rows[0]['origin'],rows[0]['priority'],rows[0]['repeat_seconds']),
                         ('system','agent_router',70,0))
        self.assertEqual(rows[0]['source_ref'], 'agent-router-v1:' + ID)
        self.assertEqual(jotasks.route_local_task(task).job_id, result.job_id)
        self.assertEqual(len(jotasks.list_jobs()), 1)

    def test_conflicting_reuse_fails_before_second_queue_write(self):
        jotasks.route_local_task(Task(ID, 'local.system.read', title='First'))
        with self.assertRaisesRegex(RoutingBlocked,'REQUEST_ID_CONFLICT'):
            jotasks.route_local_task(Task(ID, 'local.services.read', title='Other'))
        self.assertEqual(len(jotasks.list_jobs()), 1)

    def test_software_or_hardware_cannot_enter_existing_queue(self):
        with self.assertRaisesRegex(RoutingBlocked,'CAPABILITY_UNAVAILABLE'):
            jotasks.route_local_task(Task(ID, 'software_change'))
        with self.assertRaisesRegex(RoutingBlocked,'RISK_NOT_ADMITTED'):
            jotasks.route_local_task(Task(ID, 'local.services.read',risk_class='HARDWARE'))
        self.assertEqual(jotasks.list_jobs(), [])


if __name__ == '__main__':
    unittest.main()
