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

## Raumgeometrie: Lichtstrahl und Hindernisse

`collision.py` und `avoidance.py` sind die geometrischen Berechnungen aus der JoLight-Entwicklung, jetzt ohne private Raum- oder Geräteprofile verfügbar. Sie arbeiten ausschließlich mit Koordinaten und Quadern in Metern, auch um die Z-Achse gedrehten Objekten. Kein DMX, keine Netzverbindung und keine Hardwarezugriffe.

Beispiel mit einer fiktiven Wand:

```python
from types import SimpleNamespace as NS
from JoLight.collision import beam_visibility
from JoLight.avoidance import find_clear_target

wall = NS(id="wall", name="Wand", type="box", x=4, y=3, z=0,
          width=.4, depth=.2, height=2.5)
room = NS(objects={"wall": wall})
zone = NS(x=2, y=4, width=4, depth=2)
origin = (4, 1, 2)
print(beam_visibility(room, origin, (4, 5, 0)))
xy, hit, changed = find_clear_target(room, origin, (4, 5), zone)
print(xy, changed)
```

Der ursprüngliche virtuelle Strahl trifft die Wand; die Suche liefert einen nahegelegenen freien Punkt in der Zielzone. Falls kein solcher Punkt gefunden wird, bleiben der ursprüngliche Treffer und Zielpunkt erhalten. Die Berechnung modelliert nur eine Linie und vereinfachte Geometrie, keine echte Strahlbreite, Photometrie, Körpererkennung oder Sicherheitseinrichtung. Nicht als Freigabe zur Bewegung realer Geräte oder zur Beleuchtung von Personen verwenden.

Test: `python3 -m unittest discover -s tests -p test_jolight_beam_geometry.py -v`.
