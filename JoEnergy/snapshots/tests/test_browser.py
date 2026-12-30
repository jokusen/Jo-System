# SPDX-License-Identifier: EUPL-1.2
"""Real browser acceptance of the original views using only synthetic local copies."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from playwright.sync_api import expect, sync_playwright

BASE = Path(__file__).resolve().parents[1]


class SnapshotBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        chrome = os.environ.get("JO_SNAPSHOT_CHROME") or shutil.which("google-chrome")
        cls.browser = cls.pw.chromium.launch(executable_path=chrome, headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 900})
        self.addCleanup(self.page.close)
        self.errors = []
        self.network = []
        self.page.on("pageerror", lambda err: self.errors.append(str(err)))
        self.page.on("request", lambda req: self.network.append(req.url) if not req.url.startswith("file:") else None)
        self.page.route("http://**/*", lambda route: route.abort())
        self.page.route("https://**/*", lambda route: route.abort())

    def open(self, name):
        self.page.goto((BASE / name / "index.html").as_uri())
        self.assertFalse(self.page.locator("#dashboard").is_visible())

    def select(self, name, data):
        file = Path(self.temp.name) / "copy.json"
        file.write_text(json.dumps(data), encoding="utf-8")
        self.page.locator("#key").set_input_files(file)
        self.page.locator("button[type=submit]" if name == "display" else "#login-button").click()
        return file

    def fixture(self, name):
        return json.loads((BASE / "examples" / name).read_text())

    def shown(self):
        self.page.locator("#dashboard").wait_for(state="visible")
        self.assertEqual(self.errors, [])
        self.assertEqual(self.network, [])

    def text(self, key):
        return self.page.locator("#" + key).inner_text()

    def test_energy_copy_uses_existing_rendering_and_explicit_tariff(self):
        self.open("display")
        file = self.select("display", self.fixture("energy-copy.json"))
        raw = file.read_bytes()
        self.shown()
        self.assertIn("250 W", self.text("grid-power"))
        self.assertEqual(self.text("grid-state"), "Netzeinspeisung")
        self.assertIn("450 W", self.text("solar-power"))
        self.assertIn("0 W", self.text("ev-power"))
        self.assertEqual(self.text("home-power"), "—")
        self.assertIn("1,00 €", self.text("cost-today"))
        self.assertIn("600 W", self.text("heating-power"))
        self.assertIn("kein Live-Zugriff", self.text("connection"))
        self.assertIn("2026-01-01", self.text("last-update"))
        self.assertEqual(file.read_bytes(), raw)
        self.assertGreater(self.page.locator("#chart").evaluate("c => c.width"), 0)

    def test_exported_local_archives_render_without_remote_access(self):
        from datetime import datetime, timedelta, timezone
        from JoEnergy.grid_calendar import MeterObservation
        from JoEnergy.snapshots.export_copy import build_copy
        now=datetime(2026,1,1,10,tzinfo=timezone.utc)
        rows=[MeterObservation(now-timedelta(seconds=60),-250,True,True,(-250,0,0),0,1),
              MeterObservation(now,-250,True,True,(-250,0,0),0,2)]
        pv=[{"schema":"joenergy.pv-ac/v1","observed_at_utc":(now-timedelta(seconds=900)).isoformat(),
             "online":True,"ac_power_w":450,"sample_period_seconds":900},
            {"schema":"joenergy.pv-ac/v1","observed_at_utc":now.isoformat(),
             "online":True,"ac_power_w":450,"sample_period_seconds":900}]
        data=build_copy({"house":(rows,())},now,pv_rows=pv,tariff=.4)
        self.open("display")
        file=self.select("display",data)
        original=file.read_bytes()
        self.shown()
        self.assertIn("250 W",self.text("grid-power"))
        self.assertEqual(self.text("solar-power"),"—")
        self.assertIn("450 W",self.text("pv-note"))
        self.assertIn("0,11",self.text("pv-today"))
        self.assertEqual(self.text("heating-power"),"—")
        self.assertEqual(file.read_bytes(),original)

    def test_unknown_energy_and_bad_replacement_clear_old_values(self):
        self.open("display")
        data = self.fixture("energy-copy.json")
        data["status"]["readings"]["house"]["fresh"] = False
        data["status"].pop("tariff_eur_per_kwh")
        data["status"]["solar"]["ac_power_w"] = None
        self.select("display", data)
        self.shown()
        self.assertEqual(self.text("grid-power"), "—")
        self.assertEqual(self.text("solar-power"), "—")
        self.assertEqual(self.text("cost-today"), "—")
        self.select("display", {"schema":"invalid"})
        expect(self.page.locator("#login-error")).not_to_have_text("")
        self.assertFalse(self.page.locator("#dashboard").is_visible())
        self.assertTrue(self.text("login-error"))
        self.assertEqual(self.network, [])

    def test_monitor_uses_snapshot_time_and_no_live_label(self):
        self.open("monitor")
        self.select("monitor", self.fixture("monitor-copy.json"))
        self.shown()
        self.assertIn("30", self.text("cpu"))
        self.assertEqual(self.text("gpu-temp"), "—")
        self.assertEqual(self.text("critical-count"), "1")
        self.assertIn("2026-01-01", self.text("age"))
        self.assertIn("kein Live-Zugriff", self.text("connect-state"))
        self.assertIn("Example SSD", self.text("drives"))
        self.assertIn("Lief zum Stand", self.text("services"))
        self.page.locator('button[data-hours="1"]').click()
        self.assertEqual(self.errors, [])
        self.assertEqual(self.network, [])

    def test_monitor_missing_health_does_not_claim_healthy(self):
        self.open("monitor")
        data = {"schema": "jostage.monitor-copy/v1", "as_of": "2026-01-01T10:00:00Z",
                "health": {"available": True}}
        self.select("monitor", data)
        self.shown()
        self.assertEqual(self.text("overall"), "Unvollständige Zustandskopie")
        self.assertEqual(self.text("cpu"), "—")
        data["health"]["points"] = [{"ts":1767261600},{"ts":1767261500}]
        self.select("monitor", data)
        expect(self.page.locator("#login-error")).not_to_have_text("")
        self.assertFalse(self.page.locator("#dashboard").is_visible())

    def test_storage_and_smart_unknown_never_green(self):
        self.open("monitor")
        data=self.fixture("monitor-copy.json")
        data["health"]["alerts"]=[]
        data["health"]["storage"]=[{"name":"Example volume","used_pct":None,"free_bytes":None}]
        self.select("monitor",data)
        expect(self.page.locator("#overall")).to_have_text("Unvollständige Zustandskopie")
        data["health"]["storage"]=[{"name":"Example volume","used_pct":99,"free_bytes":100}]
        self.select("monitor",data)
        expect(self.page.locator("#overall")).to_have_text("Hinweise erkannt")
        data["health"]["storage"][0]["used_pct"]=45
        del data["health"]["drives"][0]["failing"]
        self.select("monitor",data)
        expect(self.page.locator("#drives .item-value")).to_have_text("SMART unbekannt")
        expect(self.page.locator("#drives .item-value")).to_have_class("item-value warn")
        self.assertEqual(self.network, [])

    def test_pc_copy_from_original_view_and_update_evidence(self):
        self.open("pc")
        file=self.select("pc",self.fixture("pc-copy.json"));raw=file.read_bytes()
        self.shown()
        self.assertEqual(self.text("pc-cpu"),"0 %")
        self.assertIn("kein Live-Zugriff",self.text("pc-live"))
        self.assertIn("Example System SSD",self.text("pc-volumes"))
        self.assertIn("Aktiv gemeldet",self.text("pc-updates"))
        self.assertIn("Ausgeschaltet gemeldet",self.text("pc-updates"))
        self.assertIn("ohne Zeitbindung",self.text("pc-update-source"))
        self.assertEqual(file.read_bytes(),raw)
        self.assertEqual(self.network,[])

    def test_pc_unknown_copy_and_bad_replacement(self):
        self.page.set_viewport_size({"width":390,"height":844})
        self.open("pc")
        self.select("pc",{"schema":"joenergy.pc-copy/v1","as_of":"2026-01-01T10:00:00Z","pc":{"updates":{},"volumes":[{"name":"Example volume","mounted":None}]}})
        self.shown()
        self.assertEqual(self.text("pc-cpu"),"—")
        self.assertIn("Unbekannt",self.text("pc-volumes"))
        self.assertNotIn("Nicht eingebunden",self.text("pc-volumes"))
        self.assertIn("Unbekannt",self.text("pc-updates"))
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),391)
        self.select("pc",{"schema":"joenergy.pc-copy/v1","as_of":"2026-01-01T10:00:00Z","pc":{"services":[None]}})
        expect(self.page.locator("#login-error")).not_to_have_text("")
        self.assertFalse(self.page.locator("#dashboard").is_visible())
        self.assertEqual(self.errors,[]);self.assertEqual(self.network,[])

    def test_monitor_export_from_standalone_history_with_cached_smart(self):
        import sqlite3
        from JoHealth.history import report
        now=1767261600;db=Path(self.temp.name)/"health.sqlite3"
        raw={"ts":now-60,"cpu_pct":33,"mem_pct":25,"storage":{"Example FS":{"used_pct":40,"free":1000}},
             "services":{"example.service":"active"},"smart":{
             "fresh-drive":{"model":"Example Fresh SSD","serial":"synthetic-private-serial","smart":{"SmartNumBadSectors":0,"SmartFailing":False,"SmartUpdated":now-100}},
             "old-drive":{"model":"Example Old SSD","serial":"synthetic-private-serial","smart":{"SmartNumBadSectors":0,"SmartFailing":False,"SmartUpdated":now-5000}}}}
        with sqlite3.connect(db) as c:
            c.execute("CREATE TABLE samples(ts INTEGER PRIMARY KEY,payload TEXT)")
            c.execute("CREATE TABLE alerts(ts INTEGER,level TEXT,code TEXT,detail TEXT)")
            c.execute("INSERT INTO samples VALUES (?,?)",(raw["ts"],json.dumps(raw)))
            c.execute("INSERT INTO alerts VALUES (?,?,?,?)",(now-20,"WARNING","example_alert","synthetic-private-detail"))
        old=db.read_bytes();data=report(1,db_path=db,now=now,monitor=True)
        self.open("monitor");self.select("monitor",data);self.shown()
        self.assertIn("33",self.text("cpu"));self.assertEqual(self.text("critical-count"),"1")
        self.assertIn("Example Fresh SSD",self.text("drives"));self.assertIn("Kein Problem gemeldet",self.text("drives"))
        self.assertIn("Example Old SSD",self.text("drives"));self.assertIn("SMART unbekannt",self.text("drives"))
        self.assertIn("SMART-Cache veraltet",self.text("drives"))
        self.assertIn("example_alert",self.text("alerts"));self.assertNotIn("synthetic-private-detail",self.text("alerts"))
        self.assertEqual(self.text("overall"),"Unvollständige Zustandskopie")
        self.assertEqual(db.read_bytes(),old);self.assertEqual(self.network,[])

    def test_heating_copy_preserves_unconfirmed_metrics_and_filter(self):
        self.page.set_viewport_size({"width":390,"height":844})
        self.open("heating");data=self.fixture("heating-copy.json")
        file=self.select("heating",data);raw=file.read_bytes();self.shown()
        self.assertEqual(self.text("heat-flow"),"35 °C")
        self.assertEqual(self.text("heat-outside"),"—")
        self.assertIn("response_timeout",self.text("heat-outside-age"))
        self.assertEqual(self.text("heating-cop-value"),"2,32")
        self.assertEqual(self.text("heating-cop-status"),"Unbestätigte Schätzung")
        self.assertIn("kein Live-Zugriff",self.text("heating-live"))
        self.assertEqual(self.page.locator("#heating-query-rows tr").count(),4)
        self.page.locator("#heating-filter").select_option("meter")
        self.assertEqual(self.page.locator("#heating-register-rows tr").count(),2)
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),391)
        self.assertEqual(file.read_bytes(),raw);self.assertEqual(self.network,[])
        data["report"]["provenance_verified"]=True
        self.select("heating",data);expect(self.page.locator("#login-error")).not_to_have_text("")
        self.assertFalse(self.page.locator("#dashboard").is_visible());self.assertEqual(self.errors,[])

    def test_vehicle_copy_historical_month_gap_and_no_mutation(self):
        self.page.set_viewport_size({"width":390,"height":844})
        self.open("vehicles")
        data=self.fixture("vehicle-copy.json");file=self.select("vehicles",data);raw=file.read_bytes();self.shown()
        self.assertEqual(self.text("vehicle-ev-price"),"1,25 €/100 km")
        self.assertEqual(self.text("vehicle-clio-price"),"11,25 €/100 km")
        self.assertIn("1 mit Lücken",self.text("vehicle-ev-coverage"))
        self.assertIn("Februar 2026",self.text("vehicle-odo-reminder-title"))
        self.assertIn("10,00 €",self.text("vehicle-difference"))
        self.assertIn("kein Live-Zugriff",self.text("vehicle-message"))
        self.assertEqual(self.page.locator("#ev-odo-list button").count(),0)
        self.assertEqual(self.page.locator("#clio-fuel-list button").count(),0)
        self.assertEqual(self.page.locator("form").count(),0)
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),391)
        self.assertEqual(file.read_bytes(),raw);self.assertEqual(self.network,[])
        data["report"]["ev"]["odometer_reminder"]["status"]="complete";data["report"]["ev"]["odometer_reminder"]["due"]=False
        self.select("vehicles",data);expect(self.page.locator("#login-error")).not_to_have_text("")
        self.assertFalse(self.page.locator("#dashboard").is_visible());self.assertEqual(self.errors,[])

    def test_analytics_copy_month_week_load_and_unknown_values(self):
        from datetime import datetime, timezone
        from JoEnergy.snapshots.analytics_copy import build_copy
        self.page.set_viewport_size({"width":390,"height":844})
        self.open("analytics")
        data=self.fixture("analytics-copy.json");file=self.select("analytics",data);raw=file.read_bytes();self.shown()
        self.assertEqual(self.text("month-title"),"Monatsübersicht 2026-02")
        self.assertEqual(self.text("month-import"),"0,427 kWh")
        self.assertEqual(self.text("month-export"),"0,00 kWh")
        self.assertEqual(self.text("month-cost"),"≈ 0,11 €")
        self.assertEqual(self.page.locator(".week-day").count(),7)
        self.assertIn("Keine Messintervalle",self.page.locator(".week-day").first.inner_text())
        self.assertEqual(self.text("load-max"),"2.800 W")
        self.assertEqual(self.page.locator(".load-peak").count(),1)
        self.assertIn("kein Live-Zugriff",self.text("copy-time"))
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),391)
        self.assertEqual(file.read_bytes(),raw);self.assertEqual(self.network,[])
        data["week"]["days"][-1]["coverage_percent"]=0
        self.select("analytics",data);expect(self.page.locator("#login-error")).not_to_have_text("")
        self.assertFalse(self.page.locator("#dashboard").is_visible())
        missing=build_copy([],datetime(2026,3,29,10,tzinfo=timezone.utc),zone="Europe/Berlin")
        self.select("analytics",missing);self.shown()
        self.assertEqual(self.text("month-import"),"—")
        self.assertEqual(self.text("month-cost"),"—")
        self.assertEqual(self.text("load-min"),"—")
        self.assertIn("nicht als Nullverbrauch",self.text("month-note"))
        self.assertEqual(self.page.locator(".load-peak").count(),0)
        self.assertEqual(self.network,[]);self.assertEqual(self.errors,[])

    def test_monitor_hardware_details_bound_to_latest_snapshot(self):
        self.page.set_viewport_size({"width":390,"height":844})
        self.open("monitor")
        data=self.fixture("monitor-detail-copy.json");file=self.select("monitor",data);raw=file.read_bytes();self.shown()
        details=self.text("hardware-details")
        for value in ("3.200 MHz","C0: 0 %","0 W · 0 % Lüfter","RX 0 B/s","Fehler RX/TX 0/2","Schreiben 0 B/s","Unbekannt"):
            self.assertIn(value,details)
        self.assertNotIn("private-path",details)
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),391)
        self.assertEqual(file.read_bytes(),raw);self.assertEqual(self.network,[])
        data["health"]["details"]["observed_ts"]-=1
        self.select("monitor",data);expect(self.page.locator("#login-error")).not_to_have_text("")
        self.assertFalse(self.page.locator("#dashboard").is_visible())
        self.select("monitor",self.fixture("monitor-copy.json"));self.shown()
        self.assertIn("Keine Hardwaredetails",self.text("hardware-detail-status"))
        self.assertNotIn("3.200 MHz",self.text("hardware-details"))
        self.assertEqual(self.network,[]);self.assertEqual(self.errors,[])

    def test_mobile_layout_and_no_remote_requests(self):
        self.page.set_viewport_size({"width":390,"height":844})
        self.open("monitor")
        self.select("monitor", self.fixture("monitor-copy.json"))
        self.shown()
        self.assertEqual(self.page.locator("#history").count(),1)
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 391)
        self.assertEqual(self.network, [])


if __name__ == "__main__":
    unittest.main()
