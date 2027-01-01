"""Offline tests using only temporary local sample files and SQLite."""
import json
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path

from JoEnergy.health_status import health_snapshot

NOW = 1793400000


class JoEnergyAlertsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'latest.json'
        self.db = Path(self.tmp.name) / 'health?copy#1.sqlite3'
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute('CREATE TABLE alerts (ts INTEGER, level TEXT, code TEXT, detail TEXT)')
        self.report = {'ts': NOW - 3, 'joenergy': {
            '7': {'alarm_active': False, 'fresh': True, 'phase': 'healthy'},
            '8': {'alarm_active': True, 'fresh': False, 'phase': 'alarm'},
        }}
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.report), encoding='utf-8')

    def read(self):
        return health_snapshot(now=NOW, latest_path=self.path, database_path=self.db, heating_unit=7, meter_unit=8)

    def test_different_units_and_history(self):
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute('INSERT INTO alerts VALUES (?,?,?,?)', (NOW-12, 'WARNING',
                'joenergy_data_lost_8', '<script>secret</script>'))
        before = self.db.read_bytes()
        r = self.read()
        self.assertTrue(r['available'])
        self.assertEqual([d['state'] for d in r['devices']], ['healthy', 'alarm'])
        self.assertTrue(r['history_available'])
        self.assertEqual(r['events'][0]['message'], 'Energiezähler: Messdaten ausgefallen')
        self.assertNotIn('secret', json.dumps(r))
        self.assertEqual(before, self.db.read_bytes())

    def test_stale_monitor_never_green(self):
        self.report['ts'] = NOW - 181
        self.write()
        self.assertFalse(self.read()['available'])
        self.assertEqual([d['state'] for d in self.read()['devices']], ['unknown', 'unknown'])

    def test_future_snapshot_rejected(self):
        self.report['ts'] = NOW + 10
        self.write()
        self.assertFalse(self.read()['available'])

    def test_missing_corrupt_or_symlink_snapshot(self):
        self.path.unlink()
        self.assertFalse(self.read()['available'])
        self.path.write_text('{bad', encoding='utf-8')
        self.assertFalse(self.read()['available'])
        self.path.unlink()
        target = Path(self.tmp.name) / 'other.json'
        target.write_text(json.dumps(self.report))
        self.path.symlink_to(target)
        self.assertFalse(self.read()['available'])

    def test_missing_device_is_unknown_not_healthy(self):
        del self.report['joenergy']['8']
        self.write()
        self.assertEqual(self.read()['devices'][1]['state'], 'unknown')

    def test_writer_metadata_cannot_contradict_healthy_state(self):
        for changed in (
            {'age_seconds': 36},
            {'age_seconds': None},
            {'age_seconds': True},
            {'age_seconds': -1},
            {'reason': 'stale_or_invalid'},
            {'reason': None},
            {'observed_at': NOW + 100},
            {'observed_at': NOW - 100},
            {'observed_at': None},
            {'observed_at': True},
        ):
            with self.subTest(changed=changed):
                item = self.report['joenergy']['7']
                item.update(observed_at=NOW-5, age_seconds=2, reason='current')
                item.update(changed)
                self.write()
                result = self.read()
                self.assertTrue(result['available'])
                self.assertFalse(result['devices'][0]['fresh'])
                self.assertEqual(result['devices'][0]['state'], 'checking')
                self.assertEqual(result['devices'][1]['state'], 'alarm')

    def test_writer_freshness_is_at_monitor_check_not_dashboard_read(self):
        self.report['ts'] = NOW - 120
        self.report['joenergy']['7'].update(observed_at=NOW-155,
                                          age_seconds=35, reason='current')
        self.write()
        self.assertEqual(self.read()['devices'][0]['state'], 'healthy')
        self.report['joenergy']['7'].update(observed_at=NOW-120,
                                          age_seconds=0)
        self.write()
        self.assertTrue(self.read()['devices'][0]['fresh'])
        # Writer stores integer seconds in the enclosing snapshot.
        self.report['joenergy']['7'].update(observed_at=NOW-119.5,
                                          age_seconds=0)
        self.write()
        self.assertTrue(self.read()['devices'][0]['fresh'])

    def test_pending_fresh_not_healthy(self):
        self.report['joenergy']['7']['phase'] = 'recovering'
        self.write()
        self.assertEqual(self.read()['devices'][0]['state'], 'checking')

    def test_missing_db_preserves_health(self):
        self.db.unlink()
        r = self.read()
        self.assertTrue(r['available'])
        self.assertFalse(r['history_available'])

    def test_large_unrelated_history_aborts_without_losing_current_status(self):
        with closing(sqlite3.connect(self.db)) as con, con:
            con.executemany('INSERT INTO alerts VALUES (?,?,?,?)',
                ((NOW, 'WARNING', 'unrelated', '') for _ in range(50000)))
        r = self.read()
        self.assertTrue(r['available'])
        self.assertFalse(r['history_available'])
        self.assertEqual(r['devices'][0]['state'], 'healthy')

    def test_wal_copy_refused(self):
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('INSERT INTO alerts VALUES (?,?,?,?)',
                           (NOW-1, 'INFO', 'joenergy_data_restored_7', 'ignored'))
            writer.commit()
            r = self.read()
            self.assertTrue(r['available'])
            self.assertFalse(r['history_available'])

    def test_extreme_stamp_and_invalid_freshness(self):
        self.report['ts'] = 10 ** 400
        self.write()
        self.assertFalse(self.read()['available'])
        self.report['ts'] = NOW - 3
        self.report['joenergy']['7']['fresh'] = 'true'
        self.write()
        self.assertNotEqual(self.read()['devices'][0]['state'], 'healthy')

    def test_cli_copy_and_history(self):
        import subprocess
        import sys
        import time
        self.report['ts'] = int(time.time())
        self.write()
        before = (self.path.read_bytes(), self.db.read_bytes())
        proc = subprocess.run([sys.executable, '-B', '-m', 'JoEnergy.health_status',
            str(self.path), '--database', str(self.db), '--heating-unit', '7',
            '--meter-unit', '8'], capture_output=True, text=True, check=True)
        self.assertEqual([d['state'] for d in json.loads(proc.stdout)['devices']],
                         ['healthy', 'alarm'])
        self.assertEqual(before, (self.path.read_bytes(), self.db.read_bytes()))
        self.assertEqual(len(list(Path(self.tmp.name).iterdir())), 2)

    def test_invalid_unit_selection(self):
        for heating, meter in [(7, 7), (0, 8), (True, 8), (7, 248)]:
            with self.subTest(heating=heating, meter=meter):
                with self.assertRaises(ValueError):
                    health_snapshot(now=NOW, latest_path=self.path, database_path=self.db,
                                    heating_unit=heating, meter_unit=meter)

    def test_history_restricts_event_types_and_size(self):
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute('INSERT INTO alerts VALUES (?,?,?,?)', (NOW, 'WARNING', 'other_secret', 'PRIVATE'))
            for i in range(14):
                con.execute('INSERT INTO alerts VALUES (?,?,?,?)',
                    (NOW-i, 'WARNING', 'joenergy_data_lost_7', 'private'))
        r = self.read()
        self.assertEqual(len(r['events']), 8)
        self.assertNotIn('PRIVATE', json.dumps(r))
        self.assertNotIn('private', json.dumps(r))


if __name__ == '__main__':
    unittest.main()
