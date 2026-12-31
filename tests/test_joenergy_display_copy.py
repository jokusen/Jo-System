# SPDX-License-Identifier: EUPL-1.2
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from JoEnergy.grid_calendar import (parse_calibration, read_meter_observations)
from JoEnergy.snapshots.export_copy import build_copy, main
from JoPower.telemetry_record import PowerTelemetryRecord, PowerSourceDescriptor

START=datetime(2024,1,1,12,tzinfo=timezone.utc)
def at(s):return START+timedelta(seconds=s)
def cal(reverse=False):
    return parse_calibration({"schema":"joenergy.calibration/v1","default_house_l2_reverse":reverse,"events":[]})
def row(t,role="house",*,power=100,online=True,quality="raw",imp=1000,exp=20,config=""):
    domain={"house":"HOUSE_MAIN","ev":"EV_CHARGING","lab":"JOLAB_POWER"}[role]
    metrics={"total_active_power_w":power,"energy_import_wh":imp,"energy_export_wh":exp,
             "phases":{"a":{"active_power_w":power},"b":{"active_power_w":0},"c":{"active_power_w":0}}}
    return PowerTelemetryRecord(PowerSourceDescriptor(role,domain,"shelly_em","private-synthetic-"+role,"em:0"),
        at(t).isoformat(),t+86400,metrics,online,quality,config_fingerprint=config).to_dict()
def pv(t,w,online=True):
    return {"schema":"joenergy.pv-ac/v1","observed_at_utc":at(t).isoformat(),"source_id":"private-pv",
            "online":online,"ac_power_w":w}
def write(path,rows):
    path.write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf-8")
class DisplayCopyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
    def read(self,role,rows):
        path=self.root/(role+".jsonl");write(path,rows)
        return read_meter_observations([path],cal() if role=="house" else None,role=role,source_id=role)
    def test_latest_future_offline_and_measured_zero(self):
        house=self.read("house",[row(0),row(30,online=False),row(120,power=900)])
        ev=self.read("ev",[row(0,"ev",power=0),row(30,"ev",power=0)])
        data=build_copy({"house":house,"ev":ev},at(60),pv_rows=[pv(0,200),pv(30,300),pv(120,500)])
        self.assertEqual(data["schema"],"joenergy.display-copy/v1")
        self.assertFalse(data["status"]["readings"]["house"]["online"])
        self.assertIsNone(data["status"]["readings"]["house"]["power_w"])
        self.assertEqual(data["status"]["readings"]["ev"]["power_w"],0)
        self.assertEqual(data["status"]["solar"]["ac_power_w"],300)
        self.assertNotIn("private-synthetic",json.dumps(data));self.assertNotIn("private-pv",json.dumps(data))
        self.assertIsNone(data["status"]["tariff_eur_per_kwh"])
    def test_known_meter_backend_controls_display_power_not_other_alias(self):
        for role,backend,key,wrong in (("ev","shelly_switch","active_power_w","total_active_power_w"),
                                      ("lab","shelly_em","total_active_power_w","active_power_w")):
            with self.subTest(role=role,backend=backend):
                domain={"ev":"EV_CHARGING","lab":"JOLAB_POWER"}[role]
                desc=PowerSourceDescriptor(role,domain,backend,"synthetic-meter",
                    "switch:0" if backend=="shelly_switch" else "em:0")
                def source(t,raw):
                    return PowerTelemetryRecord(desc,at(t).isoformat(),t,raw,True,"raw").to_dict()
                records=self.read(role,[source(0,{key:0,wrong:999}),source(30,{wrong:888})])
                self.assertEqual([x.watts for x in records[0]],[0,None])
                shown=build_copy({role:records},at(0))["status"]["readings"][role]
                self.assertEqual(shown["power_w"],0)
                shown=build_copy({role:records},at(30))["status"]["readings"][role]
                self.assertIsNone(shown["power_w"])

    def test_house_summary_and_separate_counter_deltas(self):
        house=self.read("house",[row(0,power=3600),row(60,power=3600)])
        ev=self.read("ev",[row(0,"ev",imp=1000),row(60,"ev",imp=1100)])
        data=build_copy({"house":house,"ev":ev},at(60),tariff=.4)
        self.assertEqual(data["history"]["today"]["house"]["import_kwh"],.06)
        self.assertEqual(data["history"]["today"]["ev"]["import_kwh"],.1)
        self.assertIsNone(data["history"]["today"]["lab"]["import_kwh"])
        self.assertFalse(data["history"]["today"]["house"]["billing_grade"])
        self.assertEqual(data["status"]["tariff_eur_per_kwh"],.4)
    def test_import_export_counter_validity_is_independent(self):
        for role,rows,expected in (
            ("ev",[row(0,"ev",imp=1000,exp=None),row(60,"ev",imp=1100,exp=None)],(.1,None)),
            ("lab",[row(0,"lab",imp=None,exp=20),row(60,"lab",imp=None,exp=40)],(None,.02)),
            ("ev",[row(0,"ev",imp=1000,exp=30),row(30,"ev",imp=1,exp=40),row(60,"ev",imp=1100,exp=50)],(None,.02))
        ):
            meters=self.read(role,rows)
            total=build_copy({role:meters},at(60))["history"]["today"][role]
            self.assertEqual((total["import_kwh"],total["export_kwh"]),expected)
    def test_no_counter_reset_hidden_by_endpoints_or_same_config(self):
        for rows in ([row(0,"ev",imp=1000),row(30,"ev",imp=1),row(60,"ev",imp=1100)],
                     [row(0,"ev",config="old"),row(60,"ev",config="new",imp=1100)],
                     [row(0,"ev"),row(30,"ev",online=False),row(60,"ev",imp=1100)]):
            ev=self.read("ev",rows)
            self.assertIsNone(build_copy({"ev":ev},at(60))["history"]["today"]["ev"]["import_kwh"])
    def test_history_means_gaps_and_calibration_boundaries(self):
        rows=[row(t,power=100) for t in range(0,301,60)]+[row(600,power=300),row(660,power=300)]
        house=self.read("house",rows)
        data=build_copy({"house":house},at(660))
        bytime={r["time"]:r for r in data["history"]["history"]}
        self.assertEqual(bytime[at(0).isoformat()]["house_w"],100)
        self.assertIsNone(bytime[at(300).isoformat()]["house_w"])
        self.assertIsNone(bytime[at(600).isoformat()]["house_w"])
        self.assertLessEqual(len(bytime),289)
    def test_wrong_role_rejected_and_unusable_raw_not_fresh_value(self):
        p=self.root/"wrong.jsonl";write(p,[row(0,"ev")])
        with self.assertRaises(ValueError):read_meter_observations([p],cal(),role="house",source_id="ev")
        house=self.read("house",[row(0,quality="derived"),row(30,power=None)])
        d=build_copy({"house":house},at(30))
        self.assertIsNone(d["status"]["readings"]["house"]["power_w"])
        self.assertIn("invalid_power",[x["code"] for x in d["status"]["quality"]["issues"]])
    def test_slow_pv_is_historical_and_mixed_gap_not_integrated(self):
        slow=[dict(pv(0,100),sample_period_seconds=900),dict(pv(900,100),sample_period_seconds=900)]
        data=build_copy({},at(900),pv_rows=slow)
        self.assertAlmostEqual(data["solar"]["generation_kwh"],.025)
        self.assertFalse(data["status"]["solar"]["fresh"])
        self.assertIsNone(data["status"]["solar"]["ac_power_w"])
        self.assertEqual(data["status"]["solar"]["last_sample_ac_power_w"],100)
        mixed=[pv(0,100),slow[1]]
        self.assertIsNone(build_copy({},at(900),pv_rows=mixed)["solar"]["generation_kwh"])
        invalid=[dict(pv(0,100),sample_period_seconds=True),pv(30,100)]
        with self.assertRaises(ValueError):build_copy({},at(30),pv_rows=invalid)
    def test_pv_no_grid_inference_and_unconfirmed_heating(self):
        d=build_copy({"house":self.read("house",[row(0,power=-500)])},at(0))
        self.assertIsNone(d["status"]["solar"]["ac_power_w"])
        self.assertIsNone(d["heating"]["meter"]["active_power_w"])
        h={"as_of":at(0).isoformat(),"source":"historical_receive_only_capture","meter":{"active_power_w":{
          "value":500,"fresh":True,"confirmed":False,"observed_at":at(0).isoformat(),"units":"W"}}}
        d=build_copy({},at(0),heating_report=h)
        self.assertFalse(d["heating"]["meter"]["active_power_w"]["confirmed"])
        h["as_of"]=at(60).isoformat()
        with self.assertRaises(ValueError):build_copy({},at(0),heating_report=h)
    def test_cli_writes_new_private_export_and_never_uses_wrong_pv_identity(self):
        house=self.root/"house.jsonl";write(house,[row(0),row(30)])
        pvfile=self.root/"pv.jsonl";write(pvfile,[pv(0,0),pv(30,0)])
        calpath=self.root/"cal.json";calpath.write_text(json.dumps({"schema":"joenergy.calibration/v1","default_house_l2_reverse":False,"events":[]}))
        out=self.root/"display.json"
        args=["--house",str(house),"--house-id","house","--calibration",str(calpath),"--as-of",at(30).isoformat(),
              "--pv",str(pvfile),"--pv-source-id","private-pv","--output",str(out)]
        self.assertEqual(main(args),0)
        raw=out.read_bytes();self.assertEqual(json.loads(raw)["status"]["solar"]["ac_power_w"],0)
        self.assertEqual(main(args),2);self.assertEqual(out.read_bytes(),raw)
        out.unlink()
        args[args.index("private-pv")]="wrong"
        self.assertEqual(main(args),2);self.assertFalse(out.exists())

if __name__=="__main__":unittest.main()
