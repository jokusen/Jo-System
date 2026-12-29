# JoLight – lokale Analysepakete aus Testberichten

Der ursprüngliche lokale Paketaufbau aus `report_sync.py` ist für
die vorhandenen JoLight-Support-ZIPs verfügbar. Er prüft die
Dateiidentität, liest die Berichtszusammenfassung und stellt ein
kompaktes Analysepaket im Speicher zusammen.

Die reine lokale Paket-API überträgt keine Berichte, startet keinen
Hintergrunddienst, authentifiziert sich bei GitHub nicht und
erstellt keine Issues oder Commits. Der optionale ursprüngliche
GH-CLI-Transport ist getrennt und standardmäßig deaktiviert.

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
enthalten. Die lokale Paket-API hat keinerlei Übertragungsfunktion.

```bash
python3 -B -m unittest discover -s tests -p test_current_report_package.py -v
```


## Optionaler privater Berichtstransport

Die ursprüngliche ReportSyncEngine, der GH-CLI-Transport und der
optional gestartete Hintergrunddienst sind verfügbar. Standardmäßig
ist die Übertragung aus. Es werden keine Repositorys erstellt,
keine Sichtbarkeitseinstellungen verändert und keine Zugangsdaten
im Programm erfasst oder gespeichert.

Eine reale Übertragung erfordert eine ausdrücklich konfigurierte
private Ziel-Repository-Identität, den Schalter
`allow_private_reports=True`, `enabled=True` und ein bewusst
ausgewähltes lokales Berichtsverzeichnis. Die öffentlichen
Jo-System-Entwicklungsrepositorys dürfen **nicht** das Ziel für
private Testberichte sein. Der Betreiber muss zusätzlich die
berechtigten Mitwirkenden und den Inhalt des vollständigen ZIPs
prüfen. Die GitHub-Sichtbarkeit schützt nicht vor einer späteren
Änderung durch einen Repository-Eigentümer.

Das Programm prüft vor jeder GitHub-Schreiboperation, ob das
konfigurierte Repository tatsächlich privat ist und noch dieselbe
Repository-ID hat. Der bestehende Systemzugang des offiziellen
`gh`-Clients wird verwendet. Es wird keine automatische Anmeldung
ausgelöst. Die Übertragung verwendet eine vorübergehende,
prüfsummengleiche Kopie des ausgewählten Berichts, keine dauerhafte
weitere Arbeitskopie. Der Originalbericht bleibt unverändert.

Der Release-Tag ist an den Berichtshash gebunden. Ein bereits
vorhandenes Asset wird nur mit verifiziertem SHA-256 und Dateigröße
als vorhanden akzeptiert. Ein eindeutig zugehöriger Release-Entwurf
kann bei einer Unterbrechung fortgesetzt werden. Das Asset wird vor
Veröffentlichung des privaten Release-Entwurfs vollständig bestätigt;
kein Upload überschreibt ein vorhandenes Asset. GitHub dokumentiert die
[Asset-Digest-Angabe](https://docs.github.com/en/rest/releases/assets)
und den [Blob-SHA bei Repository-Dateien](https://docs.github.com/en/rest/repos/contents).
Kompakte Analyseartefakte werden anhand ihres Blob-Hashes
wiedererkannt; widersprüchliche bestehende Inhalte bleiben erhalten.
Der Latest-Pointer kann nur als eigener bekannter Zeiger
mit der bisherigen SHA aktualisiert werden. Ein älterer nachgeholter
Bericht darf den nach Dateiänderungszeit geordneten
neuesten Bericht nicht zurücksetzen. Bei alten Zeigern ohne Zeitbezug
bleibt der Zeiger auf einen anderen Bericht unverändert.

Der bisherige Scan-/Retry-Ablauf bleibt erhalten. Der Zustand ist
nach Zielrepository und Quellhash getrennt; der Zustand speichert
kompakte Prüfinformationen statt kompletter Diagnosedaten. Ein
fehlgeschlagenes Analysepaket kann aus demselben verifizierten
Quellbericht ohne erneuten Release-Upload fortgesetzt werden.
Issues bleiben standardmäßig deaktiviert. Eine automatisch erzeugte
Inbox-Beschreibung ist kein Ausführungsauftrag für eine KI.

Beispiel für die **deaktivierte** lokale Konfiguration:

```python
from JoLight.report_sync import ReportSyncConfig, save_config, sync_status

save_config(ReportSyncConfig())
print(sync_status())
```

Der Dienst muss ausdrücklich gestartet werden. Ein Stop oder eine
geänderte Konfiguration verhindert neue GH-Operationen; ein schon
laufender GH-Aufruf kann noch zu Ende kommen. Der Stop-Rückgabewert
zeigt, ob der Thread beendet ist. Die Standard-Konfiguration und der
Zustand sind von älteren privaten JoLightAI-Konfigurationen getrennt.

Die Veröffentlichung prüft ausschließlich künstliche Berichts-ZIPs
und eine simulierte GH-Schnittstelle. Es findet keine echte lokale
Kameraaufnahme, Anmeldung, private Berichtsübertragung, Release-
Erstellung, Issue-Erstellung oder Installation statt.

```bash
python3 -B -m unittest discover -s tests -p 'test_current_report*.py' -v
```
