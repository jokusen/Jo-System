# JoMeasure

JoMeasure bündelt die Entwicklung einer Messbox und deren Auswertung. Dieses öffentliche Beispiel zeigt die Auswertung einer CSV-Datei mit **frei erfundenen** Werten. Es benötigt Python 3.10 oder neuer und keine zusätzlichen Pakete.

Vom Hauptverzeichnis des Repos aus:

```sh
python3 -m JoMeasure.summary
```

Die Ausgabe enthält pro Kanal die Einheit, die Anzahl der Werte, Minimum, Maximum, Mittelwert und den abgedeckten Zeitbereich. Für `demo_b` meldet das Beispiel drei Werte von 18 bis 20 Grad Celsius und den Mittelwert 19.

Optional kann man eine eigene lokale Datei als Argument übergeben. Die vier Spalten heißen `second,channel,value,unit`. Pro Kanal muss die Einheit gleich bleiben und die Zeit streng steigen. Ungültige Zeilen werden gemeldet statt stillschweigend ignoriert. Der Befehl liest nur die lokale Datei und steuert keine Hardware.

Hardwareunterlagen, Anschlussanweisungen und reale Messdaten sind nicht Teil dieses Beispiels. Es ist kein Messgeräte-, Kalibrierungs- oder Sicherheitsnachweis.
