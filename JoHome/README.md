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
