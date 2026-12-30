# JoLamp – Steckpassung, Bodenring und Platinen-Einschub

Originale Projektdateien für die mechanische Entwicklung der JoLamp, wiedergefunden
im tatsächlich erhaltenen Stand und jeweils gegen die geprüften Sicherungsobjekte
verglichen. Die zugehörigen [17 Original-Prüfsummen](MECHANICAL_FIT_SOURCES.json)
und [erneuten Geometrieprüfungen](MECHANICAL_FIT_VERIFICATION.json) dokumentieren
den Umfang. Keine pauschale Druck-, Bau- oder Betriebsfreigabe.

## Steckverbindung und Bodenring

| Stand | Originalquelle | Bedeutung |
| --- | --- | --- |
| V1.10 | [STL](v1.10/steckprobe.stl) · [SCAD](v1.10/steckprobe.scad) · [Generator](v1.10/make_coupon.py) | Steckzapfen Ø45,7 mm, kleine Passprobe, damals spielfrei passend, etwas strammer gewünscht. |
| V1.11 | [STL](v1.11/steckprobe.stl) · [SCAD](v1.11/steckprobe.scad) · [Generator](v1.11/make_coupon.py) | Steckzapfen Ø45,8 mm, Passung am damaligen Probestück vom Anwender bestätigt. |
| V1.12 | [STL](v1.12/bodenring.stl) · [SCAD](v1.12/bodenring.scad) · [Generator](v1.12/make_ring.py) | Vollständiger Bodenring Ø64 mm mit übernommenem V1.11-Zapfen; damaliger Druck fertig und optisch gut. |

Die beiden Proben haben Ø50 mm Außenflansch und 1,6 mm Flanschhöhe;
der vollständige Bodenring hat Ø64 mm, 4 mm Flanschhöhe, 9 mm Gesamthöhe,
Ø45,8 mm Steckzapfen, 5 mm Eingriff, 40 mm Durchlass und 0,3 mm Einführfase.
Die Nennaufnahme am [V1.18-LED-Zylinder](v1.18/README.md) beträgt Ø46 mm.
Das ergibt nominal 0,10 mm Radialspiel der V1.11/V1.12. Maßabweichungen
durch Material und Drucker müssen praktisch geprüft werden. Keine
nachgewiesene Haltekraft oder zusätzliche Verriegelung; nicht am Deckel
oder Zylinder tragen, keine Gewalt am Glas anwenden.

## V1.21: Platinen-Einschub (unfertiger Entwurf)

- [Parametrischer Originalentwurf](v1.21/JoLamp_V1_21_Einschub.scad):
  Rahmen 66 × 46 × 3 mm, vorhandene vier Befestigungspositionen der
  [V1.20-Auflage](v1.20/README.md), nominal 0,25 mm seitliches Spiel,
  0,4 mm Höhenspiel. Die Ansicht zeigt auch schematische Platine und
  Abstandshalter. **Kein freigegebenes Fertigteil.**
- [Originale A/B/C/D-Passprobe](v1.21/passprobe/passprobe.stl):
  ein kurzer Führungsschienenquerschnitt und vier getrennte Laschen, nicht
  mit der vereinfachten Option fit_coupon des älteren Gesamtentwurfs
  verwechseln. [Generator](v1.21/passprobe/make_coupon.py),
  [Geometrie](v1.21/passprobe/geometry.json) und
  [ursprünglicher Prüfbericht](v1.21/passprobe/INDEPENDENT_DIMENSION_AUDIT.json).

| Probe | Breite | Dicke | Seitliches Nennspiel je Seite | Höhenspiel | Kennlasche |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 46,0 mm | 3,0 mm | 0,25 mm | 0,4 mm | 1,0 mm |
| B | 46,2 mm | 3,0 mm | 0,15 mm | 0,4 mm | 1,6 mm |
| C | 45,8 mm | 3,0 mm | 0,35 mm | 0,4 mm | 2,2 mm |
| D | 46,0 mm | 3,2 mm | 0,25 mm | 0,2 mm | 2,8 mm |

**Wichtig:** Der Gesamtentwurf enthält noch eine 5,5-mm-Schienenbasis,
die getrennte Passprobe bereits die geänderte 6,5-mm-Basis. Die
Passprobe ist geometrisch überprüft. Bei späterer Übernahme derselben
Basis in Variante A läge die nominelle Platinenunterseite mit 6-mm-Abstandshalter
bei 15,5 statt 14,5 mm; reale Bauteilfreiheit ist nicht belegt. Die reale Auswahl einer Passung
und deren Übernahme in die vollständige Konstruktion fehlen. Keine
Befestigungs-, Gewinde-, Muttern- oder Elektronikmontagefreigabe. Die
dargestellte Platinenhöhe ist nicht als nachgewiesene Bauteilfreiheit
zu verstehen; konkrete Platine und Schrauben müssen geprüft werden.
Am Gesamtentwurf wurde für diese Veröffentlichung nichts geändert.

## Reproduzieren und prüfen

Die vier ursprünglichen Python-Generatoren wurden in separaten, leeren
Arbeitsordnern mit Python 3 ausgeführt (ohne Optimierungsoption) und
reproduzierten ihre ursprünglichen STL-, SCAD- und Geometriedateien
exakt. Jeder Generator schreibt Dateien in das aktuelle
Arbeitsverzeichnis und würde gleichnamige Dateien überschreiben:
immer einen neuen leeren Ordner verwenden. Die V1.21-Passprobe
enthält wie im Original STL-Dreiecke mit Nullnormalen; die Flächen
sind anhand ihrer Eckpunktreihenfolge geschlossen und konsistent
orientiert. Vor jeder eigenen Nutzung Meshprüfung im eigenen Slicer,
keine physische Passung behauptet.

Der ursprüngliche V1.21-Gesamtentwurf wurde zusätzlich in OpenSCAD
(2021.01) mit den Optionen tray, rail und fit_coupon getrennt exportiert.
Die Exporte sind **Geometrienachweise, keine Druckfreigabe**; insbesondere
enthält die Standardansicht assembly Darstellungsobjekte und ist
kein einteiliges Druckmodell. Diese neuen Prüfausgaben werden nicht
als ursprüngliche Datei ausgegeben oder unter die geprüfte Passprobe
gemischt.

Lizenz: [CERN-OHL-S-2.0](../../LICENSES/CERN-OHL-S-2.0.txt) für die
Original-Konstruktionsquellen und zugehörigen Geometriedokumentation.
Diese Anleitung unter [CC BY-SA 4.0](../../LICENSES/CC-BY-SA-4.0.txt),
Namensnennung Jo-System / jokusen. Frühere Lizenzrechte bleiben unverändert.
