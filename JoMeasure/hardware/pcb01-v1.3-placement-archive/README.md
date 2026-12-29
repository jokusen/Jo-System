# JoMeasure PCB01 V1.3 – historische Layoutvorbereitung vom 04.12.2026

**ENTWURF / keine Bestell-, Aufbau-, Fertigungs-, Verdrahtungs- oder Anschlussfreigabe.**

Diese eigene spätere V1.3-COMPACT-Placement-Vorbereitung ist eine separate historische Revision, nicht die PCB01 V0.2 aus der [fünfteiligen Integrationsstufe](../archive-2026-12-04/README.md). Sie ist auch nicht der Nachweis einer späteren einfachen passiven Messbox. Kein aktuelles ESI-Interface anschließen.

## Originale Quellen

- `netlist_v1_3.json`, `placement.json`, `Bauteile.csv`, `Beschaffung_Kandidaten.csv`, `Rref_Leistungsbudget.csv`: Entwurfsdaten und nicht qualifizierte Bauteilkandidaten.
- `Platzierung.svg`: Original-Platzierungsskizze auf Basis vereinfachter Rechteck-Hüllbereiche; keine echte KiCad-Courtyard-Prüfung.
- `make_data.py`: originaler Datengenerator, nur der Ausgabepfad wurde abgesichert. Er schreibt ausschließlich in ein neues, ausdrücklich angegebenes Verzeichnis.
- `build_layout.py`: unveränderter originaler Generator für ein **ungeroutetes** natives PCB; benötigt die mit KiCad installierte Python-Schnittstelle `pcbnew` und Standard-Footprint-Bibliotheken.
- `ORIGINAL_SHA256SUMS.txt`: ursprüngliche Archivprüfsummen; die PNG-Vorschau wird nicht dupliziert, der SVG ist enthalten. README aktualisiert und Ausgabepfad des Datengenerators angepasst, daher gelten für die Veröffentlichung die SHA-256-Werte in [SOURCE_MANIFEST.json](SOURCE_MANIFEST.json).

## Tatsächliche neue Prüfung vom 29.12.2026

Mit KiCad/pcbnew **10.0.8** wurde der originale PCB-Generator in einem isolierten Verzeichnis ausgeführt und das erzeugte native Board wieder mit pcbnew eingelesen:

- 40 elektrische Positionen, 91/91 Pad-Netz-Zuordnungen stimmen mit der archivierten V1.3-Netzliste; vier zusätzliche Montagebohrungen, 31 Netze, 0 Leiterbahnen.
- DRC: 1 Fehler (Courtyard J1/H3 überlappt), 48 Warnungen und 60 offene Verbindungen. Keine Meldung wurde unterdrückt.
- Das frühere Rechteck-Hüllmodell meldet keine Überlappungen; die Bibliotheks-Courtyard-Prüfung zeigt dagegen eine tatsächliche Kollision. Der Entwurf bleibt offen.
- Fünf generierte Originaldateien wurden byte-identisch reproduziert.

Der Bericht [VERIFICATION.json](VERIFICATION.json) dokumentiert die Ergebnisse. Das native PCB wird nicht mitgeliefert, da es reproduzierbar ist und eingebettete Standard-Footprints enthält, deren Bibliotheken nicht weiterverteilt werden.

## Reproduktion ausschließlich als Offline-Entwurf

Vom Repository-Hauptverzeichnis aus:

```sh
python3 -B JoMeasure/hardware/pcb01-v1.3-placement-archive/make_data.py --output-dir pcb01-data-new
```

Der Zielordner muss neu sein. Die fünf generierten Dateien sind nicht als Fertigungsdaten verwendbar. Für das Platzierungsboard unter einer lokalen KiCad-Installation mit pcbnew (getestet unter Linux) ausdrücklich einen neuen Ausgabepfad in einem separaten Arbeitsordner wählen:

```sh
/usr/bin/python3 -B JoMeasure/hardware/pcb01-v1.3-placement-archive/build_layout.py --output PCB01_DRAFT.kicad_pcb
```

Der Generator erzeugt keine geroutete Platine oder Gerberdateien. Bibliotheks- und Versionsabhängigkeiten bleiben bei KiCad. Die Offline-Tests des Archivs reproduzieren das Datenmodell, nicht die reale Mechanik oder elektrische Sicherheit.

Die Schaltplanparität mit einem aktuellen V1.3-Schaltplan wurde nicht nachgewiesen. Bauteilauswahl, Masseführung, elektrische Schutzfunktion und Temperaturabfuhr sind unqualifiziert. Keine Hardware anschließen, keine Fertigung.
