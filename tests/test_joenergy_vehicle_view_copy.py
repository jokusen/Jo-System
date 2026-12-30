# SPDX-License-Identifier: EUPL-1.2
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
from JoEnergy import vehicle_costs as vc
from JoEnergy.snapshots.vehicle_view_copy import wrap_evaluated

NOW=datetime(2026,2,1,1,tzinfo=timezone.utc)

class VehicleViewCopyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.records=self.root/'vehicles.json';self.meters=self.root/'meters';self.meters.mkdir()
        self.store={'schema':vc.SCHEMA,'ev_odometer':[{'id':'synthetic-private-a','timestamp_utc':'2026-01-01T10:00:00Z','odometer_km':10000,'extra':'synthetic-private-extra'},
                 {'id':'synthetic-private-b','timestamp_utc':'2026-01-01T10:10:00Z','odometer_km':10100}],
                 'clio_fuel':[{'id':'synthetic-private-c','date':'2026-01-01','odometer_km':20000,'liters':40,'price_eur_l':1.5,'full_tank':True},
                 {'id':'synthetic-private-d','date':'2026-01-02','odometer_km':20400,'liters':30,'price_eur_l':1.5,'full_tank':True}]}
        self.records.write_text(json.dumps(self.store))
        self.meter=self.meters/'2026-01-01.jsonl'
        self.meter.write_text(''.join(json.dumps({'schema':'jolight.power-telemetry/v1','observed_at_utc':t,'online':True,'metrics':{'energy_import_wh':wh}})+'\n' for t,wh in [('2026-01-01T10:00:00Z',10000),('2026-01-01T10:10:00Z',15000)]))
    def test_existing_report_cli_and_historical_view(self):
        args=[sys.executable,'-B','-m','JoEnergy.vehicle_costs',str(self.records),str(self.meters),'--tariff','0.25','--timezone','Europe/Berlin','--as-of',NOW.isoformat()]
        old=self.records.read_bytes();meter=self.meter.read_bytes()
        plain=json.loads(subprocess.run(args,capture_output=True,check=True,text=True).stdout)
        copy=json.loads(subprocess.run(args+['--view-copy'],capture_output=True,check=True,text=True).stdout)
        self.assertEqual(copy['schema'],'joenergy.vehicle-copy/v1');self.assertEqual(copy['timezone'],'Europe/Berlin')
        ev=copy['report']['ev'];clio=copy['report']['clio']
        self.assertEqual(ev['eur_per_100km'],plain['ev']['eur_per_100km']);self.assertEqual(ev['eur_per_100km'],1.25)
        self.assertEqual(clio['eur_per_100km'],11.25);self.assertEqual(ev['gapped_intervals'],1)
        self.assertEqual(ev['intervals'][0]['quality'],'has_gaps');self.assertEqual(ev['odometer_reminder']['status'],'due')
        self.assertNotIn('synthetic-private',json.dumps(copy));self.assertEqual(self.records.read_bytes(),old);self.assertEqual(self.meter.read_bytes(),meter)
    def test_explicit_view_reference_and_no_future_records_before_meter_read(self):
        zone=ZoneInfo('Europe/Berlin')
        with patch.object(vc,'ev_energy',side_effect=AssertionError('meter read must not start')):
            with self.assertRaises(ValueError):vc.report(self.records,self.meters,.25,now=None,tz=zone,view_copy=True)
            with self.assertRaisesRegex(ValueError,'future|reference'):
                vc.report(self.records,self.meters,.25,now=datetime(2026,1,1,10,5,tzinfo=timezone.utc),tz=zone,view_copy=True)
            with self.assertRaisesRegex(ValueError,'future|reference'):
                vc.report(self.records,self.meters,.25,now=datetime(2026,1,1,12,tzinfo=timezone.utc),tz=zone,view_copy=True)
    def test_month_reminder_bound_to_explicit_timezone(self):
        zone=ZoneInfo('America/New_York');as_of=datetime(2026,2,1,0,15,tzinfo=timezone.utc)
        result=vc.report(self.records,self.meters,.25,now=as_of,tz=zone,view_copy=True)
        self.assertEqual(result['timezone'],'America/New_York')
        self.assertEqual(result['report']['ev']['odometer_reminder']['current_month'],'2026-01')
        self.assertEqual(result['report']['ev']['odometer_reminder']['status'],'complete')
        raw=vc.report(self.records,self.meters,.25,now=as_of,tz=zone)
        with self.assertRaisesRegex(ValueError,'reminder'):
            wrap_evaluated(raw,now=as_of,tz=ZoneInfo('Europe/Berlin'))
    def test_empty_and_zero_are_distinct(self):
        self.records.write_text(json.dumps(vc.empty_store()))
        empty=vc.report(self.records,self.meters,0,now=NOW,tz=ZoneInfo('UTC'),view_copy=True)
        self.assertIsNone(empty['report']['ev']['eur_per_100km']);self.assertEqual(empty['report']['ev']['odometer_reminder']['status'],'first_entry')
        self.records.write_text(json.dumps(self.store))
        zero=vc.report(self.records,self.meters,0,now=NOW,tz=ZoneInfo('UTC'),view_copy=True)
        self.assertEqual(zero['report']['ev']['eur_per_100km'],0);self.assertEqual(zero['report']['ev']['rated_intervals'],1)
