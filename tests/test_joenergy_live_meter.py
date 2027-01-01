# SPDX-License-Identifier: EUPL-1.2
"""Synthetic local journal tail integrity and current-view eligibility."""
from datetime import datetime,timedelta,timezone
import json,tempfile,unittest
from pathlib import Path
from JoPower.telemetry_record import PowerTelemetryRecord,PowerSourceDescriptor,PowerDomain,_sha256_json
from JoEnergy import live_meter as meter
NOW=datetime(2027,1,1,12,tzinfo=timezone.utc)
SRC=PowerSourceDescriptor('synthetic',PowerDomain.HOUSE_MAIN,'shelly_em','test-device','em:0',True)

def row(*,age=5,online=True,quality='raw',metrics=None,source=SRC,extra=None):
 if extra is None:extra={'energy_observed_at_utc':(NOW-timedelta(seconds=age)).isoformat()}
 return PowerTelemetryRecord(source,(NOW-timedelta(seconds=age)).isoformat(),100,metrics if metrics is not None else {'total_active_power_w':0,'energy_import_wh':0},online,quality,extra=extra).to_dict()

def signed(d):
 d=dict(d);d.pop('record_id',None);d['record_id']=_sha256_json(d);return d

class LiveMeterTests(unittest.TestCase):
 def setUp(self):
  t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.path=Path(t.name)/'2027-01-01.jsonl'
 def write(self,*rows):self.path.write_text(''.join(json.dumps(x)+'\n' for x in rows))
 def view(self,**kwargs):
  kwargs.setdefault('corrector',lambda raw,stamp:{**raw,'calibration_valid':True})
  return meter.read_meter_view([self.path],role='house',source=SRC,now=NOW,**kwargs)
 def test_valid_zero_and_explicit_descriptor(self):
  self.write(row());result=self.view();self.assertTrue(result['available']);self.assertTrue(result['fresh']);self.assertEqual(result['power_w'],0);self.assertEqual(result['energy_import_wh'],0);self.assertTrue(result['record_hash_valid']);self.assertTrue(result['source_binding_valid']);self.assertFalse(result['physical_sample_time_verified']);self.assertNotIn('test-device',json.dumps(result))
 def test_invalid_freshness_quality_or_hash_does_not_fall_back(self):
  good=row();bad_cases=[row(age=-1),row(age=61),row(online=False),row(quality='reported_error'),dict(good,metrics={'total_active_power_w':55}),signed(dict(good,online='false'))]
  for bad in bad_cases:
   with self.subTest(bad=bad.get('quality')):
    self.write(row(age=10),bad);result=self.view();self.assertIsNone(result['power_w']);self.assertIsNone(result['energy_import_wh']);self.assertFalse(result['fresh'])
 def test_wrong_role_or_component_and_wrong_metric(self):
  wrong=PowerSourceDescriptor('synthetic',PowerDomain.HOUSE_MAIN,'shelly_em','another-device','em:0',True)
  for bad in (row(source=wrong),row(metrics={'active_power_w':12}),row(metrics={'total_active_power_w':None,'active_power_w':12})):
   self.write(bad);result=self.view();self.assertIsNone(result['power_w']);self.assertFalse(result['fresh'])
 def test_complete_row_not_unconfirmed_tail_or_malformed(self):
  for suffix in ('{incomplete','this-is-bad\n'):
   self.write(row());self.path.write_text(self.path.read_text()+suffix);r=self.view();self.assertFalse(r['available']);self.assertIsNone(r['power_w'])
  self.path.unlink();other=self.path.with_name('other');other.write_text(json.dumps(row())+'\n');self.path.symlink_to(other);self.assertFalse(self.view()['available'])
 def test_only_calibrates_valid_raw_and_retains_zero(self):
  calls=[]
  def correct(raw,stamp):calls.append(stamp);return {**raw,'total_active_power_w':0,'calibration_valid':True}
  self.write(row(quality='reported_error'));self.view(corrector=correct);self.assertEqual(calls,[])
  self.write(row(metrics={'total_active_power_w':10}));self.assertEqual(self.view(corrector=correct)['power_w'],0);self.assertEqual(len(calls),1)
  self.assertIsNone(self.view(corrector=lambda raw,t:{**raw,'calibration_valid':False})['power_w'])
 def test_date_binding_and_missing_current_previous_day_is_not_fresh(self):
  previous=self.path.with_name('2026-12-31.jsonl');previous.write_text(json.dumps(row(age=13*3600))+'\n')
  r=meter.read_meter_view([self.path,previous],role='house',source=SRC,now=NOW,corrector=lambda raw,t:raw)
  self.assertTrue(r['available']);self.assertFalse(r['fresh']);self.assertIsNone(r['power_w'])
  self.write(row(age=13*3600));self.assertFalse(self.view()['available'])
 def test_no_unreviewed_house_calibration_or_unsafe_paths(self):
  self.write(row());r=meter.read_meter_view([self.path],role='house',source=SRC,now=NOW)
  self.assertFalse(r['fresh']);self.assertEqual(r['reason'],'calibration_required')
  with self.assertRaises(ValueError):meter.read_meter_view([self.path,self.path],role='house',source=SRC,now=NOW)
  wrong=self.path.with_name('2027-01-02.jsonl')
  with self.assertRaises(ValueError):meter.read_meter_view([wrong],role='house',source=SRC,now=NOW)
 def test_reject_duplicate_json_keys_and_newest_invalid_record(self):
  good=row();self.write(good)
  text=self.path.read_text().rstrip('\n');self.path.write_text(text[:-1]+',"online":true}\n')
  self.assertFalse(self.view()['available'])
  prior=self.path.with_name('2026-12-31.jsonl');prior.write_text(json.dumps(row(age=13*3600))+'\n')
  result=meter.read_meter_view([self.path,prior],role='house',source=SRC,now=NOW,corrector=lambda m,t:m)
  self.assertFalse(result['available']);self.assertIsNone(result['power_w'])

 def test_em_counters_have_independent_capture_gate(self):
  for timestamp in (None,'not-a-time',(NOW+timedelta(seconds=1)).isoformat(),(NOW-timedelta(seconds=6)).isoformat()):
   with self.subTest(timestamp=timestamp):
    self.write(row(extra={} if timestamp is None else {'energy_observed_at_utc':timestamp}))
    result=self.view();self.assertTrue(result['fresh']);self.assertEqual(result['power_w'],0);self.assertIsNone(result['energy_import_wh']);self.assertIsNone(result['energy_export_wh'])
  self.write(row(extra={'energy_observed_at_utc':NOW.isoformat()}))
  self.assertEqual(self.view()['energy_import_wh'],0)
 def test_switch_counters_share_status_capture(self):
  source=PowerSourceDescriptor('synthetic',PowerDomain.JOLAB_POWER,'shelly_switch','test-device','switch:0',True)
  self.write(row(source=source,metrics={'active_power_w':0,'energy_import_wh':0},extra={}))
  result=meter.read_meter_view([self.path],role='lab',source=source,now=NOW)
  self.assertTrue(result['fresh']);self.assertEqual(result['energy_import_wh'],0)
