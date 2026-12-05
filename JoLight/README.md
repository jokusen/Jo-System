# JoLight / JoStage: Offline-Demo

Die Demo zeigt, wie künstliche Musikmerkmale in eine Einschätzung der Musikstruktur und in abstrakte Lichtvorgaben übersetzt werden. Sie spielt keine Musik ab, steuert keine Lampen und sendet weder DMX noch Netzwerkanfragen.

Aus dem Hauptordner starten, mit Python 3.10 oder neuer. Es sind keine zusätzlichen Python-Pakete nötig.

```sh
python3 -m JoLight.demo
```

Die Ausgabe enthält 20 Zeitpunkte mit Abschnitt, Konfidenz, Farben, Intensität und weiteren abstrakten Szenenwerten. Das Beispiel ist kein vollständiger Simulator und enthält weder Geräteprofile noch eine Live-Ausgabe.

- `models.py`: Eingabewerte und semantische Lichtvorgaben.
- `structure.py`: Erkennung der Musikstruktur aus vorgegebenen Merkmalen.
- `scenes.py`: Regeln zur Anpassung der Szenenwerte.
- `demo.py`: Beispieldaten, Verarbeitung und JSON-Ausgabe.

Die Python-Dateien dieses Moduls stehen unter der [MIT-Lizenz](../LICENSES/MIT.txt).
