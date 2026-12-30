# JoMeasure V5.5 – historische aktive Schaltplanentwürfe (06.12.2026)

**NO_GO – ausdrücklich keine Bau-, Bestell-, Fertigungs-, Anschluss- oder
Betriebsfreigabe.** Zwei neue historische Schaltplan-Arbeitsentwürfe,
nicht die später gewählte einfache passive ARTA MeasuringBox.
Es liegen keine V5.5-PCB-Layouts oder qualifizierten Footprints vor.

| Schaltplan | Positionen | Pins | Davon verbunden | ERC |
| --- | ---: | ---: | ---: | ---: |
| PCB02_V55 | 137 | 355 | 337 | 3 power_pin_not_driven |
| PCB03_V55 | 57 | 142 | 140 | 2 power_pin_not_driven |

Die originalen, editierbaren KiCad-Arbeitsentwürfe, deren lokale
Symbolbibliotheken und historische ERC-Berichte liegen unter native/.
Die Legacy-Quellen liegen unter source/. Die Stücklisten sind historische
technische HOLD- und DNP-Daten, keine Bestell- oder Materialfreigabe.
Die Originale unter dependencies/ enthalten die tatsächlich verwendete
V0.10-Generatorfamilie, den V4.0-Importkonverter, die drei V4.0-
Symbolbibliotheken und die technische V5.2-Referenz-Netzliste.
Die V4.0-Boarddaten sind exakt identisch mit der bereits veröffentlichten
[V4.3-Quelle](../v4.3-review-archive/README.md) und werden wiederverwendet.

30 SHA-256-gepinnte Originale sind in SOURCE_MANIFEST.json aufgeführt.
Die zwei XML-Rohnetze enthalten einen privaten absoluten Hostpfad und
werden nur normalisiert in physical_netlists.json publiziert.
Private Beschaffungsnotizen/Kostenlisten sind nicht enthalten. Die
historischen Generatoren sind als inerte .py.txt-Dateien enthalten.

## Offline nachvollziehen

```sh
python3 JoMeasure/hardware/v5.5-active-schematic-review/verify_archive.py
# Mit lokalem KiCad CLI:
 /usr/bin/python3 JoMeasure/hardware/v5.5-active-schematic-review/verify_archive.py --native
```

Der native Modus stellt die historischen Generator-Eingaben nur in
einer temporären Kopie wieder her und erzeugt die Schaltpläne erneut.
Die Legacy-Quellen, Symbolbibliotheken, technischen HOLD-Daten,
die Werte- und Pin-Netz-Zuordnung stimmen mit den Originalen überein;
neu erzeugte UUIDs in beiden Schaltplänen unterscheiden sich.
Die fünf ERC-Befunde (power_pin_not_driven) bleiben ausdrücklich sichtbar
und werden nicht durch künstliche Power-Flags unterdrückt. Die Entwürfe
sind nicht als reale elektrische Schutz- oder Funktionsprüfung zu
verstehen. Insbesondere fehlen unabhängiger Überspannungs-/Einzelfehler-
schutz, Entlade-/Schaltzeitqualifikation, nachgewiesene Masse- und
Versorgungszuordnung, Wiederanlaufschutz, Relais- und Pinmap-Abnahme,
ESI-Grenzen, thermische/mechanische Auslegung und Schutzkoordination.
Keine reale Hardware, kein Gerber, keine elektrische Betriebsfreigabe.

## Lizenzen

Eigene Hardware-Entwurfsquellen und zugeordnete Hardware-Prüfbelege:
[CERN-OHL-S-2.0](../../../LICENSES/CERN-OHL-S-2.0.txt).
Eigene Generatoren, Verifier und Softwaretests:
[EUPL-1.2](../../../LICENSES/EUPL-1.2.txt).
Eigenständige Dokumentation: [CC BY-SA 4.0](../../../LICENSES/CC-BY-SA-4.0.txt),
Namensnennung Jo-System / jokusen; Copyright (c) 2026 jokusen.
Keine fremden Datenblätter, Modelle oder Bibliotheksdateien umgelizenziert.
