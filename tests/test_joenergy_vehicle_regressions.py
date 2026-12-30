# SPDX-License-Identifier: EUPL-1.2
import unittest, tempfile, json
from pathlib import Path
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from JoEnergy import vehicle_costs as v

class Regressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.meter=self.root
        self.start=datetime(2026,1,1,10,0,tzinfo=timezone.utc)
        self.end=self.start+timedelta(seconds=30)
    def readings(self, rows):
        (self.meter/'2026-01-01.jsonl').write_text(''.join(json.dumps({
        'schema':'jolight.power-telemetry/v1','observed_at_utc':(self.start+timedelta(seconds=offset)).isoformat(),
        'online':online,'metrics':{'energy_import_wh':wh}})+'\n' for offset,wh,online in rows))
    def test_one_sample_not_zero_energy(self):
        self.readings([(0,100,True)])
        self.assertIsNone(v.ev_energy(self.root,self.start,self.end)['charged_kwh'])
    def test_newer_invalid_boundary_not_hidden(self):
        self.readings([(0,100,True),(20,110,True),(30,115,False)])
        self.assertIsNone(v.ev_energy(self.root,self.start,self.end)['charged_kwh'])
    def test_naive_odometer_timestamp_rejected(self):
        with self.assertRaises(ValueError):
            v.append_ev(v.empty_store(),{'odometer_km':100},self.start.replace(tzinfo=None))
    def test_invalid_tariff_rejected(self):
        with self.assertRaises(ValueError):
            v.ev_report([],self.root,float('nan'))
    def test_future_month_not_negative(self):
        now=datetime(2026,1,31,23,59,30,tzinfo=timezone.utc)
        rows=[{'timestamp_utc':(now+timedelta(seconds=60)).isoformat()}]
        self.assertEqual(v.odometer_reminder(rows,now,ZoneInfo('UTC'))['status'],'clock_error')
    def test_invalid_store_order_rejected(self):
        path=self.root/'store.json'
        path.write_text(json.dumps({'schema':v.SCHEMA,'ev_odometer':[{'id':'a','timestamp_utc':self.start.isoformat(),'odometer_km':100},{'id':'b','timestamp_utc':self.end.isoformat(),'odometer_km':50}],'clio_fuel':[]}))
        with self.assertRaises(ValueError):
            v.load_store(path)
    def test_malformed_meter_row_not_skipped(self):
        self.readings([(0,100,True),(30,110,True)])
        path=self.meter/'2026-01-01.jsonl'
        first,second=path.read_text().splitlines()
        path.write_text(first+'\n{bad\n'+second+'\n')
        self.assertIsNone(v.ev_energy(self.root,self.start,self.end)['charged_kwh'])


class ReportSmoke(unittest.TestCase):
    def test_explicit_meter_directory_utc_boundaries_and_true_zero(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            before=datetime(2026,1,1,23,59,tzinfo=timezone.utc)
            after=before+timedelta(seconds=60)
            for stamp in (before,after):
                (path/(stamp.date().isoformat()+'.jsonl')).write_text(json.dumps({
                    'schema':'jolight.power-telemetry/v1','observed_at_utc':stamp.isoformat(),
                    'online':True,'metrics':{'energy_import_wh':100}})+'\n')
            offset=timezone(timedelta(hours=2))
            r=v.ev_energy(path,before.astimezone(offset),after.astimezone(offset))
            self.assertEqual(r['charged_kwh'],0)
            self.assertEqual(r['meter_start'],before.isoformat())
            self.assertEqual(r['meter_end'],after.isoformat())

    def test_cli_valid_report_and_unchanged_files(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            db=path/'records.json'
            db.write_text(json.dumps(v.empty_store()))
            before=db.read_bytes()
            args=[sys.executable,'-B','-m','JoEnergy.vehicle_costs',str(db),str(path),
                  '--tariff','0.25','--timezone','UTC','--as-of','2026-01-01T10:00:00Z']
            result=subprocess.run(args,capture_output=True,text=True,check=True)
            data=json.loads(result.stdout)
            self.assertIsNone(data['ev']['cost_eur'])
            self.assertEqual(data['ev']['tariff_eur_kwh'],0.25)
            self.assertEqual(db.read_bytes(),before)
            self.assertEqual(list(path.iterdir()),[db])
            db.unlink()
            result=subprocess.run(args,capture_output=True,text=True)
            self.assertEqual(result.returncode,2)
            self.assertEqual(result.stdout,'')

    def test_partial_report_explicitly_counts_unrated_and_gapped(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            a=datetime(2026,1,1,10,tzinfo=timezone.utc)
            b=a+timedelta(minutes=10)
            c=b+timedelta(minutes=10)
            (path/'2026-01-01.jsonl').write_text(''.join(json.dumps({
                'schema':'jolight.power-telemetry/v1','observed_at_utc':stamp.isoformat(),
                'online':True,'metrics':{'energy_import_wh':wh}})+'\n' for stamp,wh in [(a,1000),(b,2000)]))
            data=v.empty_store()
            for stamp,km in [(a,100),(b,200),(c,300)]:
                v.append_ev(data,{'odometer_km':km},stamp)
            r=v.ev_report(data['ev_odometer'],path,0.25,now=c)
            self.assertEqual(r['rated_intervals'],1)
            self.assertEqual(r['unrated_intervals'],1)
            self.assertEqual(r['gapped_intervals'],1)
            self.assertFalse(r['all_recorded_intervals_rated'])
            self.assertEqual(r['distance_km'],100)
            self.assertEqual(r['charged_kwh'],1)

    def test_duplicate_json_key_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'records.json'
            p.write_text('{"schema":"joenergy.vehicles/v1","schema":"joenergy.vehicles/v1","ev_odometer":[],"clio_fuel":[]}')
            with self.assertRaises(ValueError):
                v.load_store(p)

if __name__ == '__main__':
    unittest.main()
