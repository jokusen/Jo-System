# JoHome

JoHome ist die Oberfläche für lokale Haus- und Energieübersichten. Dieses Repository enthält keine lauffähige JoHome-Installation. Das folgende Beispiel zeigt lediglich, wie ein Temperaturverlauf mit fehlenden Messwerten dargestellt werden kann.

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
