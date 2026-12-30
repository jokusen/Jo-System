# JoPrint: statischer Offline-Check

Das Skript `check_offline_gcode.py` liest eine technische Prüffassung ohne Heiz- oder Lüfterziel. Erwartet werden in einem Arbeitsordner `output/result.json`, genau eine Datei `output/*.gcode.disabled` (alternativ `*.gcode`) und `effective-settings.json`. Das Skript schreibt dort `verification.json`. Es verbindet sich mit keinem Drucker.

Dieser Check ist auf die ursprüngliche Offline-Prüfung zugeschnitten. Er ersetzt weder Firmware- oder Druckerprüfung noch eine Druckfreigabe. Dieses Repository enthält keine produktiven G-Code-Dateien, Geräteprofile oder Upload-Werkzeuge. Ein künstliches Beispiel ist im [Test](../tests/test_offline_modules.py) enthalten.

Für die getrennte numerische und programmbezogene T005-Kandidatenprüfung
siehe [T005 Static Gate](T005_STATIC_GATE.md). Beide Prüfungen sind rein
offline und erteilen keine Druckfreigabe.

Der [OctoPrint-Statusclient und Upload-Vorbereitung](OCTOPRINT_READONLY.md)
enthält den ursprünglichen lesenden Client sowie die explizite Offline-
Dateiprüfung. Kein automatischer Upload oder Druckstart.

Der [beschränkte SSH-Dateiübergabeweg](SSH_FILE_HANDOFF.md) ist eine
separate Quelle mit Create-only-Empfänger und Prüfsummenbeleg. Keine
automatische Installation, keine Druckfreigabe.

Der [ursprüngliche T005 Naht-/Flussvergleich](T005_COMPARISON.md) stellt
zwei lokale, statisch geprüfte Varianten gegenüber und dokumentiert ausschließlich
die selektive relative Extrusionsänderung ab Schicht 2. Kein Druckauftrag und
keine Druckfreigabe.
