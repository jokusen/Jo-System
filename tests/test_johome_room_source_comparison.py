# SPDX-License-Identifier: EUPL-1.2
"""Synthetic contrasts only; no physical sensor timing or cloud/device calls."""
from datetime import datetime,timezone
import json,sqlite3,tempfile,unittest
from pathlib import Path
from JoHome import room_source_comparison as compare

START=1700000000

def iso(t): return datetime.fromtimestamp(t,timezone.utc).isoformat()

def local(t, value=20, receipt=None):
 return {'schema':'joenergy-room-local-v1','state':'partial','recorded_at':iso(t),'local_polled_at':iso(t),'sample_age_confirmed':False,'physical_sensor_at':None,'rooms':{'wohnzimmer':{'online':True,'quality':'gateway_recent_unverified','physical_sample_at':None,'physical_sample_fresh':False,'gateway_received_at':iso(t-5 if receipt is None else receipt),'temperature_c':value}}}

def cloud(t, value=21):
 return {'schema':'joenergy-room-cloud-v1','state':'partial','cloud_polled_at':iso(t),'rooms':{'wohnzimmer':{'online':True,'temperature_c':value}}}

class RoomComparisonTests(unittest.TestCase):
 def test_counts_gaps_distinct_receipts_and_pairs(self):
  rows=[(START+10,cloud(START+10),local(START+10)),
        (START+60,{'schema':'joenergy-room-cloud-v1','state':'not_due'},{'schema':'joenergy-room-local-v1','state':'not_due'}),
        (START+310,cloud(START+310,22),local(START+310,20,receipt=START+5)),
        (START+610,cloud(START+610,19),local(START+610,0)),
        (START+3700,{'schema':'joenergy-room-cloud-v1','state':'unavailable'},local(START+3700,21))]
  report=compare.summarize(rows,start=START,end=START+7200)
  room=report['rooms']['wohnzimmer']
  self.assertEqual(report['local_attempts'],4);self.assertEqual(report['cloud_attempts'],4)
  self.assertEqual(room['local_valid_observations'],4);self.assertEqual(room['local_distinct_receipts'],3)
  self.assertEqual(room['cloud_valid_polls'],3);self.assertEqual(room['local_hours_with_receipt'],2)
  self.assertEqual(room['local_max_gap_seconds'],3505)
  self.assertEqual(room['matched_pairs'],2)
  self.assertEqual(room['median_abs_difference_c'],10.0)
  self.assertFalse(report['physical_sample_time_verified']);self.assertFalse(report['cutover_authorized'])
  self.assertNotIn('temperature_c',json.dumps(report))
  self.assertEqual(report['rooms']['badezimmer']['local_max_gap_seconds'],7200)
 def test_conflicting_duplicate_and_old_values_not_compared(self):
  rows=[(START+10,cloud(START+10),local(START+10,20)),
        (START+100,cloud(START+100),local(START+100,30,receipt=START+5)),
        (START+900,cloud(START+900),local(START+900,20,receipt=START+10))]
  report=compare.summarize(rows,start=START,end=START+1800)
  room=report['rooms']['wohnzimmer'];self.assertEqual(room['local_conflicting_receipts'],1)
  self.assertEqual(room['local_distinct_receipts'],0);self.assertEqual(room['matched_pairs'],0)
  self.assertIsNone(room['median_abs_difference_c'])
 def test_archive_uses_same_shadow_field_and_rejects_explicit_invalid(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'archive.sqlite3'
   with sqlite3.connect(p) as db:
    db.execute('CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)')
    for t,payload in [(START+10,{'room_climate':cloud(START+10),'room_climate_local':local(START+10)}),(START+300,{'room_climate':local(START+300),'room_climate_local':None})]:
     db.execute('INSERT INTO samples VALUES (?,?)',(t,json.dumps(payload)))
   before=p.read_bytes();data=compare.read_copy(p,start=START,end=START+3600)
   self.assertEqual(data['local_attempts'],2);self.assertEqual(data['rooms']['wohnzimmer']['local_distinct_receipts'],1)
   self.assertEqual(data['rooms']['wohnzimmer']['cloud_valid_polls'],1);self.assertEqual(p.read_bytes(),before)
   Path(str(p)+'-wal').write_bytes(b'')
   with self.assertRaises((ValueError,RuntimeError)):compare.read_copy(p,start=START,end=START+3600)
 def test_limits_and_no_duplicate_rows(self):
  with self.assertRaises(ValueError):compare.summarize([],start=START,end=START+86401)
  with self.assertRaises(ValueError):compare.summarize([(START+20,None,None),(START+20,None,None)],start=START,end=START+100)
  report=compare.summarize([],start=START,end=START+100)
  self.assertEqual(report['local_attempts'],0);self.assertEqual(report['rooms']['wohnzimmer']['local_max_gap_seconds'],100)

 def test_historical_window_includes_later_rows_with_in_window_receipts(self):
  end=START+600
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'archive.sqlite3'
   with sqlite3.connect(p) as db:
    db.execute('CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)')
    t=end+100
    db.execute('INSERT INTO samples VALUES (?,?)',(t,json.dumps({'room_climate':cloud(end-4),'room_climate_local':local(t,receipt=end-5)})))
   report=compare.read_copy(p,start=START,end=end)
   room=report['rooms']['wohnzimmer']
   self.assertEqual(report['local_attempts'],0);self.assertEqual(report['cloud_attempts'],0)
   self.assertEqual(room['local_distinct_receipts'],1);self.assertEqual(room['cloud_distinct_polls'],1)
   self.assertEqual(room['matched_pairs'],1);self.assertEqual(room['local_max_gap_seconds'],595)

 def test_environment_uses_same_temporal_basis_and_percent_points_in_one_pass(self):
  t=START+10
  c,l=cloud(t),local(t)
  c['rooms']['wohnzimmer'].update(quality='cloud_polled_age_unverified',humidity_percent=40,battery_percent=100)
  l['rooms']['wohnzimmer'].update(humidity_percent=42,battery_percent=100)
  rows=[(t,c,l)]
  report=compare.summarize_environment(iter(rows),start=START,end=START+600)
  self.assertEqual(report['metrics']['temperature_c'],compare.summarize(rows,start=START,end=START+600))
  hum=report['metrics']['humidity_percent']['rooms']['wohnzimmer']
  bat=report['metrics']['battery_percent']['rooms']['wohnzimmer']
  self.assertEqual(hum['matched_pairs'],1)
  self.assertEqual(hum['median_abs_difference_percent_points'],2)
  self.assertEqual(bat['median_abs_difference_percent_points'],0)
  self.assertFalse(report['physical_sample_time_verified'])
  self.assertFalse(report['cutover_authorized'])
  self.assertNotIn('humidity_c', json.dumps(report))

 def test_environment_rejects_bad_percent_and_conflicting_receipts_per_metric(self):
  t=START+10
  c,l=cloud(t),local(t)
  c['rooms']['wohnzimmer'].update(quality='cloud_polled_age_unverified',humidity_percent=0,battery_percent=99)
  l['rooms']['wohnzimmer'].update(humidity_percent=0,battery_percent=99)
  c2,l2=cloud(t+100),local(t+100,receipt=t-5)
  c2['rooms']['wohnzimmer'].update(quality='cloud_polled_age_unverified',humidity_percent=True,battery_percent=101)
  l2['rooms']['wohnzimmer'].update(humidity_percent=1,battery_percent=99)
  # A separate malformed cloud observation cannot enter environmental comparisons.
  c3,l3=cloud(t+200),local(t+200)
  c3['rooms']['wohnzimmer'].update(quality='missing',humidity_percent=40,battery_percent=80)
  l3['rooms']['wohnzimmer'].update(humidity_percent=float('nan'),battery_percent=-1)
  r=compare.summarize_environment([(t,c,l),(t+100,c2,l2),(t+200,c3,l3)],start=START,end=START+600)
  h=r['metrics']['humidity_percent']['rooms']['wohnzimmer']
  b=r['metrics']['battery_percent']['rooms']['wohnzimmer']
  self.assertEqual(h['local_conflicting_receipts'],1)
  self.assertEqual(h['local_distinct_receipts'],0)
  self.assertEqual(h['cloud_valid_polls'],1)
  self.assertEqual(h['matched_pairs'],0)
  self.assertEqual(b['local_distinct_receipts'],1)
  self.assertEqual(b['cloud_valid_polls'],1)
  self.assertEqual(b['median_abs_difference_percent_points'],0)

 def test_environment_archive_has_only_aggregate_results_and_keeps_default(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'archive.sqlite3';t=START+100
   c,l=cloud(t),local(t)
   c['rooms']['wohnzimmer'].update(quality='cloud_polled_age_unverified',humidity_percent=0,battery_percent=100)
   l['rooms']['wohnzimmer'].update(humidity_percent=0,battery_percent=100)
   with sqlite3.connect(p) as db:
    db.execute('CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)')
    db.execute('INSERT INTO samples VALUES(?,?)',(t,json.dumps({'room_climate':c,'room_climate_local':l})))
   before=p.read_bytes()
   default=compare.read_copy(p,start=START,end=START+600)
   new=compare.read_copy(p,start=START,end=START+600,environment=True)
   self.assertEqual(default,new['metrics']['temperature_c'])
   self.assertEqual(new['metrics']['humidity_percent']['rooms']['wohnzimmer']['median_abs_difference_percent_points'],0)
   self.assertEqual(p.read_bytes(),before)
   self.assertEqual(list(p.parent.iterdir()),[p])
