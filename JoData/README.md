# JoData: Prüfsummen vergleichen

`manifest_compare.compare` ist ein kleines eigenständiges Beispiel nach dem JoData-Prinzip: zwei vorliegende Prüfsummen-Verzeichnisse im Speicher vergleichen, ohne Dateien zu bewegen. Identische, abweichende, fehlende und zusätzliche Einträge bleiben getrennt.

Die Demo ist kein Datenrettungsprogramm und kein Nachweis einer vollständigen Sicherung. Sie greift nicht auf Laufwerke zu. Der produktive Katalog, Rettungsdaten und Laufwerksregeln gehören nicht zu diesem Repository.

## Offline-Demo starten

Mit Python 3.10 oder neuer im Hauptordner des Repositorys:

```sh
python3 -m JoData.demo
```

Unter Windows geht bei installiertem Python-Launcher auch `py -3 -m JoData.demo`. Es sind keine Zusatzpakete nötig. Die Demo erzeugt ihre Prüfsummen im Speicher und zeigt je einen erfundenen Eintrag in vier Gruppen: `matching` (identisch), `mismatched` (abweichend), `missing` (fehlt) und `extra` (zusätzlich). Sie liest keine Nutzerdaten und verschiebt oder löscht nichts.

Lizenz: [MIT für Python-Code](../LICENSES/MIT.txt).
