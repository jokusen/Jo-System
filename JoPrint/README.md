# JoPrint: statischer Offline-Check

Das Skript `check_offline_gcode.py` liest eine technische Prüffassung ohne Heiz- oder Lüfterziel. Erwartet werden in einem Arbeitsordner `output/result.json`, genau eine Datei `output/*.gcode.disabled` (alternativ `*.gcode`) und `effective-settings.json`. Das Skript schreibt dort `verification.json`. Es verbindet sich mit keinem Drucker.

Dieser Check ist auf die ursprüngliche Offline-Prüfung zugeschnitten. Er ersetzt weder Firmware- oder Druckerprüfung noch eine Druckfreigabe. Dieses Repository enthält keine produktiven G-Code-Dateien, Geräteprofile oder Upload-Werkzeuge. Ein künstliches Beispiel ist im [Test](../tests/test_offline_modules.py) enthalten.
