# JoHome

JoHome ist die Oberfläche für lokale Haus- und Energieübersichten. Dieses Repository enthält keine lauffähige JoHome-Installation. Neben dem Temperaturbeispiel steht der vorhandene lesende Verlaufsbaustein für lokale Health-Datenbankkopien zur Verfügung.

## Temperaturbeispiel ausprobieren

Im Hauptordner des Repositorys mit Python 3.10 oder neuer ausführen:

~~~sh
python3 -m JoHome.temperature_demo
~~~

Unter Windows mit installiertem Python-Launcher geht auch:

~~~powershell
py -3 -m JoHome.temperature_demo
~~~

Es sind keine zusätzlichen Pakete nötig. Die Ausgabe zeigt fünf erfundene Zeitpunkte. Um 10:00 Uhr steht **[Messlücke]** statt 0 °C oder eines geschätzten Werts. Das Beispiel ruft keine Daten ab und steuert keine Anlage.

Python-Code: [MIT](../LICENSES/MIT.txt). Erfundene Beispielwerte: [CC0 1.0](../LICENSES/CC0-1.0.txt).

Verwandt: [Messdatenqualität](../JoEnergy/README.md), [Testlaufvergleich](../JoControl/README.md).

## Eigene Temperaturhistorie aus einer Health-Kopie lesen

Der bestehende JoHome-Verlaufsbaustein kann als eigenständige Python-Auswertung
verwendet werden. Er liest eine **konsistente, unveränderliche SQLite-Sicherung**,
nicht die laufend beschriebene Datenbank. Die Sicherung muss mit einem geeigneten
SQLite-Backupverfahren erstellt worden sein; eine bloße Kopie einer aktiven
WAL-Datenbank ist nicht ausreichend. Keine WAL-, SHM- oder Journal-Begleitdateien
dürfen neben der Eingabe liegen. Die Auswertung öffnet die Datei ausschließlich
mit `mode=ro&immutable=1`; keine Verbindung zu Cloud, Sensoren oder Heizung.

~~~sh
python3 -m JoHome.temperature_history "eigene-health-kopie.sqlite3" --heating-key 7 --window 24h
~~~

`7` ist ein fiktiver Schlüssel und muss durch den passenden numerischen
`joenergy`-Schlüssel der eigenen Health-Kopie ersetzt werden. Die Abfrage
erwartet die vorhandene Struktur `samples(ts, payload)` (Unix-Sekunden und
JSON), `room_climate` mit Schema `joenergy-room-cloud-v1` sowie
`joenergy.<key>.temperatures`. Sie liefert ausschließlich die erlaubten
Raumtemperaturen sowie Vorlauf-, Rücklauf-, Heizkreis-Soll- und Außentemperatur
als JSON-Serien in °C. Keine anderen Payload-Felder werden ausgegeben.
Verfügbare Zeitfenster: 6h, 24h, 7d; optional `--at` mit dem gewünschten
Endzeitpunkt in Unix-Sekunden. Maximal 12.000 Quellenzeilen werden ausgewertet;
bei Überschreitung wird kein Teilbericht ausgegeben.

Messwerte mit ungültiger Qualität, nicht plausibler Temperatur oder
veraltetem Zeitstempel werden nicht als gültige Temperatur gewertet.
`null` markiert in vorhandenen Quellenzeilen eine erkannte Messlücke;
`not_due` ist kein Raum-Messfehler. Vollständig fehlende Quellenzeilen
werden nicht rekonstruiert. Raumwerte verwenden den Cloud-Abfragezeitpunkt,
nicht einen bestätigten physischen Sensorzeitpunkt. Heizwerte verwenden den
passiv beobachteten Registerzeitpunkt. Die Ausgabe belegt keine
Wärmepumpen-Regelwirkung und ändert keine Einstellungen.

Der JSON-Export geht auf die lokale Standardausgabe und kann persönliche
Temperaturverläufe enthalten. Ausschließlich privat speichern, nie in die
Eingabedatei umleiten, keine echten Messdaten veröffentlichen. Die Tests
verwenden künstliche SQLite-Dateien und prüfen unter anderem die unveränderte
Eingabe, Quellenauswahl, Messlücken, Bereichsgrenzen und Fehlerfälle.

~~~sh
python3 -m unittest discover -s tests -p test_johome_temperature_history.py -v
~~~

## Temperaturkurven im Browser öffnen

Die vorhandene interaktive JoHome-Kurvenansicht steht auch als lokale, serverlose HTML-Ansicht bereit.

1. Den oben beschriebenen Temperaturverlauf in eine **neue** JSON-Datei exportieren, beispielsweise unter Linux:
   ```sh
   # set -C verhindert das Überschreiben bereits vorhandener Dateien.
   (set -C; python3 -B -m JoHome.temperature_history eigene-health-kopie.sqlite3 --heating-key 7 --window 24h > neuer-verlauf.json)
   ```
   Die Nummer 7 ist ein erfundenes Beispiel. Bei Fehler nicht die leere Ausgabedatei als Verlauf verwenden.
2. Im lokal heruntergeladenen Repository `JoHome/temperature-charts.html` in einem aktuellen Browser öffnen. Die danebenliegenden JS- und CSS-Dateien müssen vorhanden bleiben.
3. Die JSON-Datei mit der Dateiauswahl öffnen. Kurven lassen sich ein- und ausblenden; mit dem Zeitregler und den Pfeilen können gespeicherte Messpunkte betrachtet werden.

Der gespeicherte Zeitbereich (6 h, 24 h oder 7 Tage) wird nicht nachträglich erweitert. Die Zeitausgabe verwendet die Ortszeit des Browsers. Bei der Raumkurve ist der Zeitpunkt der Shelly-Cloud-Abfrage, bei der Wärmepumpenkurve der passive Registerbeobachtungszeitpunkt dargestellt. Das ist keine unabhängige Bestätigung des physischen Sensorzeitpunkts. Explizite Null-Lücken und größere zeitliche Abstände unterbrechen die Linien; es werden keine Werte interpoliert. Die Detailanzeige nennt den tatsächlichen Zeitstempel des nahen gespeicherten Wertes, sofern vorhanden.

Die Ansicht akzeptiert nur das dokumentierte Ausgabeformat bis 8 MiB und höchstens 12.000 Punkte je Kurve. Ungültige Dateien werden zurückgewiesen, die alte Ansicht wird dabei gelöscht. Keine Verbindung zu JoHome oder sonstigen Diensten, keine Speicherung im Browser, kein Upload, kein Steuerbefehl. Die tatsächliche Verlaufsdatei bleibt privat. JavaScript: [MIT](../LICENSES/MIT.txt).
