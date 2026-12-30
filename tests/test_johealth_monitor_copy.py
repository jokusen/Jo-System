# SPDX-License-Identifier: EUPL-1.2
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from JoHealth import history
from JoHealth.monitor_copy import drive_data

NOW=1767261600

class MonitorCopyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.db=Path(self.temp.name)/'health.sqlite3'
        with sqlite3.connect(self.db) as c:
            c.execute('CREATE TABLE samples(ts INTEGER PRIMARY KEY,payload TEXT)')
            c.execute('CREATE TABLE alerts(ts INTEGER,level TEXT,code TEXT,detail TEXT)')
    def add(self,ts,payload):
        with sqlite3.connect(self.db) as c:
            c.execute('INSERT INTO samples VALUES (?,?)',(ts,json.dumps(payload) if isinstance(payload,dict) else payload))
    def test_exact_history_and_monitor_projection_without_private_details(self):
        self.add(NOW-120,{'ts':NOW-120,'cpu_pct':8})
        self.add(NOW-60,{'ts':NOW-60,'cpu_pct':20,'mem_pct':32,
            'smart':{'disk-example':{'model':'Example SSD','serial':'private-serial','smart':{'SmartNumBadSectors':0,'SmartFailing':False,'SmartUpdated':NOW-100,'temp_c':35}}},
            'storage':{'Example volume':{'used_pct':40,'free':1000}},'services':{'example.service':'active'}})
        self.add(NOW+1,{'ts':NOW+1,'cpu_pct':99})
        with sqlite3.connect(self.db) as c:
            c.executemany('INSERT INTO alerts VALUES (?,?,?,?)',[(NOW-7200,'WARNING','io','private-detail'),(NOW-30,'CRITICAL','disk','private-detail'),(NOW+1,'CRITICAL','future','future-detail'),(NOW-86401,'CRITICAL','old','old-detail')])
        result=history.report(1,db_path=self.db,now=NOW,monitor=True)
        self.assertEqual(result['schema'],'jostage.monitor-copy/v1');r=result['health']
        self.assertEqual(r['last_sample_ts'],NOW-60);self.assertEqual(r['latest']['cpu_pct'],20)
        self.assertEqual([x['ts'] for x in r['points']],[NOW-120,NOW-60])
        self.assertEqual([x['message'] for x in r['alerts']],['disk','io'])
        self.assertEqual(r['drives'][0]['failing'],False);self.assertEqual(r['drives'][0]['bad_sectors'],0)
        self.assertEqual(r['storage'][0]['free_bytes'],1000);self.assertEqual(r['services'][0]['state'],'active')
        self.assertNotIn('private-serial',json.dumps(result));self.assertNotIn('private-detail',json.dumps(result))
        before=self.db.read_bytes()
        cli=subprocess.run([sys.executable,'-B','-m','JoHealth.history',str(self.db),'--hours','1','--as-of',str(NOW),'--monitor-copy'],capture_output=True,check=True,text=True)
        self.assertEqual(json.loads(cli.stdout),result)
        self.assertEqual(self.db.read_bytes(),before)
        normal=history.report(1,db_path=self.db,now=NOW)
        self.assertEqual(normal['schema'],'johealth.history/v1');self.assertEqual(normal['alerts']['WARNING'],0)
    def test_stale_missing_and_positive_smart_hints(self):
        raw={'smart':{'a':{'smart':{'SmartNumBadSectors':0,'SmartFailing':False}},
             'b':{'smart':{'SmartNumBadSectors':4,'SmartFailing':True,'SmartUpdated':NOW-4000}},
             'c':{'smart':{'SmartNumBadSectors':0,'SmartFailing':False,'SmartUpdated':NOW+1}}}}
        a,b,c=drive_data(raw,now=NOW,snapshot_ts=NOW)
        self.assertIsNone(a['failing']);self.assertIsNone(a['bad_sectors']);self.assertEqual(a['smart_quality'],'unknown')
        self.assertEqual(b['bad_sectors'],4);self.assertIs(b['failing'],True);self.assertEqual(b['smart_quality'],'stale')
        self.assertIsNone(c['failing']);self.assertIsNone(c['smart_updated'])
    def test_invalid_latest_does_not_fall_back_to_old_drive_state(self):
        self.add(NOW-60,{'ts':NOW-60,'smart':{'a':{'smart':{'SmartNumBadSectors':0,'SmartFailing':False,'SmartUpdated':NOW-60}}}})
        self.add(NOW,'{"ts":1}')
        r=history.report(1,db_path=self.db,now=NOW,monitor=True)['health']
        self.assertEqual(r['last_sample_ts'],NOW);self.assertEqual(r['latest']['quality'],'invalid_snapshot')
        self.assertEqual(r['drives'],[]);self.assertEqual(r['services'],[]);self.assertEqual(r['storage'],[])
        self.assertIsNone(r['latest']['cpu_pct'])
    def test_empty_and_too_many_points(self):
        self.assertFalse(history.report(1,db_path=self.db,now=NOW,monitor=True)['health']['available'])
        with sqlite3.connect(self.db) as c:
            c.executemany('INSERT INTO samples VALUES (?,?)',((n,json.dumps({'ts':n})) for n in range(NOW-5000,NOW+1)))
        with self.assertRaisesRegex(ValueError,'row limit'):
            history.report(6,db_path=self.db,now=NOW,monitor=True)
    def test_backup_change_during_projection_is_rejected(self):
        self.add(NOW,{'ts':NOW,'cpu_pct':10})
        original=history._point
        def changed(ts,raw):
            value=original(ts,raw)
            info=self.db.stat();os.utime(self.db,ns=(info.st_atime_ns,info.st_mtime_ns+1000000000))
            return value
        with patch.object(history,'_point',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'backup changed'):
                history.report(1,db_path=self.db,now=NOW,monitor=True)

    def test_alert_limit_is_not_silent(self):
        self.add(NOW,{'ts':NOW,'cpu_pct':2})
        with sqlite3.connect(self.db) as c:
            c.executemany('INSERT INTO alerts VALUES (?,?,?,?)',[(NOW,'WARNING','demo','private')]*5001)
        with self.assertRaisesRegex(ValueError,'alert limit'):
            history.report(1,db_path=self.db,now=NOW,monitor=True)
