# SPDX-License-Identifier: EUPL-1.2
"""Synthetic local gateway receipt history; no network or device access."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from JoHealth import room_history_writer as writer
from JoHome.temperature_history import temperature_history

NOW = 1700000000

def iso(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()

def sample(t, age=20):
    return {"source":"shelly_local_ble_relay", "state":"ok",
            "last_local_poll":iso(t), "last_cloud_poll":None,
            "gateway_receipt_time_basis":"approximate_untrusted_lan", "control_enabled":False,
            "readings":[{"label":name,"online":True,"status_recent":True,
                         "status_quality":"gateway_recent_unverified", "temperature_c":0,
                         "humidity_percent":50,"battery_percent":80,
                         "gateway_received_at":iso(t-age),"gateway_age_seconds":age,
                         "physical_sample_at":None,"physical_sample_time_verified":False,
                         "identity_verified":False} for name in writer.ROOMS]}

class LocalRoomHistoryTests(unittest.TestCase):
    def test_normalizes_local_without_claiming_physical_time(self):
        data=sample(NOW)
        data['readings'][0]['private_mac']='do-not-copy'
        result=writer.normalize_local(data,NOW)
        self.assertEqual(result['schema'],'joenergy-room-local-v1')
        self.assertEqual(result['state'],'local_ok_age_unverified')
        self.assertEqual(result['rooms']['wohnzimmer']['temperature_c'],0)
        self.assertFalse(result['sample_age_confirmed'])
        self.assertIsNone(result['rooms']['wohnzimmer']['physical_sample_at'])
        self.assertNotIn('do-not-copy',json.dumps(result))

    def test_bad_receipts_do_not_become_measurements(self):
        for change in ({'gateway_age_seconds':601}, {'gateway_received_at':iso(NOW+1)},
                       {'gateway_received_at':iso(NOW-21)}, {'physical_sample_time_verified':True},
                       {'status_recent':False}, {'temperature_c':56}):
            with self.subTest(change=change):
                data=sample(NOW);data['readings'][0].update(change)
                report=writer.normalize_local(data,NOW)
                self.assertEqual(report['state'],'partial')
                self.assertIsNone(report['rooms']['wohnzimmer']['temperature_c'])
                self.assertEqual(report['rooms']['draussen' if 'draussen' in report['rooms'] else 'draußen']['temperature_c'],0)
        data=sample(NOW);data['readings'][1]['label']=' WOHNZIMMER '
        self.assertEqual(writer.normalize_local(data,NOW)['state'],'invalid_room')

    def test_collect_and_read_local_archive_without_cloud(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'health.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE meta (key TEXT PRIMARY KEY,val TEXT)')
                db.execute('CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)')
                for t in (NOW-600,NOW-540,NOW-300):
                    local=writer.collect(db,t,lambda:sample(t),source='local')
                    db.execute('INSERT INTO samples VALUES (?,?)',(t,json.dumps({'room_climate':local})))
                self.assertEqual(local['state'],'local_ok_age_unverified')
                self.assertEqual(writer.collect(db,NOW-299,lambda: self.fail('unexpected reader'),source='local')['state'],'not_due')
            before=path.read_bytes()
            report=temperature_history('6h',db=path,heating_key='7',now=NOW,room_source='local')
            self.assertEqual(report['rooms_time_basis'],'local_gateway_receipt')
            self.assertEqual(report['series']['wohnzimmer'],[[NOW-620,0],[NOW-320,0]])
            self.assertIsNone(report['rooms_physical_sensor_at'])
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(temperature_history('6h',db=path,heating_key='7',now=NOW)['series']['wohnzimmer'],[])

    def test_local_and_cloud_cadence_separate_and_invalid_poll_fails_closed(self):
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE meta (key TEXT PRIMARY KEY,val TEXT)')
            self.assertIsNone(writer.collect(db,NOW,source='local'))
            self.assertEqual(writer.collect(db,NOW,lambda:sample(NOW),source='local')['state'],'local_ok_age_unverified')
            self.assertEqual(writer.collect(db,NOW,lambda:None)['state'],'unavailable')
            self.assertEqual(writer.collect(db,NOW+300,lambda:sample(NOW),source='local')['state'],'invalid_poll_time')
            self.assertEqual(writer.normalize_local(sample(NOW+1),NOW)['state'],'invalid_poll_time')
            self.assertEqual(writer.normalize_local(sample(NOW),NOW,last_poll=NOW)['state'],'repeated_poll')

    def test_archive_rejects_stale_unknown_or_cloud_receipt_and_keeps_real_zero(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'health.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)')
                for i, t in enumerate(range(NOW-1800,NOW,300)):
                    data=writer.normalize_local(sample(t),t)
                    if i==1: data['rooms']['wohnzimmer']['gateway_received_at']=iso(t-601)
                    if i==2: data['rooms']['wohnzimmer']['physical_sample_fresh']=True
                    if i==3: data={'schema':'joenergy-room-cloud-v1','state':'cloud_ok_age_unverified','cloud_polled_at':iso(t),'rooms':{'wohnzimmer':{'online':True,'temperature_c':42}}}
                    if i==4: data['rooms']['wohnzimmer']['gateway_received_at']=iso(t+1)
                    db.execute('INSERT INTO samples VALUES (?,?)',(t,json.dumps({'room_climate':data})))
            report=temperature_history('6h',db=path,heating_key='7',now=NOW,room_source='local')
            self.assertEqual(report['series']['wohnzimmer'],[[NOW-1820,0],[NOW-1500,None],[NOW-320,0]])

    def test_local_coverage_separate_from_cloud_and_physical_evidence(self):
        from JoHome.heating_coverage import history_evidence
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'health.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)')
                for t in (NOW-2*86400+60,NOW-86400+60):
                    local=writer.normalize_local(sample(t),t)
                    db.execute('INSERT INTO samples VALUES (?,?)',(t,json.dumps({'room_climate':local})))
                bad=writer.normalize_local(sample(NOW-300),NOW-300)
                bad['rooms']['wohnzimmer']['gateway_received_at']=iso(NOW-1000)
                db.execute('INSERT INTO samples VALUES (?,?)',(NOW-300,json.dumps({'room_climate':bad})))
            report=history_evidence(db=path,heating_key='7',now=NOW)
            self.assertEqual(report['room_local_gateway_days']['wohnzimmer'],2)
            self.assertEqual(report['room_cloud_days']['wohnzimmer'],0)
            self.assertEqual(report['room_verified_days']['wohnzimmer'],0)
            self.assertFalse(report['control_enabled'])

    def test_parallel_shadow_history_keeps_cloud_and_local_distinct(self):
        """The established Health row can keep both sources during cutover."""
        from JoHome.heating_coverage import history_evidence
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'health.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)')
                for t in (NOW-600,NOW-300):
                    local=writer.normalize_local(sample(t),t)
                    cloud={'schema':'joenergy-room-cloud-v1','state':'cloud_ok_age_unverified','cloud_polled_at':iso(t),'rooms':{'wohnzimmer':{'online':True,'temperature_c':21}}}
                    db.execute('INSERT INTO samples VALUES (?,?)',(t,json.dumps({'room_climate':cloud,'room_climate_local':local})))
            previous=path.read_bytes()
            cloud=temperature_history('6h',db=path,heating_key='7',now=NOW)
            local=temperature_history('6h',db=path,heating_key='7',now=NOW,room_source='local')
            self.assertEqual(cloud['series']['wohnzimmer'],[[NOW-600,21],[NOW-300,21]])
            self.assertEqual(local['series']['wohnzimmer'],[[NOW-620,0],[NOW-320,0]])
            coverage=history_evidence(db=path,heating_key='7',now=NOW)
            self.assertEqual(coverage['room_local_gateway_days']['wohnzimmer'],1)
            self.assertEqual(coverage['room_cloud_days']['wohnzimmer'],1)
            self.assertEqual(coverage['room_verified_days']['wohnzimmer'],0)
            self.assertEqual(path.read_bytes(),previous)

    def test_explicit_invalid_shadow_does_not_fall_back_to_old_local_or_cloud(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'health.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)')
                local=writer.normalize_local(sample(NOW-300),NOW-300)
                db.execute('INSERT INTO samples VALUES (?,?)',(NOW-300,json.dumps({'room_climate':local,'room_climate_local':None})))
            report=temperature_history('6h',db=path,heating_key='7',now=NOW,room_source='local')
            self.assertEqual(report['series']['wohnzimmer'],[])
