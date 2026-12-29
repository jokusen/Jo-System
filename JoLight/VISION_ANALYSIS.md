# JoLight – Bildanalyse, Lampenlokalisierung und visuelles Lernen

`JoLight.vision` enthält den ursprünglichen rechnerischen Kamera- und
Lernkern: Farbbild-/Bewegungsanalyse, Dunkelreferenzkorrektur,
OFF/ON-Lokalisierung mit mehreren Suchregionen, Gobo-Vergleich,
Beurteilung eines sichtbaren Lichtziels, semantische
Pan-/Tilt-Probeplanung, Dimmkurven- und Farbauswertung,
Qualitätsbewertung sowie die visuelle Show-Statistik.

Diese Funktionen verarbeiten übergebene BGR-Bilder oder Messwerte.
Der Modulaufruf öffnet keine Kamera, greift nicht auf das Netzwerk zu
und sendet keine DMX- oder Leistungsbefehle. Die Probepläne sind
Vorschläge in normierten Koordinaten; sie sind keine Freigabe zur
Ansteuerung eines realen Scheinwerfers. Kameraidentität und
Kamerasperre sind Angaben des Aufrufers, keine unabhängigen
Hardware-Nachweise. Die bisherige öffentliche Test-Runtime bleibt
unverändert auf `NullOutput` begrenzt.

## Ein zusammenhängender, künstlicher Testlauf

Im Repository-Hauptverzeichnis:

```bash
python3 -m pip install -r JoLight/requirements-camera-opencv.txt
python3 -B -m JoLight.examples.vision_offline
python3 -B -m unittest discover -s tests -p 'test_current_vision*.py' -v
```

Der Beispielaufruf erzeugt 28 BGR-Bilder im Arbeitsspeicher, bewertet
eine Dunkelreferenz, lokalisiert eine künstliche Lichtfläche,
ermittelt Farb- und Dimmreaktionen und berechnet die Show-Statistik.
Er speichert keine Bilder und greift nicht auf Geräte zu. Das Beispiel
ist ein reproduzierbarer Funktionsnachweis, keine reale
Erkennungsquote und keine Langzeit- oder Hardwareabnahme.

## Datenqualität und Lernfreigabe

- Eingabebilder: nichtleere dreikanalige uint8-BGR-Matrizen; Suchregionen
  beschrieben als geordnete normierte Koordinaten.
- Wechselnde Bildformate oder eine geänderte Suchregion dürfen nicht
  als identische Beobachtung vermischt werden. Bewegung wird nur bei
  gleicher Bildgeometrie verglichen.
- Die Lernbewertung erfordert gemessene Dunkelreferenz, dokumentierte
  Kamera-Fixierung, vollständige Dimmstufen, bei erwarteter Farbe
  alle drei Farbproben und ausreichend stabile, referenzierte
  Messwerte. Überbelichtung einer einzelnen Messstufe darf nicht durch
  die anderen Messstufen verdeckt werden. Sättigung eines einzelnen
  Farbkanals zählt ebenfalls als Überbelichtung. Örtliches Flackern der
  Dunkelreferenz wird auch bei wenigen betroffenen Pixeln berücksichtigt. Der SNR-Mindestwert
  gilt pro notwendiger Farb-/Dimmstufe und jeweils an beiden Endpunkten
  einer ausgewählten Bewegungsprobe; die Dimmkurve wird als
  Log-Log-Steigung mit unabhängigem Skalenfaktor geschätzt.
- Nicht endliche Werte, ungültige Zentroiden und zeitlich
  wiederholte oder rückläufige Show-Beobachtungen werden abgelehnt.
- Eine Lernfreigabe sagt ausschließlich etwas über die Qualität der
  übergebenen Beobachtungen aus. Es werden weder Geräteeinstellungen
  geändert noch Kandidaten automatisch produktiv übernommen.

Der Kern nutzt NumPy; OpenCV ist optional für optischen Fluss,
Bildverkleinerung und Komponentenlokalisierung. Die Originaltests
prüfen auch das Verhalten ohne OpenCV. Bei größeren realen
Bildfolgen sollten Aufrufer die bestehende CPU-Profiloption verwenden.
