# JoLight: lokale Laborberichte und Wiederholungsvergleich

Drei vorhandene Originalmodule sind gemeinsam verfügbar:
`test_reporting.py` (Sitzungsberichte, Ereignisse und Manifest),
`lab_control.py` (Laufkonfiguration, validierter Bericht und
Wiederholungsvergleich) sowie `support_bundle.py` (lokaler
Diagnose-ZIP). Die bestehende strenge Profilprüfung bleibt erhalten;
die ursprüngliche reine Fixture-Auswahl ist als gemeinsamer Helfer
verfügbar. Es gibt keine neue Entwicklungs-/Test-Engine.

## Reproduzierbaren Vergleich im Speicher und lokalen Ordner testen

Vom Repository-Hauptverzeichnis aus:

```python
from tempfile import TemporaryDirectory
from JoLight.test_reporting import TestReportStore
from JoLight.lab_control import configuration_digest, compare_sessions

with TemporaryDirectory() as directory:
    store = TestReportStore(directory)
    config = {"schema": "jolight.lab-control/v1", "mode": "dry-run",
              "profile": {"profile_id": "synthetic", "tests": {}},
              "patch_snapshot": []}
    for run in ("synthetic-a", "synthetic-b"):
        store.create(run, {"state": "running"})
        store.write_json(run, "run-config.json", {
            "schema": "jolight.lab-run-config/v1", "run_id": run,
            "configuration_digest": configuration_digest(config),
            "configuration": config,
        })
        store.finalize(run, {"state": "blocked", "result": "fail",
                             "errors": ["synthetic preflight"]})
    comparison = compare_sessions(store, ["synthetic-a", "synthetic-b"])
    assert comparison["consistent"]
```

Der Vergleich erkennt gleiche kategorische Ergebnisse, nicht
automatisch einen erfolgreichen Test. In diesem Beispiel waren
**beide Läufe blockiert**. Numerische Messwertstreuung bleibt getrennt;
fehlende Messwerte und geänderte Befunde sind sichtbar. Referenz- und
Sample-Beobachtungen werden auch nach Geräteidentität und
Erfassungszustand verglichen. Nur bekannte flüchtige Provenienzfelder
werden normalisiert; stabile Geräte-UUIDs bleiben unterscheidbar. Vollständige
Läufe benötigen eine angegebene Versions-/Commit-Identität und einen
als sauber gemeldeten Build (keine unabhängige Build-Authentifizierung).
Die Laufkonfiguration bindet auch Rollen, Home-Positionen und
Achseninvertierung; gleiche IDs allein sind kein Wiederholungsnachweis.

Manifest, Sitzungs-ID, Laufkonfiguration und SHA-256 der exakten
gelesenen Artefaktbytes werden abgeglichen. Bekannte Lern-/Audit-
Artefakte unter `learning-artifacts/` gehören zum Manifest.
Nicht manifestierte Dateien, andere Pfade und symbolische Links
sind kein Nachweis. Alte Berichte ohne diese zusätzlichen Belege
nicht stillschweigend als vollständige Lern-Wiederholbarkeit ausgeben.
Jeder Vergleich kann mit `write_comparison_artifact` lokal als
neue Datei abgelegt werden; dieselbe ID überschreibt keine Datei.

## Lokalen Support-Bericht erstellen

`build_support_bundle(session_dir, app_version="...", output_dir=...)`
erstellt aus bereits vorhandenen Sitzungsdateien ein ZIP. Ein fehlendes
oder ungültiges Sitzungsmanifest führt zum Abbruch, nicht zu einem
scheinbar erfolgreichen leeren Bericht. Standardmäßig
werden keine Bilder aufgenommen. Nur ein ausdrückliches positives
`max_image_bytes`-Limit erlaubt Bilder; die Bilder können private
Bildinhalte enthalten und werden nicht anonymisiert. Aus ausdrücklich
übergebenem `runtime_log_text` entstehen lediglich Warnungszähler,
keine Kopie des Host-Logs. Bekannte Zugangsdatenmuster werden maskiert,
eine vollständige Anonymisierung wird nicht versprochen. Einen
Bericht vor jeder Weitergabe anhand der tatsächlichen Inhalte prüfen.

Die Original-Sortierung eigener Bericht-ZIPs (neuester Index 0001)
bleibt erhalten. Unabhängige ZIPs werden nicht umbenannt; der
Ablagewechsel nutzt die vorhandene lokale Dateisperre und exklusive
Dateilinks ohne Überschreiben. Dateienysteme ohne diese Unterstützung
werden vor der Rotation abgewiesen. Berichte sind lokale Arbeitsdaten,
keine automatisch zu veröffentlichenden Dateien.

```bash
python3 -m unittest discover -s tests -p test_test_reporting.py -v
python3 -m unittest discover -s tests -p test_lab_report_comparison.py -v
python3 -m unittest discover -s tests -p test_support_bundle.py -v
```

Sämtliche beigefügten Tests nutzen künstliche Berichtsdaten und
temporäre lokale Verzeichnisse. Es werden keine Live-Berichte,
Netzwerkdienste, Kameras oder DMX-Ausgänge eingelesen, gestartet
oder verändert.
