# JoLamp Control V0.5 / E0 – historischer Elektronikentwurf

**STOP: Nicht fertigen, verdrahten oder einschalten. Die archivierte E0-Schaltung ist nachweislich fehlerhaft. Kein Bausatz.**

Dieser Ordner veröffentlicht den ursprünglichen, unfertigen THT-Entwurf vom 24.11.2026: native KiCad-Schaltplandatei, älterer ungerouteter Platinenrohling, zwei eigene vorläufige Footprints, Stücklisten, geplante Netze und technische Entwurfsdokumente. Er ist nicht die heute verwendete JoLamp-Prototypsteuerung.

## Neuer Befund vom 29.12.2026

KiCad CLI 10.0.8 kann beide Originaldateien lesen. Die erstmals hier exportierte Netzliste zeigt jedoch **nur 3 von 37 beabsichtigten Pin-Netz-Zuordnungen korrekt**. 34 Zuordnungen stimmen nicht. Versorgung und Masse sind im tatsächlichen exportierten Netz zusammengefasst, obwohl dies laut Entwurf nicht beabsichtigt ist. Das ist ein kritischer Schaltplanfehler, kein bloßer Layout-Hinweis.

- Elektrische Regelprüfung: 28 Fehler und 41 Warnungen.
- Alte Rohplatine: 16 DRC-Warnungen; sie ist ungeroutet und stimmt nicht mit E0 überein.
- Vollständige Abweichungen: [VERIFICATION.json](VERIFICATION.json).

Die eingebetteten Symbole, Anschlussnamen und Footprint-Kandidaten sind daher **keine bestätigten physischen Anschlüsse**. Die ursprünglichen Entwurfsdokumente haben einen Warnhinweis erhalten. Die nativen Originaldateien wurden nicht korrigiert und bleiben ausschließlich zum Nachvollziehen der Entwicklung erhalten. Keine Hardware wurde angeschlossen, bestellt oder verändert.

## Dateien

- `hardware/`: Originaldateien; in KiCad nur als historische Arbeitskopie betrachten.
- `docs/`: geplante Netze, Stücklisten, damalige Architekturdokumente, offene Fragen.
- `scripts/generate.py.txt`: unveränderter Quelltext des ursprünglichen mechanischen Rohling-Generators, absichtlich nicht als direkt ausführbares Skript veröffentlicht. Er enthält feste historische Ausgabepfade, erzeugt lediglich den alten Rohling und ist nicht der Generator des E0-Schaltplans.
- `SOURCE_MANIFEST.json`: Prüfsummen der Originaldateien und veröffentlichten Fassungen.

Die Korrektur eines aktuellen elektrischen Entwurfs, Schutzprüfung und physische Freigabe sind **nicht** Teil dieser Archivveröffentlichung. Das Archiv darf nicht als Anschlussanleitung verwendet werden.
