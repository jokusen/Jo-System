# SPDX-License-Identifier: EUPL-1.2
"""Offline transitions using the real decoder and temporary SQLite/capture files."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone

from JoHealth import device_freshness as freshness
from JoEnergy.health_status import health_snapshot


class DeviceHealthTests(unittest.TestCase):
    def setUp(self):
        self.module = freshness
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / 'health.sqlite3'
        self.c = sqlite3.connect(self.db)
        self.addCleanup(self.c.close)
        self.c.executescript('CREATE TABLE meta (key TEXT PRIMARY KEY,val TEXT);'
                             'CREATE TABLE alerts (ts INTEGER,level TEXT,code TEXT,detail TEXT);')

    def observations(self, now, lg=True, eastron=True):
        return {str(unit): {'fresh': good, 'observed_at': now-2 if good else now-100,
                            'reason': 'current' if good else 'stale'}
                for unit, good in ((17, lg), (42, eastron))}

    def check(self, now, lg=True, eastron=True):
        result = self.module.check(self.c, now, self.observations(now, lg, eastron), heating_unit=17, meter_unit=42)
        self.c.commit()
        return result

    def events(self):
        return self.c.execute('SELECT level,code FROM alerts ORDER BY rowid').fetchall()

    def test_fresh_eastron_cannot_mask_missing_lg(self):
        self.check(1000, lg=False)
        self.assertEqual(self.events(), [])
        out = self.check(1060, lg=False)
        self.assertEqual(self.events(), [('WARNING', 'joenergy_data_lost_17')])
        self.assertTrue(out['17']['alarm_active'])
        self.assertFalse(out['42']['alarm_active'])

    def test_short_gap_does_not_raise_warning_or_false_recovery(self):
        self.check(1000)
        self.check(1060, lg=False)
        self.check(1120)
        self.check(1180)
        self.assertEqual(self.events(), [])

    def test_each_device_warns_once_then_recovers_after_sustained_fresh_data(self):
        self.check(1000, lg=False, eastron=False)
        self.check(1060, lg=False, eastron=False)
        self.check(5000, lg=False, eastron=False)
        self.assertEqual(len(self.events()), 2)
        self.check(5060)
        self.assertEqual(len(self.events()), 2)
        out = self.check(5120)
        self.assertEqual(self.events(), [('WARNING','joenergy_data_lost_17'),
            ('WARNING','joenergy_data_lost_42'), ('INFO','joenergy_data_restored_17'),
            ('INFO','joenergy_data_restored_42')])
        self.assertFalse(out['17']['alarm_active'])

    def test_intermittent_recovery_does_not_clear_alarm(self):
        self.check(1000, lg=False)
        self.check(1060, lg=False)
        self.check(1120)
        self.check(1180, lg=False)
        self.check(1240)
        self.assertEqual(len(self.events()), 1)
        self.check(1300)
        self.assertEqual(len(self.events()), 2)

    def test_restart_preserves_pending_and_active_episode(self):
        self.check(1000, eastron=False)
        self.c.close()
        self.c = sqlite3.connect(self.db)
        self.check(1060, eastron=False)
        self.c.close()
        self.c = sqlite3.connect(self.db)
        self.check(1120, eastron=False)
        self.check(1180)
        self.c.close()
        self.c = sqlite3.connect(self.db)
        self.check(1240)
        self.assertEqual(self.events(), [('WARNING','joenergy_data_lost_42'),
                                         ('INFO','joenergy_data_restored_42')])

    def test_new_episode_within_hour_is_not_suppressed(self):
        for t, bad in ((1000,True),(1060,True),(1120,False),(1180,False),
                       (1240,True),(1300,True)):
            self.check(t, lg=not bad)
        self.assertEqual([code for level,code in self.events()],
            ['joenergy_data_lost_17','joenergy_data_restored_17','joenergy_data_lost_17'])

    def test_rollback_cannot_emit_recovery_or_instant_warning(self):
        self.check(1000, lg=False)
        self.check(900, lg=False)
        self.assertEqual(self.events(), [])
        self.check(960, lg=False)
        self.check(800)
        self.assertEqual(len(self.events()),1)
        self.check(860)
        self.assertEqual(len(self.events()),2)

    def test_event_and_state_rollback_together(self):
        self.check(1000, lg=False)
        self.module.check(self.c,1060,self.observations(1060,lg=False),heating_unit=17,meter_unit=42)
        self.c.rollback()
        self.check(1060,lg=False)
        self.assertEqual(len(self.events()),1)

    def report(self, now=2000):
        at=datetime.fromtimestamp(now-2,timezone.utc).isoformat()
        return {'source':{'provenance':'passive_hems_capture','own_modbus_requests':False},
                'registers':[{'unit':17,'fc':4,'address0':2,'quality':'current',
                              'fresh':True,'units':'°C','value':40.0,'observed_at':at}],
                'meter':{'active_power_w':{'value':90.0,'units':'W','fresh':True,'observed_at':at}}}

    def read(self, report, now=2000):
        return self.module.read_devices(now,report,heating_unit=17,meter_unit=42)

    def test_valid_fast_answer_and_temperature(self):
        out=self.read(self.report())
        self.assertTrue(out['17']['fresh'])
        self.assertTrue(out['42']['fresh'])
        self.assertEqual(out['17']['temperatures']['return_c']['value_c'],40.0)

    def test_slow_register_does_not_hide_missing_fast_poll(self):
        report=self.report()
        report['registers'][0]['address0']=38
        self.assertFalse(self.read(report)['17']['fresh'])

    def test_unverified_source_never_marks_either_device_fresh(self):
        report=self.report()
        report['source']['own_modbus_requests']=True
        self.assertFalse(any(x['fresh'] for x in self.read(report).values()))

    def test_invalid_freshness_flag_and_stale_quality(self):
        report=self.report()
        report['registers'][0].update(quality='stale',fresh=False)
        self.assertFalse(self.read(report)['17']['fresh'])

    def test_future_and_malformed_measurements_fail_closed(self):
        report=self.report()
        report['registers'][0]['observed_at']='2099-01-01T00:00:00+00:00'
        report['meter']['active_power_w']['observed_at']='bad'
        out=self.read(report)
        self.assertFalse(out['17']['fresh'])
        self.assertFalse(out['42']['fresh'])

    def test_invalidated_power_is_not_fresh_despite_recent_timestamp(self):
        report=self.report()
        report['meter']['active_power_w']['fresh']=False
        self.assertFalse(self.read(report)['42']['fresh'])

    def test_non_numeric_power_and_missing_value_are_not_fresh(self):
        for v in (None,float('nan'),True,10**400):
            with self.subTest(v=type(v).__name__):
                report=self.report()
                report['meter']['active_power_w']['value']=v
                self.assertFalse(self.read(report)['42']['fresh'])

    def test_missing_value_in_register_not_fresh(self):
        report=self.report()
        report['registers'][0]['value']=None
        self.assertFalse(self.read(report)['17']['fresh'])

    def test_unknown_temperature_duplicate_does_not_replace_valid_value(self):
        report=self.report()
        first=report['registers'][0]
        report['registers'].append(dict(first,value=41.0))
        self.assertNotIn('return_c',self.read(report)['17']['temperatures'])

    def test_unobserved_monitor_gap_does_not_prove_continuous_loss(self):
        self.check(1000,lg=False)
        self.check(2000,lg=False)
        self.assertEqual(self.events(),[])
        self.check(2060,lg=False)
        self.assertEqual(len(self.events()),1)

    def test_future_observation_time_removed(self):
        rows=self.observations(1000)
        rows['17']['observed_at']=1010
        out=self.module.check(self.c,1000,rows,heating_unit=17,meter_unit=42)
        self.assertIsNone(out['17']['observed_at'])
        self.assertIsNone(out['17']['age_seconds'])

    def test_writer_does_not_copy_unknown_temperature_fields_or_reason(self):
        rows=self.observations(1000,lg=False)
        rows['17']['reason']='private diagnostic detail'
        rows['17']['temperatures']={'return_c':{'value_c':40,'observed_at':998,
                                                 'private':'hidden'},
                                    'other':{'value_c':21,'observed_at':998}}
        out=self.module.check(self.c,1000,rows,heating_unit=17,meter_unit=42)
        serialized=json.dumps(out)
        self.assertNotIn('private',serialized)
        self.assertNotIn('hidden',serialized)
        self.assertNotIn('other',serialized)
        self.assertEqual(out['17']['temperatures']['return_c'],
                         {'value_c':40,'observed_at':998})

    def test_event_ids_survive_retention(self):
        self.module.append_alert(self.c,1000,'WARNING','demo','sample')
        first=self.c.execute('SELECT rowid FROM alerts').fetchone()[0]
        self.c.execute('DELETE FROM alerts')
        self.module.append_alert(self.c,1060,'INFO','demo','sample')
        self.assertGreater(self.c.execute('SELECT rowid FROM alerts').fetchone()[0],first)

    def test_recovery_cannot_bridge_monitor_downtime(self):
        self.check(1000,lg=False)
        self.check(1060,lg=False)
        self.check(1120)
        self.check(2000)
        self.assertEqual(len(self.events()),1)
        self.check(2060)
        self.assertEqual(len(self.events()),2)

    def test_existing_read_only_dashboard_can_read_writer_snapshot(self):
        now=1700000000
        self.check(now-60,lg=False)
        result=self.check(now,lg=False)
        path=self.root/'latest.json'
        path.write_text(json.dumps({'ts':now,'joenergy':result}))
        self.c.commit()
        snapshot=health_snapshot(latest_path=path,database_path=self.db,
                                 heating_unit=17,meter_unit=42,now=now)
        self.assertTrue(snapshot['available'])
        self.assertTrue(snapshot['history_available'])
        self.assertEqual(snapshot['devices'][0]['state'],'alarm')
        self.assertEqual(snapshot['devices'][1]['state'],'healthy')
        self.assertEqual(snapshot['events'][0]['code'],'joenergy_data_lost_17')

if __name__=='__main__':unittest.main()
