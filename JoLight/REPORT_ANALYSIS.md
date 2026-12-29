# JoLight – lokale Analysepakete aus Testberichten

Der ursprüngliche lokale Paketaufbau aus `report_sync.py` ist für
die vorhandenen JoLight-Support-ZIPs verfügbar. Er prüft die
Dateiidentität, liest die Berichtszusammenfassung und stellt ein
kompaktes Analysepaket im Speicher zusammen.

Der veröffentlichte Teil überträgt keine Berichte, startet keinen
Hintergrunddienst, authentifiziert sich bei GitHub nicht und
erstellt keine Issues oder Commits. Die ursprüngliche GH-CLI-
Übertragung ist nicht Bestandteil dieses Pakets.

## Beispiel

```python
from pathlib import Path
from JoLight.report_sync import (
    inspect_support_bundle, report_sha256, build_analysis_package,
)

source = Path("JoLightAI_Testbericht_mein_test.zip")
metadata = inspect_support_bundle(source)
digest = report_sha256(source)
report_id, files = build_analysis_package(source, metadata, digest)
print(report_id, sorted(files), sum(map(len, files.values())))
```

Der Aufruf benötigt ausdrücklich eine lokale ZIP-Datei und verändert
diese nicht. Er prüft die ZIP-Mitgliedsnamen, die ausgewählte
Zusammenfassung und die gelesenen Dateien; er bestätigt **nicht**
die vollständige CRC-Prüfung aller unberücksichtigten Inhalte.
Die angegebene SHA-256 und Zusammenfassung müssen zur gelesenen
Quelle passen. Unerwartete Änderungen, symbolische Links,
Pfadtraversal und mehrdeutige Dateinamen werden abgelehnt.

Standardmäßig werden nur die bekannten kompakten JSON-/JSONL- und
Zusammenfassungsdateien aufgenommen. Bilder und bekannte rohe
Diagnoselogs sind ausschließlich mit `include_images=True` bzw.
`include_logs=True` ausdrücklich für eine lokale Analyse zulässig.
Videos und beliebige Konfigurationsdateien bleiben ausgeschlossen.
Die Auswahl berücksichtigt die bisherigen Größenbegrenzungen;
ungültige strukturierte Dateien werden nicht als Rohtext übernommen.
Das Paketmanifest nennt die tatsächlich enthaltenen Dateien und
Bytes und markiert ausgelassene Mitglieder.

Die bestehende Bereinigung von Zugangsdaten wird verwendet, ist
aber keine vollständige Anonymisierung. Auch das kompakte Paket
bleibt ein **privater Bericht**, bis der Inhalt und die gewünschte
Empfängergruppe separat geprüft wurden. Insbesondere optionale
Bilder und Logs können persönliche oder betriebsspezifische Daten
enthalten. Dieses Modul hat keinerlei Übertragungsfunktion.

```bash
python3 -B -m unittest discover -s tests -p test_current_report_package.py -v
```
