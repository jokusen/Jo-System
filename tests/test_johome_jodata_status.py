# SPDX-License-Identifier: EUPL-1.2
import os,json,tempfile,unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta
from JoHome import jodata_status as j
@unittest.skipUnless(os.name=="posix","local JoData source is Linux only")
class DataTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name);self.now=datetime.now(timezone.utc)
 def write(self,n,d):
  p=self.p/n;p.write_text(json.dumps(d));p.chmod(0o600);return p
 def queue(self,rows,age=0):
  return self.write("dauerbetrieb.json",{"updated":(self.now-timedelta(seconds=age)).isoformat(),"jobs":rows})
 def test_missing_is_unknown(self):
  d=j.overview(self.p,self.now);self.assertIsNone(d["jobs"]);self.assertEqual(d["queue_source"]["state"],"unavailable")
 def test_stale_not_fresh(self):
  self.queue([],1000);self.assertEqual(j.overview(self.p,self.now)["queue_source"]["state"],"stale")
 def test_future_and_unprotected(self):
  p=self.queue([],-1);self.assertEqual(j.overview(self.p,self.now)["queue_source"]["state"],"unavailable")
  self.queue([]);p.chmod(0o644);self.assertIsNone(j.overview(self.p,self.now)["jobs"])
 def test_aggregate_no_private_details(self):
  self.queue([{"name":"medien-foto-pruefung","state":"CONTINUE","progress":{"total":12,"cursor":3,"verified":2,"results":[{"path":"private-name"}]}},{"name":"projekt-cloud/example","state":"DONE","progress":{"external_verified":True,"restore_verified":True,"coverage":"PARTIAL","secret":"private-name"}},{"name":"projekt-kontrollarchiv","state":"WAIT_RESOURCES","progress":{}},{"name":"nvme-reserve","state":"DONE","progress":{"available_bytes":123,"normal_gib":30}},{"name":"dubletten-ausfuehrung","state":"WAIT_PROOF","progress":{"removed":10,"allocated_removed_bytes":100,"blocked":{"INTERRUPTED_RECEIPT":2}}}])
  self.write("zentrale_live.json",{"created_utc":self.now.isoformat(),"inventory":{"files":10,"all_known_scopes_complete":False,"not_a_whole_machine_scan":True}})
  d=j.overview(self.p,self.now)
  self.assertEqual(d["photos"]["verified"],2);self.assertEqual(d["backup"],{"cloud_total":1,"cloud_verified":1,"cloud_partial":1,"archive_waiting":1})
  self.assertEqual(d["cleanup"]["interrupted"],2);self.assertFalse(d["catalog"]["complete"]);self.assertNotIn("private-name",json.dumps(d))
 def test_duplicate_jobs_rejected(self):
  row={"name":"a","state":"DONE"};self.queue([row,row]);self.assertIsNone(j.overview(self.p,self.now)["jobs"])
 def test_link_rejected(self):
  p=self.queue([]);p.rename(self.p/"other");p.symlink_to(self.p/"other");self.assertIsNone(j.overview(self.p,self.now)["jobs"])
 def test_planned_counts_are_not_completed_proof(self):
  self.queue([{"name":"medien-foto-pruefung","state":"READY","attempts":0,"progress":{}},{"name":"medien-audio-pruefung","state":"READY","attempts":0,"progress":{}}])
  self.write("media-review-input.local.json",{"schema":"jodata-media-review-v1","photos":[{"source":"private"}]*3,"audio":[["secret"]],"photo_seed":[]})
  d=j.overview(self.p,self.now)
  self.assertEqual((d["photos"]["total"],d["photos"]["verified"],d["photos"]["planned_only"]),(3,0,True))
  self.assertEqual(d["audio"]["total"],1);self.assertNotIn("secret",json.dumps(d))
 def test_old_storage_is_not_current(self):
  self.queue([{"name":"nvme-reserve","state":"DONE","last_finished":int(self.now.timestamp())-1000,"progress":{"available_bytes":123}}])
  self.assertFalse(j.overview(self.p,self.now)["storage"]["fresh"])
 def test_overdue_and_budget_wait_are_aggregated(self):
  self.queue([{"name":"a","state":"WAIT_RESOURCES","due":int(self.now.timestamp())-2,"progress":{"reason":"20-GiB-Zwischenspeicherbudget erreicht; keine automatische Loeschung"}},{"name":"b","state":"DONE","due":int(self.now.timestamp())+20}])
  jobs=j.overview(self.p,self.now)["jobs"];self.assertEqual(jobs["overdue"],1);self.assertEqual(jobs["cache_budget_waiting"],1)
 def test_planning_review_distinguishes_report_from_live(self):
  stamp=self.now.isoformat()
  self.write("jodata-planning.local.json",{"schema":"jodata-planning-review-v1","updated":stamp,
      "capacity":{"as_of":stamp,"allocated_bytes":200,"admission_ceiling_bytes":180,"old_export_bytes":50,"old_export_count":2,"private":"not exported"},
      "v7":{"as_of":stamp,"status":"PREPARED_NOT_AUTHORIZED","activation_authorized":False,"software_tests":8,"lifecycle_tests":24,"rollback_fixtures":9,"independent_restore_pending":True,"actual_boot_test":False}})
  d=j.overview(self.p,self.now)
  self.assertIsNone(d["jobs"])
  self.assertEqual(d["planning"]["capacity"]["allocated_bytes"],200)
  self.assertEqual(d["planning"]["v7"]["status"],"PREPARED_NOT_AUTHORIZED")
  self.assertFalse(d["planning"]["v7"]["actual_boot_test"])
  self.assertNotIn("not exported",json.dumps(d))
 def test_planning_rejects_future_source_and_false_activation_claim(self):
  stamp=self.now.isoformat();future=(self.now+timedelta(seconds=30)).isoformat()
  self.write("jodata-planning.local.json",{"schema":"jodata-planning-review-v1","updated":stamp,
      "capacity":{"as_of":future,"allocated_bytes":200,"admission_ceiling_bytes":180,"old_export_bytes":50,"old_export_count":2},
      "v7":{"as_of":stamp,"status":"PREPARED_NOT_AUTHORIZED","activation_authorized":True,"software_tests":8,"lifecycle_tests":24,"rollback_fixtures":9}})
  self.assertIsNone(j.overview(self.p,self.now)["planning"]["capacity"]);self.assertIsNone(j.overview(self.p,self.now)["planning"]["v7"])

 def test_stale_queue_cannot_make_storage_fresh(self):
  self.queue([{"name":"nvme-reserve","state":"DONE","last_finished":int(self.now.timestamp())-10,"progress":{"available_bytes":123}}],1000)
  r=j.overview(self.p,self.now);self.assertEqual(r["queue_source"]["state"],"stale");self.assertFalse(r["storage"]["fresh"])
 def test_duplicate_json_keys_and_hardlinks_rejected(self):
  p=self.queue([]);p.write_text('{"updated":'+json.dumps(self.now.isoformat())+',"jobs":[],"jobs":[]}')
  self.assertIsNone(j.overview(self.p,self.now)["jobs"])
  self.queue([]);os.link(p,self.p/"alias");self.assertIsNone(j.overview(self.p,self.now)["jobs"])
 def test_nonallowlisted_report_path_refused_without_open(self):
  self.write("secret.json",{"secret":"private"})
  self.assertEqual(j.read_report(self.p,"secret.json",1024,self.now,900,require_timestamp=False),(None,{"state":"unavailable"}))
 def test_date_in_future_or_naive_fails_closed(self):
  with self.assertRaises(ValueError):j.overview(self.p,self.now.replace(tzinfo=None))
  self.queue([{"name":"nvme-reserve","state":"DONE","last_finished":int(self.now.timestamp())+10,"progress":{"available_bytes":123}}]);self.assertFalse(j.overview(self.p,self.now)["storage"]["fresh"])
 def test_old_planning_source_kept_as_historical(self):
  old=(self.now-timedelta(hours=2)).isoformat();self.write("jodata-planning.local.json",{"schema":"jodata-planning-review-v1","updated":old,"capacity":{"as_of":old,"allocated_bytes":2,"admission_ceiling_bytes":1,"old_export_bytes":0,"old_export_count":0}})
  r=j.overview(self.p,self.now);self.assertEqual(r["planning"]["source"]["state"],"stale")
 def test_html_report_never_outputs_private_names_or_raw_unknown_html(self):
  self.queue([{"name":"<script>PRIVATE_PATH</script>","state":"DONE"}],1000)
  self.write("zentrale_live.json",{"created_utc":self.now.isoformat(),"inventory":{"files":7,"all_known_scopes_complete":False}})
  r=j.render_html(j.overview(self.p,self.now));self.assertIn("veraltet",r);self.assertIn("Nur lesend",r);self.assertNotIn("PRIVATE_PATH",r);self.assertNotIn("<script>",r)

 def test_planning_card_uses_subreport_date_not_fresh_wrapper(self):
  old=(self.now-timedelta(days=1)).isoformat();fresh=self.now.isoformat()
  self.write("jodata-planning.local.json",{"schema":"jodata-planning-review-v1","updated":fresh,"capacity":{"as_of":old,"allocated_bytes":2,"admission_ceiling_bytes":1,"old_export_bytes":0,"old_export_count":0}})
  r=j.render_html(j.overview(self.p,self.now));self.assertIn(datetime.fromisoformat(old).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),r);self.assertIn("Historischer Prüfbericht",r)
 def test_planning_subreport_after_wrapper_is_rejected(self):
  old=(self.now-timedelta(hours=1)).isoformat();new=(self.now-timedelta(minutes=1)).isoformat()
  self.write("jodata-planning.local.json",{"schema":"jodata-planning-review-v1","updated":old,"capacity":{"as_of":new,"allocated_bytes":2,"admission_ceiling_bytes":1,"old_export_bytes":0,"old_export_count":0}})
  self.assertIsNone(j.overview(self.p,self.now)["planning"]["capacity"])

 def test_daily_work_from_owner_snapshot_is_visible_not_cumulative(self):
  day=self.now.date().isoformat()
  self.queue([{"name":"a","state":"DONE","progress":{"confirmed":9999}}])
  p=self.p/"dauerbetrieb.json"; data=json.loads(p.read_text())
  data["daily_work"]={"day":day,"inventoried":11,"confirmed":25,"classified":0,"reclaimed_bytes":2*j.GIB,
                     "private":"secret-file","other":999999}
  self.write("dauerbetrieb.json",data)
  r=j.overview(self.p,self.now)
  self.assertEqual(r["daily_work"],{"day":day,"inventoried":11,"confirmed":25,"classified":0,"reclaimed_bytes":2*j.GIB})
  page=j.render_html(r)
  for value in (day,"11","25","2.00 GiB","Gebuchte Transport-/Exportbereinigung"):
   self.assertIn(value,page)
  self.assertNotIn("secret-file",json.dumps(r));self.assertNotIn("999999",page)
  self.assertNotIn("9999",page)

 def test_daily_work_unknown_and_bad_day_not_fabricated(self):
  self.queue([])
  self.assertIsNone(j.overview(self.p,self.now)["daily_work"])
  p=self.p/"dauerbetrieb.json"; data=json.loads(p.read_text())
  for day in ("2026-02-30","1900-01-01","2030-01-01",123):
   with self.subTest(day=day):
    data["daily_work"]={"day":day,"confirmed":5}
    self.write("dauerbetrieb.json",data)
    self.assertIsNone(j.overview(self.p,self.now)["daily_work"])
  # Owner's day is local; it can differ from the UTC snapshot date.
  data["daily_work"]={"day":(self.now+timedelta(days=1)).date().isoformat(),
                     "confirmed":True,"classified":-2,"reclaimed_bytes":2**64}
  self.write("dauerbetrieb.json",data)
  r=j.overview(self.p,self.now)["daily_work"]
  self.assertIsNotNone(r)
  for key in ("confirmed","classified","inventoried","reclaimed_bytes"):
   self.assertIsNone(r[key])

 def test_resource_wait_categories_disjoint_and_private(self):
  cap="20-GiB-Zwischenspeicherbudget erreicht; keine automatische Loeschung"
  self.queue([{"name":str(i),"state":state,"progress":progress} for i,(state,progress) in enumerate([
   ("WAIT_RESOURCES",{"reason":cap}),
   ("WAIT_RESOURCES",{"reason":"IO_PRESSURE"}),
   ("WAIT_RESOURCES",{"reason":"IO_PRESSURE_UNKNOWN"}),
   ("WAIT_RESOURCES",{"reason":"private-file"}),
   ("WAIT_RESOURCES",{"reason":cap,"resource_wait":"private-file"}),
   ("WAIT_RESOURCES",{}),
   ("DONE",{"reason":"IO_PRESSURE"})])])
  r=j.overview(self.p,self.now);counts=r["jobs"]
  self.assertEqual((counts["cache_budget_waiting"],counts["io_waiting"],counts["io_unknown_waiting"],counts["other_resource_waiting"]),(1,1,1,3))
  self.assertEqual(sum(counts[k] for k in ("cache_budget_waiting","io_waiting","io_unknown_waiting","other_resource_waiting")),counts["states"]["WAIT_RESOURCES"])
  page=j.render_html(r)
  self.assertIn("1 wegen I/O-Druck",page)
  self.assertIn("1 I/O-Zustand unbekannt",page)
  self.assertNotIn("private-file",json.dumps(r))

 def test_historical_daily_work_keeps_owner_day_and_report_age(self):
  stamp=self.now-timedelta(days=2)
  self.write("dauerbetrieb.json",{"updated":stamp.isoformat(),"jobs":[],
      "daily_work":{"day":stamp.date().isoformat(),"confirmed":8}})
  r=j.overview(self.p,self.now)
  self.assertEqual(r["queue_source"]["state"],"stale")
  self.assertEqual(r["daily_work"]["day"],stamp.date().isoformat())
  self.assertEqual(r["daily_work"]["confirmed"],8)
  page=j.render_html(r)
  self.assertIn("historische Werte",page)
  self.assertIn(stamp.date().isoformat(),page)
