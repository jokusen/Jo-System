# SPDX-License-Identifier: EUPL-1.2
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from JoEnergy import heating_snapshot as hs
from JoEnergy.snapshots.heating_view_copy import wrap_evaluated

BASE=datetime(2026,1,1,10,tzinfo=timezone.utc)
AS_OF=(BASE+timedelta(seconds=10)).isoformat()
def word(unit,fc,address,raw,*,age=0,sample=1,quality='current'):
    return dict(unit=unit,fc=fc,address0=address,raw=raw,sample_id=sample,
                observed_at=(BASE+timedelta(seconds=10-age)).isoformat(),quality=quality)

class HeatingViewCopyTests(unittest.TestCase):
    def run_cli(self,args):
        p=subprocess.run([sys.executable,'-B','-m',*args],capture_output=True,check=True,text=True)
        return json.loads(p.stdout)

    def test_snapshot_cli_roles_and_unchanged_default(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'snapshot.json'
            raw={'as_of':AS_OF,'registers':[word(7,4,3,350),word(7,4,12,0),word(7,2,4,0),word(7,4,2,300,age=10,quality='timeout')]}
            path.write_text(json.dumps(raw));before=path.read_bytes()
            args=['JoEnergy.heating_snapshot',str(path),'--heating-unit','7','--meter-unit','8']
            plain=self.run_cli(args);wrapped=self.run_cli(args+['--view-copy'])
            self.assertEqual(wrapped['schema'],'joenergy.heating-copy/v1');self.assertEqual(wrapped['as_of'],plain['as_of'])
            self.assertEqual(wrapped['roles'],{'heating_unit':7,'meter_unit':8})
            self.assertEqual(wrapped['source_kind'],'register_copy');self.assertFalse(wrapped['report']['control_enabled'])
            for row,original in zip(wrapped['report']['registers'],plain['registers']):
                self.assertEqual(row['reference'],hs.reference(row['fc'],row['address0']))
                self.assertEqual({k:v for k,v in row.items() if k!='reference'},original)
            self.assertEqual(wrapped['report']['cop'],plain['cop']);self.assertEqual(path.read_bytes(),before)
            self.assertTrue(any(r['value'] is False for r in wrapped['report']['registers']))
            self.assertTrue(any(r['value']==0 and r['fresh'] for r in wrapped['report']['registers']))

    def test_capture_cli_provenance_timeout_and_queries(self):
        def frame(tx,unit,fc,body):return struct.pack('>HHHBB',tx,0,len(body)+2,unit,fc)+body
        req=frame(1,7,4,struct.pack('>HH',3,1));resp=frame(1,7,4,b'\x02'+struct.pack('>H',350))
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'rx_2026-01-01.jsonl'
            records=[(0,req),(.1,resp),(1,req)]
            path.write_text(''.join(json.dumps({'timestamp':(BASE+timedelta(seconds=s)).isoformat(),'hex':chunk.hex(),'connection_id':'a'*32})+'\n' for s,chunk in records))
            before=path.read_bytes()
            result=self.run_cli(['JoEnergy.heating_capture','--source',d,'--as-of',AS_OF,'--heating-unit','7','--meter-unit','8','--view-copy'])
            r=result['report'];self.assertEqual(result['source_kind'],'passive_capture_copy')
            self.assertEqual(r['capture_quality']['timeouts'],1);self.assertEqual(r['queries'][0]['count'],2)
            self.assertFalse(r['registers'][0]['fresh']);self.assertEqual(r['registers'][0]['capture_state'],'response_timeout')
            self.assertEqual(path.read_bytes(),before);self.assertFalse(r['provenance_verified'])

    def test_wrap_rejects_control_or_unselected_registers(self):
        report=hs.evaluate([word(7,4,3,350)],AS_OF,heating_unit=7,meter_unit=8)
        for altered in ({**report,'control_enabled':True},{**report,'provenance_verified':True},
                        {**report,'cop':{'confirmed':True}},{**report,'registers':[dict(report['registers'][0],unit=9)]}):
            with self.assertRaises(ValueError):wrap_evaluated(altered,heating_unit=7,meter_unit=8,source_kind='register_copy')

    def test_cannot_relabel_an_evaluated_report_by_swapping_roles(self):
        report=hs.evaluate([word(7,4,3,350),word(8,4,52,10)],AS_OF,heating_unit=7,meter_unit=8)
        with self.assertRaisesRegex(ValueError,'role'):
            wrap_evaluated(report,heating_unit=8,meter_unit=7,source_kind='register_copy')

    def test_wrap_size_and_roles(self):
        report=hs.evaluate([],AS_OF,heating_unit=7,meter_unit=8)
        with self.assertRaises(ValueError):wrap_evaluated(report,heating_unit=7,meter_unit=7,source_kind='register_copy')
        with self.assertRaises(ValueError):wrap_evaluated(dict(report,registers=[{}]*5001),heating_unit=7,meter_unit=8,source_kind='register_copy')
