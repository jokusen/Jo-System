# JoLamp – Originale Zylinderentwicklung V1.13–V1.17

Die vorhandenen Zwischenstände bis zum [erprobten V1.18-LED-Zylinder](v1.18/README.md)
sind als originale CAD-/STL-Quellen mit Geometriegeneratoren und dazugehörigen
Berichten erhalten. Diese Gruppe schließt die Konstruktionsentwicklung
zwischen [Bodenring V1.12](MECHANICAL_FIT.md) und V1.18 nachträglich im
öffentlichen Repository auf. Die Modelle sind **Vorläufer beziehungsweise
Passproben, keine alternative Fertigungs- oder Betriebsfreigabe.**

| Version | Originale Modelle | Entwicklungszweck |
| --- | --- | --- |
| V1.13 | [SCAD](v1.13/ledzylinder.scad), [STL](v1.13/ledzylinder.stl), [Generator](v1.13/make_tube.py) | 128-mm-Rohr mit 8 × 5-mm-Kabelkerbe; tatsächliche Deckeleinbautiefe damals ungeklärt. |
| V1.14 | [Passprobe](v1.14/passprobe.stl), [10,6-mm-Entwurf](v1.14/zylinder_133_nut10p6_ENTWURF.stl), [12,6-mm-Entwurf](v1.14/zylinder_133_nut12p6_ENTWURF.stl), [Generator](v1.14/make_system.py) | Zwei 133-mm-Nutvarianten und Probe; Kabelöffnungen noch nicht umgesetzt. Jeweilige SCAD- und JSON-Datei liegt neben der STL. |
| V1.14 Segment | [SCAD](v1.14/segment/nutprobe.scad), [STL](v1.14/segment/nutprobe.stl), [Generator](v1.14/segment/make_segment.py) | 10-mm-Teilprobe mit zwei benachbarten Nuten; keine ganze Zylinder- oder Steckpassprobe. |
| V1.15 | [SCAD](v1.15/kabelprobe.scad), [STL](v1.15/kabelprobe.stl), [Generator](v1.15/make_coupon.py) | 24-mm-Einzelnutprobe, zwei Kabelöffnungen; nur Geometrieprüfung. |
| V1.16 | [SCAD](v1.16/loettaschenprobe.scad), [STL](v1.16/loettaschenprobe.stl), [Generator](v1.16/make_coupon.py) | Zusätzliche Löttaschen auf derselben 24-mm-Probe, 0,8 mm Taschentiefe; keine elektrische Freigabe. |
| V1.17 | [SCAD](v1.17/ledzylinder.scad), [STL](v1.17/ledzylinder.stl), [Generator](v1.17/make_tube.py) | 133-mm-Vorläufer mit sechs Nuten, Kabelöffnungen und Löttaschen; reale Lage der Lötpads und obere Einbindung damals noch nicht bestätigt. |

Die Nuten und Öffnungen sind geometrische Versuche, keine Anleitung zum
elektrischen Anschluss. Die 1,2-mm-Restwand der V1.16-Probe ist ein
historischer Nennwert, kein Festigkeits- oder Wärmenachweis. Für das
aktuelle mechanische Prototypmodell bleibt V1.18 mit den zugehörigen
[V1.12- und V1.20-Teilen](MECHANICAL_FIT.md) die Referenz; der hier
erhaltene V1.17-Vorläufer ist nicht dessen Ersatz.

## Quellreproduktion und unabhängige Prüfung

Die [30 Originaldateien](CYLINDER_HISTORY_SOURCES.json) wurden gegen die
erhaltenen Projektdateien und den geprüften Sicherungsbestand abgeglichen.
Die sechs ursprünglichen Generatoren reproduzierten in getrennten leeren
Arbeitsordnern sämtliche 24 generierten Dateien bytegenau. Sie schreiben
STL, SCAD und JSON in ihr Arbeitsverzeichnis. Daher jeden Generator
ausschließlich mit normalem Python 3 (ohne Optimierungsoption) in einem
neuen leeren Ordner ausführen; gleichnamige Dateien würden sonst
überschrieben. Die V1.13-SCAD-Datei beschreibt die nominelle Rohrform,
der Originalgenerator erzeugt die exakte Referenz-STL. Bei allen anderen
Versionen bleibt ebenfalls die exakt erhaltene STL Referenz.

[Erneute Prüfung](CYLINDER_HISTORY_VERIFICATION.json): Alle acht
Original-STL sind geschlossene, konsistent orientierte Netze mit jeweils
einem zusammenhängenden Körper, positiven Volumina und erwarteten
Höhen (10, 24, 25, 128 oder 133 mm). Das beweist weder eine mechanische
Passung am Glas noch eine belastbare Steckverbindung, Druckbarkeit auf
anderen Geräten oder elektrische/thermische Eignung. Kein neuer
Druckauftrag, kein G-Code, keine Maschinenprofile, Upload- oder privaten
Betriebsdaten enthalten.

Lizenz: [CERN-OHL-S-2.0](../../LICENSES/CERN-OHL-S-2.0.txt) für die originalen
Konstruktionsquellen und zugehörigen Geometriedokumentation. Eigenständige
Anleitung [CC BY-SA 4.0](../../LICENSES/CC-BY-SA-4.0.txt), Namensnennung
Jo-System / jokusen. Frühere Lizenzrechte bleiben unverändert.
