# VisionStore: gemeinsame lokale Ablage

Die bisher separat veröffentlichten VisionStore-Formate werden über
`JoLight.vision_store.VisionStore` zusammengeführt. Python-Quellcode (MIT)
und dieser Text (CC BY 4.0) sind Bestandteil von Jo-System.

Ein bewusst gewähltes, vorhandenes privates Verzeichnis ist erforderlich.
Die Ablage wird nicht automatisch aus einem installierten JoLightAI übernommen.
Die folgenden Beispiele verwenden ausschließlich abstrahierte Testdaten:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from JoLight.vision_store import VisionStore

with TemporaryDirectory() as folder:
    store = VisionStore(Path(folder))
    store.save_fixture_result({
        "fixture": "demo-1", "profile": "demo", "camera_index": 0,
        "roi": [0, 0, 1, 1], "created_at": 100,
        "confidence": 0.8, "accepted_for_learning": True,
        "brightness_gamma": 1.4,
    })
    print(store.model_result("demo"))
    print(store.preview_brightness("demo-1", (200, 150, 100), 0.5))
    research = store.start_fixture_research_session("demo-1", "demo", 11, 0, {})
    research.append({"step_index": 0, "phase": "baseline",
                     "channel": 1, "metrics": {}})
    research.checkpoint({"observation_count": 1, "next_index": 1})
    research.finish({"observation_count": 1}, {"fixture": "demo-1"})
```

- Kalibrierung, Locator- und Beam-Target-Beobachtungen werden in den bereits
  vorhandenen Kandidatenarchiven gespeichert, nicht in produktiven Profilen.
  Die Abfragen liefern historische Zusammenfassungen. Die Kamerawahl bei
  Locator-Abfragen ist ausdrücklich erforderlich. Fehlende Daten liefern
  `None`, beschädigte Dateien lösen einen Fehler aus.
- `start_fixture_research_session` und `start_autonomy_session` liefern die
  bereits vorhandenen Writer. Sie öffnen keine bestehende Sitzung erneut;
  eine abgeschlossene oder unterbrochene Sitzung kann getrennt mit den
  vorhandenen Archiv-Inspektoren geprüft werden. Keine automatische
  Hardware-Fortsetzung. Der Dataset-Writer verwaltet die optionalen,
  explizit freigegebenen Einzelbilder selbst.
- `save_motion_probe_learning` und `load_motion_probe_learning` verwenden
  das ursprüngliche kumulative Zählerformat, in einer separaten
  Kandidatendatei. Speichern eines älteren Snapshots darf keine vorhandenen
  Profile, Strategien oder Zähler verringern. Die aufrufende Anwendung muss
  einen konsistenten kumulativen Snapshot liefern; keine Run-ID-Deduplizierung.
- Rig-Karte und Show-Zusammenfassungen verwenden die vorhandene lokale
  Ablage `rig_camera_map.json` und `sessions/show_*.json`. Kein Rohvideo und
  kein automatischer Upload. Kandidaten werden nie automatisch zur Rig-Karte.
- Das ist bewusst keine vollständige Drop-in-API für die bisherige Vision-UI.
  Keine aktive Modell-Promotion, keine automatische Sitzungswiederaufnahme,
  keine DMX- oder Kameraausgabe. Ein gemeinsam genutztes oder durch fremde
  Prozesse manipuliertes Dateisystem ist nicht unterstützt.
