# JoMeasure V4.3 – historischer manueller KiCad-Entwurf (06.12.2026)

**NO_GO – kein Bau-, Bestell-, Fertigungs-, Anschluss- oder Betriebsstand.**
Dieser frühere fünfteilige aktive Messbox-Entwurf ist nicht die später
gewählte einfache passive ARTA MeasuringBox. Die Veröffentlichung dient der
Nachvollziehbarkeit der ursprünglichen Entwicklung und nicht ihrer Wiederaufnahme.

- `review_package/Schematic/JoMeasure.kicad_sch`: editierbarer Master mit fünf Teilschaltplänen und fünf Symbolbibliotheken.
- `review_package/PCB01.kicad_pcb` bis `PCB05.kicad_pcb`: vollständige Layoutquellen, Projektdateien und neun lokale Footprints.
- `board_data.json`, `hierarchy_map.json`, Harness- und Mechanikdateien: historische Zuordnung. Die DRAFT-BOM-Dateien sind reine technische HOLD-Unterlagen, keine Bestellliste.
- `historical/`: historische Checks, ERC/DRC-Belege, zwei originale Skripte als inerte Textdateien und der V4.2-Vergleichsbeleg.

54 exakt erhaltene Originaldateien sind mit Größe, SHA-256 und Quellpfad
in SOURCE_MANIFEST.json aufgeführt. V4.3-Quellmanifest SHA-256 steht dort
ebenfalls. Der ursprüngliche XML-Export enthält einen privaten absoluten
Pfad und wird nicht veröffentlicht. Stattdessen enthält
physical_master_netlist.json dessen normalisierte Referenz-, Wert- und
Pin-Netz-Zuordnung (286 Bauteile, 733 logische Pins).
Die alten Einkaufs-/Bestellkandidaten, private Wurzelnotiz, Rohlog und
abgeleitete Montage-DRAFT-CSV werden nicht übernommen; die originale
review_package/README.md verweist noch auf diese historischen Dateien.

## Reproduzierbare Offline-Prüfung

```sh
python3 JoMeasure/hardware/v4.3-review-archive/verify_archive.py
# Optional: KiCad CLI UND pcbnew-Pythonbindung, geprüfte Version 10.0.8:
 /usr/bin/python3 JoMeasure/hardware/v4.3-review-archive/verify_archive.py --native
```

Der native Prüflauf arbeitet ausschließlich in einer temporären Kopie,
vergleicht Master-Netzliste und Layoutprüfbericht und führt ERC/DRC für
alle fünf Platinen aus. Die ursprünglichen fünf auf ignore gesetzten
DRC-Regeln werden zusätzlich in einer Kopie auf warning gesetzt:
footprint_filters_mismatch, footprint_type_mismatch, missing_courtyard,
npth_inside_courtyard und pth_inside_courtyard. Es werden keine
Fertigungsdateien erzeugt. Die historische Annotation ist nur archiviert,
nicht erneut auf den bereits annotierten Schaltplan anzuwenden.

Der historische geometrische Prüfbericht nennt 16 Centerline-Segmente
(AGND, BUS24, PGND, VN15, VP15) in der Gehäuseprojektion des THL-Wandlers.
Die acht historischen Pinmuster-Vergleiche prüfen relative Padmitten,
nicht tatsächlichen Einbau, Isolation, Sicherheitsabstände oder EMV.
Auch null ERC-/DRC-Befunde ändern das NO_GO nicht. Bauteilauswahl,
Schutz, Versorgung, mechanische Passung, ESI-Grenzen, galvanische
Trennung und die externe Netz-/Sternpunkt-Voraussetzung sind nicht
qualifiziert. Keine reale Messung, Bestellung oder Geräteänderung.

## Lizenzen

Eigene Hardwarequellen und zugeordnete Hardwaredokumentation:
[CERN-OHL-S-2.0](../../../LICENSES/CERN-OHL-S-2.0.txt).
Eigene historische Prüfskripte, neuer Verifier und zugehörige
Softwaretests: [EUPL-1.2](../../../LICENSES/EUPL-1.2.txt).
Diese eigenständige README: [CC BY-SA 4.0](../../../LICENSES/CC-BY-SA-4.0.txt),
Namensnennung Jo-System / jokusen; Copyright (c) 2026 jokusen.
Die eingebetteten KiCad-Standardbibliotheksbestandteile werden unter
der [KiCad-Bibliothekslizenz mit Design-Ausnahme](https://www.kicad.org/libraries/license/)
verwendet. Die separat enthaltenen abgeleiteten Bibliotheksfootprints
`G2RL-1A-E_PhysicalPins.kicad_mod` und `LM1875_TO220_5_Restring.kicad_mod`
bleiben unter CC BY-SA 4.0 mit KiCad-Design-Ausnahme; ihre
Bibliotheksherkunft wird nicht umetikettiert. Keine fremden Datenblätter
oder 3D-Modelle sind enthalten.
