# JoMeasure – historische vollständige 5-Platinen-Entwurfsstufe (04.12.2026)

**Historischer Entwicklungsstand. Nicht zur Fertigung, Bestellung, Verdrahtung, Inbetriebnahme oder zum Anschluss echter Geräte freigegeben.** Das spätere Ziel einer einfachen passiven Messbox wird dadurch nicht ersetzt.

Dieses Archiv veröffentlicht die eigenen editierbaren KiCad-Quellen, Symbolbibliotheken, Pin-Netz-Zuordnungen, Bauteillisten, ursprünglichen analytischen Prüfmodelle und Prüfprotokolle der fünf zusammengehörigen Platinen. Es enthält keine fremden Datenblätter, keine Gerberdaten und keine realen Messdaten.

| Entwurf | Aufgabe | KiCad 10.0.8: Fehler / Warnungen |
|---|---|---:|
| PCB01 V0.2 | Passive Messpfade und Bereiche | 0 / 0 |
| PCB02 V0.1 | Mikrofonvorverstärkung | 2 / 0 |
| PCB03 V0.1 | Verstärkerentwurf | 2 / 2 |
| PCB04 V0.1 | Versorgung | 0 / 1 |
| PCB05 V0.1 | Abstrakte Schutz-/Schaltfunktionen | 0 / 0 |

## Quellen und Nachweis

- `legacy/`: Originaldateien aller fünf zusammengehörigen ZIP-Pakete, ausgepackt ohne deren Inhalte zu verändern. Die ursprünglichen ZIP-Hashes stehen in `Original_ZIP_SHA256SUMS.txt`; die ZIP-Dateien selbst werden hier nicht zusätzlich mitgeliefert.
- `native/`: die fünf unveränderten nativen KiCad-Arbeitskopien aus dem Integrationsarchiv, mit eigenen Symbolbibliotheken jeweils im selben Ordner.
- `convert_legacy.py`: Originalkonverter für genau diesen beschränkten Legacy-Dialekt; einzige Änderung: Zielverzeichnisse müssen neu sein, um vorhandene CAD-Dateien nicht zu überschreiben.
- `Integrationsbericht.md`: historischer Bericht, private lokale Pfade entfernt. Frühere Simulationsergebnisse sind historische Angaben, keine erneute SPICE-Prüfung.
- `SOURCE_MANIFEST.json`: SHA-256 der Ursprungsarchive, Originaldateien und veröffentlichten Fassungen; `VERIFICATION.json`: neu ausgeführte KiCad-Prüfungen.

Bei der Veröffentlichung wurden mit KiCad CLI 10.0.8 alle fünf nativen Schaltpläne tatsächlich geöffnet und als Netzliste exportiert. 463/463 Pin-Netz-Zuordnungen entsprachen dem archivierten Plan. Die ERC-Meldungen sind ausdrücklich nicht unterdrückt. Die fünf ursprünglichen Python-Prüfmodelle lieferten wieder die archivierten Ausgaben.

## Offline nachvollziehen

Vom Repository-Hauptverzeichnis aus:

```sh
python3 -B -m unittest discover -s tests -p test_jomeasure_archive.py
```

Der Test führt alle fünf historischen Rechenmodelle aus und reproduziert die Pin-Netz-Zuordnung per Konverter in einem neuen temporären Verzeichnis. Ein zusätzliches Python-Paket ist dafür nicht nötig. Für eine separate KiCad-Inspektion eine Kopie des jeweiligen nativen Ordners öffnen; KiCad kann lokale Projektdateien erzeugen. Die ursprünglichen Quellen nicht überschreiben.

**Grenzen:** Zwei offene Versorgungspins auf PCB02, zwei auf PCB03 sowie drei isolierte Anschlüsse in PCB03/04 bleiben sichtbar. PCB05 enthält Funktionsplatzhalter; kein nachgewiesener Schutz. ADC-Grenzen, thermische Auslegung, reale Bauteile, Layout, Fehlerfälle und elektrische Abnahme bleiben offen. Auch 0 ERC-Meldungen sind keine Hardware- oder Sicherheitsfreigabe. Keine echten Geräte anschließen.
